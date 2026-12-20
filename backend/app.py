"""WinterWasher API: deterministic drying estimates and optional Bedrock phrasing."""

import json
import math
import os
import re
from datetime import datetime, timedelta

REGULAR_ITEMS = {
    "tops": {"label": "tops", "weight": 180, "retention": 0.65, "area": 0.65, "factor": 1.0},
    "bottoms": {"label": "bottoms", "weight": 350, "retention": 0.62, "area": 1.15, "factor": 0.78},
    "office_wear": {"label": "office wear", "weight": 240, "retention": 0.45, "area": 0.8, "factor": 0.95},
    "gym_wear": {"label": "gym wear", "weight": 110, "retention": 0.35, "area": 0.55, "factor": 1.35},
    "undergarments": {"label": "undergarments and socks", "weight": 55, "retention": 0.4, "area": 0.22, "factor": 1.15},
    "towels": {"label": "towels", "weight": 500, "retention": 1.1, "area": 1.2, "factor": 0.55},
    "bedsheets": {"label": "bedsheets and pillowcases", "weight": 700, "retention": 0.75, "area": 2.2, "factor": 0.65},
}

WINTER_ITEMS = {
    "scarf": {"label": "scarf", "gsm": 250, "area": 0.45, "retention": 0.75, "factor": 0.68},
    "cardigan": {"label": "cardigan", "gsm": 300, "area": 1.5, "retention": 0.8, "factor": 0.52},
    "sweater": {"label": "sweater", "gsm": 350, "area": 1.5, "retention": 0.85, "factor": 0.45},
    "hoodie": {"label": "hoodie", "gsm": 340, "area": 1.7, "retention": 0.8, "factor": 0.48},
    "fleece_jacket": {"label": "fleece jacket", "gsm": 250, "area": 1.8, "retention": 0.55, "factor": 0.82},
    "denim_jacket": {"label": "denim jacket", "gsm": 400, "area": 1.8, "retention": 0.8, "factor": 0.42},
    "puffer_jacket": {"label": "puffer jacket", "gsm": 250, "area": 2.0, "retention": 0.55, "factor": 0.32, "slow": True},
    "thermals": {"label": "thermals", "gsm": 200, "area": 1.1, "retention": 0.45, "factor": 0.92},
    "woolen_coat": {"label": "woolen coat", "gsm": 500, "area": 2.1, "retention": 0.75, "factor": 0.3, "slow": True},
    "blanket": {"label": "blanket", "gsm": 400, "area": 3.2, "retention": 0.85, "factor": 0.28, "slow": True},
    "woolens": {"label": "other woolens", "gsm": 350, "area": 1.35, "retention": 0.8, "factor": 0.38, "slow": True},
}

INDOOR_FACTORS = {"heater": 1.25, "fan": 1.15, "dehumidifier": 1.45, "still": 0.45}
INDOOR_LABELS = {
    "heater": "near a heater",
    "fan": "with a fan and an open window",
    "dehumidifier": "with a dehumidifier",
    "still": "in a closed room with no airflow",
}
DIRECTIONS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}


def _number(value, default=None):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


def _at(values, index, default=None):
    return values[index] if isinstance(values, list) and index < len(values) else default


def _date(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None


def _hour_key(value):
    parsed = _date(value)
    return parsed.replace(minute=0, second=0, microsecond=0).isoformat() if parsed else None


def _hourly_rows(weather):
    hourly = weather.get("hourly") or {}
    times = hourly.get("time") or []
    return [(index, _date(value)) for index, value in enumerate(times) if _date(value)]


def _load_profile(load):
    water_g = 0.0
    area = 0.0
    weighted_factor = 0.0
    count = 0
    slow_items = []
    regular = load.get("regular") or {}
    winter = load.get("winter") or {}
    for key, spec in REGULAR_ITEMS.items():
        quantity = max(0, min(60, int(_number(regular.get(key), 0))))
        if quantity:
            retained = quantity * spec["weight"] * spec["retention"]
            water_g += retained
            area += quantity * spec["area"]
            weighted_factor += retained * spec["factor"]
            count += quantity
    for key, spec in WINTER_ITEMS.items():
        entry = winter.get(key) or {}
        quantity = max(0, min(30, int(_number(entry.get("count"), 0))))
        if quantity:
            gsm = max(50, min(1000, _number(entry.get("gsm"), spec["gsm"])))
            retained = quantity * gsm * spec["area"] * spec["retention"]
            water_g += retained
            area += quantity * spec["area"]
            weighted_factor += retained * spec["factor"]
            count += quantity
            if spec.get("slow"):
                slow_items.append(spec["label"])
    return {
        "water_g": water_g,
        "area": max(area, 0.25),
        "fabric_factor": weighted_factor / water_g if water_g else 0.7,
        "count": count,
        "slow_items": slow_items,
        "bedsheets": int(_number(regular.get("bedsheets"), 0)) > 0,
    }


def _saturation_vapour_pressure(temp_c):
    return 0.6108 * math.exp((17.27 * temp_c) / (temp_c + 237.3))


def _wind_factor(wind_direction, balcony_direction):
    wind = _number(wind_direction)
    balcony = DIRECTIONS.get(str(balcony_direction or "").upper(), 180)
    if wind is None:
        return 0.9, "Wind direction unavailable"
    # Wind direction is where the wind comes from; a breeze from behind the balcony flows outward.
    difference = abs((wind - (balcony + 180)) % 360)
    difference = min(difference, 360 - difference)
    if difference <= 45:
        return 1.16, "Wind flows outward from your balcony"
    if difference <= 110:
        return 1.04, "Cross-breeze gives the rack good airflow"
    if difference <= 145:
        return 0.88, "Some breeze reaches the balcony"
    return 0.72, "Wind is blowing into the balcony; airflow may be poor"


def _hour_capacity(weather, index, load, balcony_direction, indoor_factor=1.0):
    hourly = weather.get("hourly") or {}
    temp = _number(_at(hourly.get("temperature_2m"), index))
    humidity = _number(_at(hourly.get("relative_humidity_2m"), index))
    dew = _number(_at(hourly.get("dew_point_2m"), index))
    pressure = _number(_at(hourly.get("surface_pressure"), index))
    if pressure is None:
        pressure = _number(_at(hourly.get("pressure_msl"), index), 1013.25)
    wind = max(0, _number(_at(hourly.get("wind_speed_10m"), index), 0))
    wind_direction = _at(hourly.get("wind_direction_10m"), index)
    cloud = max(0, min(100, _number(_at(hourly.get("cloud_cover"), index), 50)))
    rain = max(0, min(100, _number(_at(hourly.get("precipitation_probability"), index), 0)))
    uv = max(0, _number(_at(hourly.get("uv_index"), index), 0))
    if temp is None or humidity is None:
        return 0.0, {
            "temp": temp, "dew": dew, "rain": rain, "cloud": cloud,
            "uv": uv, "wind": wind, "humidity": humidity,
        }
    humidity = max(0, min(100, humidity))
    is_indoor = indoor_factor != 1.0
    if is_indoor:
        indoor_temp = 21 if indoor_factor == INDOOR_FACTORS["heater"] else 18
        humidity = min(100, humidity * _saturation_vapour_pressure(temp) / _saturation_vapour_pressure(indoor_temp))
        if indoor_factor == INDOOR_FACTORS["dehumidifier"]:
            humidity = min(humidity, 45)
        temp = indoor_temp
    vapour_deficit = max(0, _saturation_vapour_pressure(temp) * (1 - humidity / 100))
    pressure_kpa = max(50, pressure) / 10
    cold_penalty = max(0.06, min(1.0, ((temp + 5) / 30) ** 1.7))
    cloud_factor = 1.0 if is_indoor else 0.7 + 0.3 * (1 - cloud / 100)
    wind_multiplier = 1.0 if is_indoor else _wind_factor(wind_direction, balcony_direction)[0]
    breeze = 0.95 if is_indoor else 0.7 + min(wind, 15) * 0.065
    rain_factor = 1.0 if is_indoor else 0.08 if rain >= 70 else max(0.2, 1 - rain / 100 * 0.75)
    capacity = (
        load["area"] * vapour_deficit * (0.22 + breeze) * 1000 / pressure_kpa
        * load["fabric_factor"] * cold_penalty * cloud_factor * wind_multiplier * rain_factor * indoor_factor
    )
    if is_indoor:
        capacity *= 1.35
    return max(0, capacity), {
        "temp": temp, "dew": dew, "rain": rain, "cloud": cloud,
        "uv": uv, "wind": wind, "humidity": humidity,
    }


def _day_weather(weather, date_key):
    hourly = weather.get("hourly") or {}
    indices = [
        (index, parsed) for index, parsed in _hourly_rows(weather)
        if parsed.date().isoformat() == date_key
    ]
    return [(index, parsed) for index, parsed in indices if 7 <= parsed.hour <= 20]


def _day_capacity(weather, date_key, load, direction, indoor_factor=1.0):
    hours = _day_weather(weather, date_key)
    return sum(_hour_capacity(weather, index, load, direction, indoor_factor)[0] for index, _ in hours)


def _clock_label(value):
    parsed = _date(value)
    return parsed.strftime("%I:%M %p").lstrip("0") if parsed else "—"


def _format_hours(hours):
    if hours is None or not math.isfinite(hours):
        return "—"
    if hours < 1:
        return "under 1 hour"
    rounded = round(hours * 4) / 4
    whole = int(rounded)
    minutes = round((rounded - whole) * 60)
    return f"{whole} hr {minutes} min" if minutes else f"{whole} hours"


def _weather_summary(weather, day_key, load, direction):
    hourly = weather.get("hourly") or {}
    day_entries = _day_weather(weather, day_key)
    daily = weather.get("daily") or {}
    daily_index = next((i for i, value in enumerate(daily.get("time", [])) if value == day_key), None)
    sunrise = _at(daily.get("sunrise"), daily_index) if daily_index is not None else None
    sunset = _at(daily.get("sunset"), daily_index) if daily_index is not None else None
    sunrise_dt = _date(sunrise)
    sunset_dt = _date(sunset)
    day_start = datetime.fromisoformat(day_key)
    hang_after = max(
        day_start.replace(hour=10),
        sunrise_dt + timedelta(hours=2) if sunrise_dt else day_start.replace(hour=10),
    )
    bring_in_dt = sunset_dt - timedelta(minutes=45) if sunset_dt else day_start.replace(hour=20)
    entries = [
        (index, parsed) for index, parsed in day_entries
        if parsed >= hang_after and parsed + timedelta(hours=1) <= bring_in_dt
    ]
    daylight_window = bool(entries)
    if not entries:
        entries = day_entries
    if not entries:
        return None
    scored = []
    for index, parsed in entries:
        capacity, detail = _hour_capacity(weather, index, load, direction)
        score = capacity
        if detail["rain"] >= 40:
            score *= 0.35
        scored.append((score, capacity, index, parsed, detail))
    best = None
    window_length = min(4, len(scored))
    if window_length:
        for start in range(len(scored) - window_length + 1):
            window = scored[start:start + window_length]
            avg = sum(part[0] for part in window) / window_length
            if best is None or avg > best[0]:
                best = (avg, window)
    if not best:
        return None
    _, window = best
    raw_capacity = sum(part[1] for part in window)
    best_start = window[0][3]
    best_end = window[-1][3] + timedelta(hours=1)
    uv_max = _number(_at(daily.get("uv_index_max"), daily_index), 0) if daily_index is not None else 0
    rain_max = _number(_at(daily.get("precipitation_probability_max"), daily_index), 0) if daily_index is not None else 0
    max_temp = _number(_at(daily.get("temperature_2m_max"), daily_index))
    min_temp = _number(_at(daily.get("temperature_2m_min"), daily_index))
    air = weather.get("air_quality") or {}
    air_times = (air.get("hourly") or {}).get("time") or []
    window_time = window[0][3]
    same_day_air_indices = [
        i for i, value in enumerate(air_times)
        if isinstance(value, str) and value[:10] == day_key and _date(value)
    ]
    air_idx = min(
        same_day_air_indices,
        key=lambda index: abs(((_date(air_times[index]) - window_time).total_seconds())),
    ) if same_day_air_indices else None
    aqi = _number(_at((air.get("hourly") or {}).get("us_aqi"), air_idx)) if air_idx is not None else None
    pm25 = _number(_at((air.get("hourly") or {}).get("pm2_5"), air_idx)) if air_idx is not None else None
    dew_close = any(
        detail["temp"] is not None and detail["dew"] is not None and detail["temp"] - detail["dew"] <= 1.5
        for _, _, _, _, detail in scored
    )
    cloud_cover = sum(part[4]["cloud"] for part in scored) / len(scored)
    window_details = [part[4] for part in window]
    humidity_values = [detail["humidity"] for detail in window_details if detail["humidity"] is not None]
    dew_values = [detail["dew"] for detail in window_details if detail["dew"] is not None]
    wind_values = [detail["wind"] for detail in window_details]
    frost = min_temp is not None and min_temp < 2
    bring_in = None
    if sunset_dt:
        bring_in = (sunset_dt - timedelta(minutes=45)).isoformat()
    return {
        "date": day_key, "window_start": best_start.isoformat(), "window_end": best_end.isoformat(),
        "window_capacity": raw_capacity, "daily_capacity": sum(part[1] for part in scored),
        "window_hours": len(window),
        "sunset": sunset, "sunrise": sunrise, "bring_in_at": bring_in,
        "daylight_window": daylight_window,
        "uv_max": uv_max, "rain_max": rain_max, "max_temp": max_temp,
        "min_temp": min_temp, "aqi": aqi, "pm25": pm25, "dew_close": dew_close,
        "frost": frost, "wind_detail": _wind_factor(
            _at(hourly.get("wind_direction_10m"), window[0][2]), direction
        )[1],
        "cloud_cover": cloud_cover,
        "humidity_percent": sum(humidity_values) / len(humidity_values) if humidity_values else None,
        "dew_point_c": sum(dew_values) / len(dew_values) if dew_values else None,
        "wind_speed_kmh": sum(wind_values) / len(wind_values) if wind_values else None,
        "rain_chance": rain_max,
        "surface_pressure_hpa": _number(_at(hourly.get("surface_pressure"), window[0][2])),
        "window_average_capacity": best[0],
    }


def _plan_weather(weather, load, direction):
    hourly = weather.get("hourly") or {}
    dates = []
    for _, parsed in _hourly_rows(weather):
        date_key = parsed.date().isoformat()
        if date_key not in dates:
            dates.append(date_key)
    today = dates[0] if dates else datetime.now().date().isoformat()
    summaries = []
    for date_key in dates:
        summary = _weather_summary(weather, date_key, load, direction)
        if summary:
            summaries.append(summary)
    return today, summaries


def _build_result(weather, load_data):
    if not isinstance(weather, dict) or not isinstance(weather.get("hourly"), dict):
        raise ValueError("A valid hourly weather forecast is required.")
    if not isinstance(load_data, dict):
        raise ValueError("A laundry load is required.")
    load = _load_profile(load_data)
    if load["count"] == 0:
        raise ValueError("Add at least one laundry item before calculating.")
    direction = str(load_data.get("balcony_direction") or "S").upper()
    if direction not in DIRECTIONS:
        raise ValueError("Choose one of the eight compass directions.")
    today, days = _plan_weather(weather, load, direction)
    if not days:
        raise ValueError("The forecast does not contain usable hourly data for today.")
    current = days[0]
    current_entries = _day_weather(weather, today)
    window_need = load["water_g"] * 0.85
    outdoor_capacity = current["window_capacity"]
    daily_hours = current["daily_capacity"]
    duration = window_need / max(current["window_average_capacity"], 1)
    outdoor_possible = (
        current["daylight_window"] and current["uv_max"] >= 0
        and current["rain_max"] < 50 and current["cloud_cover"] < 90
        and not current["dew_close"]
    )
    aqi = current["aqi"]
    poor_air = aqi is not None and aqi >= 101
    if poor_air:
        outdoor_possible = False
    if current["frost"] and (current["max_temp"] is None or current["max_temp"] < 5):
        outdoor_possible = False
    if current["rain_max"] >= 65:
        outdoor_possible = False
    setup = str(load_data.get("indoor_setup") or "fan")
    if setup not in INDOOR_FACTORS:
        setup = "fan"
    indoor_factor = INDOOR_FACTORS[setup]
    indoor_capacity = sum(
        _hour_capacity(weather, index, load, direction, indoor_factor)[0]
        for index, _ in current_entries
    )
    indoor_estimate = load["water_g"] / max(indoor_capacity / max(len(current_entries), 1), 1)
    indoor_text = f"About {_format_hours(indoor_estimate)} {INDOOR_LABELS[setup]}. Ventilate the room, leave space between items, and put heavy pieces at the rack’s outer edges."
    bring_in = current["bring_in_at"]
    if not outdoor_possible:
        verdict = {"type": "indoor", "label": "DRY INDOORS", "title": "Give the indoors a go today."}
        split = f"Skip outdoor drying today. Move the whole load indoors {INDOOR_LABELS[setup]}; allow about {_format_hours(indoor_estimate)}."
    else:
        outside_h = min(duration, current["window_hours"])
        outside_water = min(window_need, outdoor_capacity)
        remaining = max(0, window_need - outside_water)
        indoor_rate = indoor_capacity / max(len(current_entries), 1)
        inside_h = remaining / max(indoor_rate, 1)
        if duration <= 4 and daily_hours >= window_need and not load["slow_items"]:
            verdict = {"type": "outside", "label": "GOOD TO GO", "title": "A little fresh air will do it."}
            split = f"Hang outside for around {_format_hours(duration)} in the best window. Check seams and waistbands before bringing everything in."
        else:
            verdict = {"type": "split", "label": "SPLIT PLAN", "title": "Let the outdoors do the first shift."}
            split = f"Give it about {_format_hours(outside_h)} outside, then finish indoors {INDOOR_LABELS[setup]} for roughly {_format_hours(inside_h)}."
    advice = []
    if current["dew_close"]:
        advice.append("The dew point is close to the air temperature: skip hanging out today, as clothes can stay damp or pick up moisture.")
    elif current.get("sunrise") and _date(current["window_start"]) and _date(current["window_start"]) < _date(current["sunrise"]) + timedelta(hours=2):
        advice.append("Wait until morning dew has lifted, around 10–11 AM, before hanging the load.")
    if current["frost"]:
        advice.append("Frost warning: below 2°C, clothes dry very slowly and can stiffen. Check seams, waistbands and pockets indoors.")
    if current["rain_max"] >= 40:
        advice.append("Rain or drizzle is in the forecast; keep the rack indoors and ventilate the room.")
    if current["cloud_cover"] >= 90:
        advice.append("Thick cloud is expected through the best window, so indoor drying is the more reliable choice.")
    if current["wind_detail"]:
        advice.append(current["wind_detail"] + ".")
    colour = load_data.get("colour", "mixed")
    notes = str(load_data.get("notes") or "")
    notes_mark_colourfast = (
        re.search(r"\b(dark|black|navy)\b", notes, re.IGNORECASE)
        and re.search(r"colourfast|colorfast|don't release colou?r|do not release colou?r|doesn't bleed|does not bleed", notes, re.IGNORECASE)
    )
    if current["uv_max"] >= 6 and colour in ("dark", "bright") and not load_data.get("colourfast") and not notes_mark_colourfast:
        advice.append("UV is strong today. Turn dark or bright items inside out or keep them in the shade to reduce fading.")
    elif current["uv_max"] >= 6 and colour in ("white", "mixed"):
        advice.append(f"UV reaches {current['uv_max']:.0f} today; it can freshen whites, towels and bedsheets. UV helps sanitise, but does not dry clothes by itself.")
    elif current["uv_max"] < 3 and load["bedsheets"]:
        best_uv = max(days, key=lambda day: day["uv_max"])
        if best_uv["date"] != today:
            advice.append(f"UV is low today. For bedsheets, consider {best_uv['date']} when UV is forecast to reach {best_uv['uv_max']:.0f}.")
    if poor_air:
        advice.append(f"Air quality is poor (AQI {aqi:.0f}" + (f", PM2.5 {current['pm25']:.0f} µg/m³" if current["pm25"] is not None else "") + "); keep clean laundry inside.")
    elif aqi is not None:
        advice.append(f"Air quality looks okay for drying outdoors (AQI {aqi:.0f}).")
    if load["slow_items"]:
        advice.append("Thick items (" + ", ".join(load["slow_items"]) + ") dry slowly; give them an extra spin and finish indoors. Dry woolens flat in shade.")
    advice.append("Cold clothes can feel damp even when nearly dry; check seams, waistbands and pockets before putting them away.")
    if notes:
        hoodie_matches = re.search(r"\b(\d+)\s+hoodies?\b", notes, re.IGNORECASE)
        if hoodie_matches:
            noted_hoodies = int(hoodie_matches.group(1))
            entered_hoodies = int(_number((load_data.get("winter") or {}).get("hoodie", {}).get("count"), 0))
            if noted_hoodies > entered_hoodies:
                advice.append(f"Your note mentions {noted_hoodies} hoodie(s), while the form has {entered_hoodies}. Confirm in chat before changing the estimate.")
        if notes_mark_colourfast:
            advice.append("I treated the dark items in your note as colourfast, so I skipped the sun-fading warning for them.")
    best_window = {
        "start": current["window_start"],
        "end": current["window_end"],
        "hours": current["window_hours"],
    } if current["daylight_window"] else None
    estimated_hours = duration if outdoor_possible else indoor_estimate
    if outdoor_possible and (duration > 4 or load["slow_items"]):
        estimated_hours = outside_h + inside_h
    recommendation_days = 14 if load["bedsheets"] else 7
    future = [day for day in days if day["date"] != today][:recommendation_days]
    recommendations = []
    for day in future:
        day_hours = (load["water_g"] * 0.85) / max(day["window_average_capacity"], 1)
        if day["rain_max"] >= 40 or day["dew_close"] or day["cloud_cover"] >= 90:
            day_hours *= 1.7
        if day["aqi"] is not None and day["aqi"] >= 101:
            day_hours *= 1.35
        label_dt = datetime.fromisoformat(day["date"])
        condition = []
        if day["max_temp"] is not None:
            condition.append(f"high {round(day['max_temp'])}°C")
        condition.append(f"UV {day['uv_max']:.0f}")
        condition.append(f"rain {day['rain_max']:.0f}%")
        if day["aqi"] is not None:
            condition.append(f"AQI {day['aqi']:.0f}")
        uv_bonus = min(day["uv_max"], 8) * 0.35
        recommendations.append({
            "date": day["date"],
            "label": label_dt.strftime("%a, %b %d").replace(" 0", " "),
            "conditions": " · ".join(condition) or "Mild conditions",
            "estimated_hours": min(day_hours, 72),
            "temperature_high_c": day["max_temp"],
            "uv_index": day["uv_max"],
            "rain_chance": day["rain_max"],
            "aqi": day["aqi"],
            "_rank": day_hours - uv_bonus + (1.5 if not day["daylight_window"] else 0),
        })
    recommendations.sort(key=lambda day: day["_rank"])
    for day in recommendations:
        del day["_rank"]
    if current["max_temp"] is not None and current["min_temp"] is not None:
        conditions = f"{round(current['min_temp'])}–{round(current['max_temp'])}°C · UV {current['uv_max']:.0f} · {current['wind_detail'].lower()}"
    else:
        conditions = f"UV {current['uv_max']:.0f} · {current['wind_detail']}"
    if current["surface_pressure_hpa"] is not None:
        conditions += f" · {current['surface_pressure_hpa']:.0f} hPa"
    if _number(weather.get("elevation")) is not None:
        conditions += f" · {round(_number(weather.get('elevation')))} m elevation"
    if aqi is not None:
        conditions += f" · AQI {aqi:.0f}"
    window_summary = (
        f"Best window: {_clock_label(current['window_start'])}–{_clock_label(current['window_end'])}. "
        if current["daylight_window"] else "There isn’t a safe daylight window before bring-in time. "
    )
    summary = window_summary + (
        "Cold air, dew or rain makes outdoor drying a poor bet today."
        if not outdoor_possible else "There’s some useful drying time in today’s forecast."
    )
    return {
        "verdict": verdict,
        "summary": summary,
        "estimated_hours": round(max(0.25, min(estimated_hours, 72)), 2),
        "best_window": best_window,
        "bring_in_at": bring_in,
        "split_plan": split,
        "conditions": conditions,
        "indoor_estimate": indoor_text,
        "advice": advice,
        "planner": {"days": recommendation_days, "recommendations": recommendations},
        "load_summary": {
            "item_count": load["count"], "retained_water_g": round(load["water_g"]),
            "slow_items": load["slow_items"],
        },
        "weather_summary": {
            "date": current["date"],
            "temperature_min_c": current["min_temp"],
            "temperature_max_c": current["max_temp"], "uv_max": current["uv_max"],
            "aqi": current["aqi"], "pm2_5": current["pm25"], "dew_close": current["dew_close"],
            "wind_advice": current["wind_detail"],
            "wind_speed_kmh": current["wind_speed_kmh"],
            "humidity_percent": current["humidity_percent"],
            "dew_point_c": current["dew_point_c"],
            "cloud_cover_percent": current["cloud_cover"],
            "rain_chance": current["rain_chance"],
            "surface_pressure_hpa": current["surface_pressure_hpa"],
        },
    }


def _forecast_explanation(weather, result=None):
    summary = (result or {}).get("weather_summary") or {}
    if not summary:
        hourly = (weather or {}).get("hourly") or {}
        daily = (weather or {}).get("daily") or {}
        daily_times = daily.get("time") or []
        date_key = daily_times[0] if daily_times else (
            _at(hourly.get("time"), 0) or ""
        )[:10]
        date_index = next((i for i, value in enumerate(daily_times) if value == date_key), None)
        day_indices = [
            index for index, parsed in _hourly_rows(weather or {})
            if parsed.date().isoformat() == date_key and 10 <= parsed.hour <= 15
        ]

        def average(field):
            values = [
                _number(_at(hourly.get(field), index))
                for index in day_indices
            ]
            values = [value for value in values if value is not None]
            return sum(values) / len(values) if values else None

        temperatures = [
            _number(_at(hourly.get("temperature_2m"), index))
            for index in day_indices
        ]
        dew_points = [
            _number(_at(hourly.get("dew_point_2m"), index))
            for index in day_indices
        ]
        dew_close = any(
            temp is not None and dew is not None and temp - dew <= 1.5
            for temp, dew in zip(temperatures, dew_points)
        )
        summary = {
            "date": date_key,
            "temperature_max_c": _number(_at(daily.get("temperature_2m_max"), date_index)),
            "uv_max": _number(_at(daily.get("uv_index_max"), date_index)),
            "rain_chance": _number(_at(daily.get("precipitation_probability_max"), date_index)),
            "humidity_percent": average("relative_humidity_2m"),
            "dew_point_c": average("dew_point_2m"),
            "wind_speed_kmh": average("wind_speed_10m"),
            "cloud_cover_percent": average("cloud_cover"),
            "dew_close": dew_close,
        }
        air = (weather or {}).get("air_quality") or {}
        air_hourly = air.get("hourly") or {}
        air_times = air_hourly.get("time") or []
        air_index = next(
            (i for i, value in enumerate(air_times) if isinstance(value, str) and value.startswith(date_key)),
            None,
        )
        summary["aqi"] = _number(_at(air_hourly.get("us_aqi"), air_index))

    date = summary.get("date")
    parsed_date = _date(date)
    date_label = parsed_date.strftime("%a, %b %d").replace(" 0", " ") if parsed_date else "the forecast day"
    observations = []
    if summary.get("temperature_max_c") is not None:
        observations.append(f"high of {round(summary['temperature_max_c'])}°C")
    if summary.get("humidity_percent") is not None:
        observations.append(f"about {summary['humidity_percent']:.0f}% humidity in the daylight hours")
    if summary.get("dew_point_c") is not None:
        observations.append(f"dew point near {summary['dew_point_c']:.0f}°C")
    if summary.get("dew_close"):
        observations.append("dew point close to air temperature")
    if summary.get("wind_speed_kmh") is not None:
        observations.append(f"wind around {summary['wind_speed_kmh']:.0f} km/h")
    if summary.get("cloud_cover_percent") is not None:
        observations.append(f"cloud cover around {summary['cloud_cover_percent']:.0f}%")
    if summary.get("rain_chance") is not None:
        observations.append(f"up to {summary['rain_chance']:.0f}% precipitation chance")
    if summary.get("uv_max") is not None:
        observations.append(f"UV index {summary['uv_max']:.0f}")
    if summary.get("aqi") is not None:
        observations.append(f"AQI {summary['aqi']:.0f}")
    if summary.get("surface_pressure_hpa") is not None:
        observations.append(f"surface pressure {summary['surface_pressure_hpa']:.0f} hPa")
    conditions = ", ".join(observations) or "limited weather readings available"
    planner_days = len((result or {}).get("planner", {}).get("recommendations", []))
    planner_context = (
        f" The wash-day planner also compares {planner_days} full upcoming days when those recommendations are relevant."
        if planner_days else ""
    )
    return (
        f"Forecast basis: I used your local weather forecast for {date_label}: {conditions}. "
        "Drying estimates combine the load and fabric with hourly warmth, humidity/dew-point gap, "
        "airflow and surface pressure; cloud, rain and poor air quality can reduce outdoor suitability. "
        "UV informs freshness and colour-care advice, but is not treated as a direct drying source."
        f"{planner_context}"
    )


def _rule_based_reply(message, load, result, weather_loaded=False):
    text = (message or "").strip().lower()
    if not result:
        if "bedsheet" in text or "sheet" in text or "pillowcase" in text:
            return "I can find the best bedsheet-washing day from your 14-day forecast. Tap “Use my location” to load it; you don’t need to fill the laundry form or press Calculate."
        if "hoodie" in text:
            return "Hoodies hold on to moisture around the hood, cuffs and pocket seams. Count them in the winter-wear section for a better estimate; inside out and an extra spin help."
        if "winter" in text or "cold" in text:
            return "In winter, wait for the morning dew to lift, then use the warmest, breeziest part of the day. Bring laundry in before sunset and check thick seams indoors."
        if weather_loaded:
            return "I have your local forecast loaded. Add your laundry counts and calculate for an estimate tailored to your load; I can still answer general fabric-care questions."
        return "Check your location and add your laundry first; then I can tailor advice to the forecast and your drying setup."
    if "bedsheet" in text or "sheet" in text:
        days = result.get("planner", {}).get("recommendations", [])
        if days:
            top = days[0]
            temperature = (
                f"{round(top['temperature_high_c'])}°C"
                if top.get("temperature_high_c") is not None else "not available"
            )
            uv_index = top.get("uv_index", 0)
            rain_chance = top.get("rain_chance", 0)
            uv_label = "low" if uv_index < 3 else "moderate" if uv_index < 6 else "high"
            sheet_count = (result.get("load_summary") or {}).get("item_count")
            load_description = f"for {sheet_count} bedsheets" if sheet_count else "for your bedsheets"
            explanation = (
                f"I compared {len(days)} full upcoming forecast days, excluding today. "
                "For each day, I estimate drying from the best daylight window using hourly warmth, "
                "humidity and dew point, wind, cloud cover, and rain. I also weigh daily UV and, "
                "when available, air quality."
            )
            comparison = ""
            if len(days) > 1:
                runner_up = days[1]
                reasons = []
                if top["estimated_hours"] < runner_up["estimated_hours"] - 0.25:
                    reasons.append(
                        f"a shorter estimated dry time than {runner_up['label']} "
                        f"({_format_hours(top['estimated_hours'])} vs {_format_hours(runner_up['estimated_hours'])})"
                    )
                if (
                    top.get("temperature_high_c") is not None
                    and runner_up.get("temperature_high_c") is not None
                    and top["temperature_high_c"] > runner_up["temperature_high_c"] + 1
                ):
                    reasons.append("a warmer daytime high")
                if top.get("uv_index", 0) > runner_up.get("uv_index", 0) + 0.5:
                    reasons.append("more useful UV")
                if top.get("rain_chance", 0) + 10 < runner_up.get("rain_chance", 0):
                    reasons.append("a lower chance of rain")
                if top.get("aqi") is not None and runner_up.get("aqi") is not None and top["aqi"] < runner_up["aqi"]:
                    reasons.append("better forecast air quality")
                if reasons:
                    comparison = f" Compared with {runner_up['label']}, it offers " + ", ".join(reasons) + "."
                else:
                    comparison = (
                        f" {runner_up['label']} ranks next on the same combined drying-time "
                        "and weather criteria."
                    )
            return (
                f"{explanation} The top-ranked day {load_description} is {top['label']}: "
                f"forecast high {temperature}, UV index {uv_index:.0f} ({uv_label}), "
                f"{rain_chance:.0f}% rain chance, and about {_format_hours(top['estimated_hours'])} estimated drying time."
                f"{comparison} Spread sheets out and check the corners and seams before putting them away."
            )
        return "I can’t pick a best upcoming day from this forecast yet. Try refreshing the weather for a longer forecast."
    if re.search(r"\b(best|which|ideal)\b.*\b(day|date)\b|\bwhen should i wash\b", text):
        days = result.get("planner", {}).get("recommendations", [])
        if days:
            top = days[0]
            temperature = (
                f"{round(top['temperature_high_c'])}°C"
                if top.get("temperature_high_c") is not None else "not available"
            )
            horizon = len(days)
            return (
                f"I compared {horizon} full upcoming forecast days using expected drying time, "
                f"temperature, UV, and weather risks. The best-ranked day for this load is {top['label']}: "
                f"high {temperature}, UV index {top.get('uv_index', 0):.0f}, "
                f"{top.get('rain_chance', 0):.0f}% rain chance, and about "
                f"{_format_hours(top['estimated_hours'])} estimated drying time."
            )
    notes = str(load.get("notes") or "")
    hoodie_matches = re.search(r"\b(\d+)\s+hoodies?\b", notes, re.IGNORECASE)
    if hoodie_matches:
        noted = int(hoodie_matches.group(1))
        entered = int(_number((load.get("winter") or {}).get("hoodie", {}).get("count"), 0))
        if noted > entered:
            return f"Your note mentions {noted} hoodies, but the form has {entered}. Would you like me to change the form count to {noted}? Reply yes to update it, or no to keep the form as it is."
    weather = result.get("weather_summary") or {}
    if "jacket" in text or "puffer" in text or "coat" in text:
        return f"For a thick jacket, {result['split_plan']} Give it an extra spin and shake a puffer now and then so the filling dries evenly."
    if "hoodie" in text:
        return "Hoodies hold on to moisture around the hood, cuffs and pocket seams. Turn them inside out, space them out, and give them a quick extra spin before hanging."
    if "uv" in text or "sun" in text:
        uv = weather.get("uv_max", 0)
        return f"Today’s forecast UV max is {uv:.0f}. UV can freshen whites and linens, but it does not dry clothes by itself; turn dark or bright items inside out to help avoid fading."
    if "aqi" in text or "air quality" in text or "smog" in text:
        aqi = weather.get("aqi")
        if aqi is None:
            return "I couldn’t find an air-quality reading for this forecast. If the air looks or smells smoky, dry your laundry indoors."
        return f"The forecast AQI is {aqi:.0f}. " + ("That’s poor air for clean laundry, so I’d dry indoors." if aqi >= 101 else "That looks okay for outdoor drying.")
    if "bring" in text or "sunset" in text or "when" in text:
        return f"Your best hanging window is {result['summary']} Bring everything in by {result.get('bring_in_at') or 'before sunset'}; check pockets and thick seams indoors."
    return f"{result['summary']} {result['split_plan']} {result['advice'][0] if result.get('advice') else ''}".strip()


def _bedrock_phrase(message, reply, result):
    model_id = os.environ.get("BEDROCK_MODEL_ID")
    if not model_id:
        return reply, "deterministic"
    try:
        from strands import Agent
        from strands.models import BedrockModel

        model = BedrockModel(model_id=model_id, temperature=0.2, max_tokens=300)
        agent = Agent(
            model=model,
            system_prompt=(
                "You are WinterWasher, a warm and concise laundry-drying helper. "
                "Rephrase the supplied deterministic advice for the user's question. "
                "Do not change, add, infer, or calculate numbers, times, weather facts, or recommendations. "
                "Use only facts present in the supplied answer. Keep the answer under 90 words. "
                "For a best-day question, keep the first sentence naming the recommended day first."
            ),
        )
        response = agent(
            "Question: " + str(message)[:1000] + "\n"
            "Deterministic advice (preserve all facts and numbers): " + reply[:1800] + "\n"
            "Calculation context: " + json.dumps(result or {}, separators=(",", ":"))[:3500]
        )
        phrased = str(response).strip()
        if phrased:
            return phrased[:1200], "bedrock"
        raise RuntimeError("The phrasing model returned an empty response.")
    except Exception as error:
        # Return the already-computed deterministic advice and make the degradation visible.
        return reply, "deterministic (Bedrock unavailable: " + type(error).__name__ + ")"


def _response(status, body):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json; charset=utf-8", "cache-control": "no-store"},
        "body": json.dumps(body, separators=(",", ":"), allow_nan=False),
    }


def lambda_handler(event, context):
    """Handle HTTP API Gateway v2 routes and return JSON."""
    try:
        method = (event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod") or "GET").upper()
        path = event.get("rawPath") or event.get("path") or "/"
        if path.endswith("/health") and method == "GET":
            return _response(200, {"status": "ok"})
        if method != "POST":
            return _response(404, {"error": "Route not found."})
        raw_body = event.get("body") or "{}"
        payload = json.loads(raw_body) if isinstance(raw_body, str) else raw_body
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
        if path.endswith("/calculate"):
            return _response(200, _build_result(payload.get("weather"), payload.get("load")))
        if path.endswith("/chat"):
            message = payload.get("message", "")
            if not isinstance(message, str) or not message.strip():
                return _response(400, {"error": "Write a question before sending."})
            result = payload.get("result")
            load = payload.get("load") or {}
            weather = payload.get("weather")
            is_bedsheet_question = bool(
                re.search(r"\b(bedsheets?|sheets?|pillowcases?)\b", message, re.IGNORECASE)
            )
            if is_bedsheet_question and weather:
                sheet_load = dict(load)
                regular = dict(load.get("regular") or {})
                regular.update({key: 0 for key in REGULAR_ITEMS})
                requested_count = re.search(
                    r"\b(\d{1,2})\s+(?:bed)?sheets?\b", message, re.IGNORECASE
                )
                regular["bedsheets"] = (
                    min(60, int(requested_count.group(1)))
                    if requested_count else max(1, int(_number(regular.get("bedsheets"), 0)))
                )
                sheet_load["regular"] = regular
                sheet_load["winter"] = {}
                result = _build_result(weather, sheet_load)
                load = sheet_load
            elif not result and weather:
                try:
                    result = _build_result(weather, load)
                except ValueError:
                    result = None
            reply = _rule_based_reply(message, load, result, weather_loaded=bool(weather))
            if is_bedsheet_question and result:
                return _response(200, {"reply": reply, "mode": "deterministic"})
            phrased, mode = _bedrock_phrase(message, reply, result)
            if weather:
                phrased += "\n\n" + _forecast_explanation(weather, result)
            return _response(200, {"reply": phrased, "mode": mode})
        return _response(404, {"error": "Route not found."})
    except (ValueError, TypeError, json.JSONDecodeError) as error:
        return _response(400, {"error": str(error)})
    except Exception:
        return _response(500, {"error": "The planning service encountered an unexpected error."})
