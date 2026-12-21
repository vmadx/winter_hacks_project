"""Weather- and load-based drying estimates."""

import math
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
MAX_ESTIMATE_HOURS = 72
DIRECTIONS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
THICKEST_ITEMS = {
    "lightweight_layer": {
        "label": "Sports wear (moisture-wicking cloth)", "thickness_mm": 0.5, "gsm": 150,
        "area": 0.55, "retention": 0.35, "factor": 1.35,
    },
    "tshirt": {
        "label": "T-shirt", "thickness_mm": 1, "gsm": 180,
        "area": 0.65, "retention": 0.65, "factor": 1.0,
    },
    "towel": {
        "label": "Towel", "thickness_mm": 2, "gsm": 500,
        "area": 1.2, "retention": 1.1, "factor": 0.55,
    },
    "jeans": {
        "label": "Jeans", "thickness_mm": 2, "gsm": 350,
        "area": 1.15, "retention": 0.62, "factor": 0.78,
    },
    "winter_shirt": {
        "label": "Winter shirt / hoodie", "thickness_mm": 2, "gsm": 340,
        "area": 1.7, "retention": 0.8, "factor": 0.48,
    },
}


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
    if "thickest_item" in load:
        selection = load["thickest_item"]
        if not isinstance(selection, dict):
            raise ValueError("Choose a thickest item for this load.")
        key = selection.get("key")
        if key == "other":
            label = str(selection.get("label") or "").strip()
            thickness = _number(selection.get("thickness_mm"))
            raw_gsm = selection.get("gsm")
            gsm = 0 if raw_gsm in (None, "") else _number(raw_gsm)
            if not label:
                raise ValueError("Enter a name for the other item.")
            if thickness is None or not 0.1 <= thickness <= 20:
                raise ValueError("Thickness must be between 0.1 and 20 mm.")
            if gsm is None or (gsm != 0 and not 50 <= gsm <= 1000):
                raise ValueError("GSM must be 0 (unknown) or between 50 and 1000.")
            spec = {"area": 1.0, "retention": 0.7, "factor": 0.7}
        else:
            spec = THICKEST_ITEMS.get(key)
            if spec is None:
                raise ValueError("Choose a valid thickest item.")
            label = spec["label"]
            thickness = spec["thickness_mm"]
            gsm = spec["gsm"]

        gsm_estimate = gsm or 350
        retained_water = gsm_estimate * spec["area"] * spec["retention"]
        slow_items = [label] if thickness >= 3 else []
        return {
            "water_g": retained_water * thickness / 2,
            "area": max(spec["area"], 0.25),
            "fabric_factor": spec["factor"],
            "count": 1,
            "slow_items": slow_items,
            "bedsheets": bool(re.search(r"\b(bed\s?sheet|blanket|duvet|razai)\b", label, re.IGNORECASE)),
            "thickest_item": {
                "label": label,
                "thickness_mm": thickness,
                "gsm": gsm,
                "gsm_assumption": gsm_estimate if not gsm else None,
            },
        }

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
        "thickest_item": None,
    }


def _saturation_vapour_pressure(temp_c):
    return 0.6108 * math.exp((17.27 * temp_c) / (temp_c + 237.3))


def _wind_factor(wind_direction, balcony_direction):
    wind = _number(wind_direction)
    balcony = DIRECTIONS.get(str(balcony_direction or "").upper(), 180)
    if wind is None:
        return 0.9
    # Wind direction is where the wind comes from; a breeze from behind the balcony flows outward.
    difference = abs((wind - (balcony + 180)) % 360)
    difference = min(difference, 360 - difference)
    if difference <= 45:
        return 1.16
    if difference <= 110:
        return 1.04
    if difference <= 145:
        return 0.88
    return 0.72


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
        # Forecast RH is only a proxy for indoor RH; outdoor moisture content is not room humidity.
        if indoor_factor == INDOOR_FACTORS["dehumidifier"]:
            humidity = min(humidity, 45)
        temp = indoor_temp
    vapour_deficit = max(0, _saturation_vapour_pressure(temp) * (1 - humidity / 100))
    pressure_kpa = max(50, pressure) / 10
    cold_penalty = max(0.06, min(1.0, ((temp + 5) / 30) ** 1.7))
    cloud_factor = 1.0 if is_indoor else 0.7 + 0.3 * (1 - cloud / 100)
    wind_multiplier = 1.0 if is_indoor else _wind_factor(wind_direction, balcony_direction)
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


def _forecast_drying_finish(weather, start, load, direction, indoor_factor, bring_in_at=None):
    rows = _hourly_rows(weather)
    if not rows:
        raise ValueError("The forecast does not contain hourly data for the selected hang time.")
    rows = [
        (index, parsed.replace(tzinfo=None) if parsed.tzinfo else parsed)
        for index, parsed in rows
    ]
    if start < rows[0][1] or start >= rows[-1][1] + timedelta(hours=1):
        raise ValueError("Choose a hang time within the available hourly forecast.")

    remaining = load["water_g"] * 0.85
    covered_until = start
    for index, slot_start in rows:
        slot_end = slot_start + timedelta(hours=1)
        if slot_end <= start:
            continue
        interval_start = max(start, slot_start)
        if interval_start > covered_until:
            return None
        if bring_in_at is None:
            segments = [(interval_start, slot_end, indoor_factor)]
        elif interval_start >= bring_in_at:
            segments = [(interval_start, slot_end, indoor_factor)]
        elif slot_end <= bring_in_at:
            segments = [(interval_start, slot_end, 1.0)]
        else:
            segments = [
                (interval_start, bring_in_at, 1.0),
                (bring_in_at, slot_end, indoor_factor),
            ]
        for segment_start, segment_end, factor in segments:
            capacity, _ = _hour_capacity(weather, index, load, direction, factor)
            hours_available = (segment_end - segment_start).total_seconds() / 3600
            if capacity > 0 and remaining <= capacity * hours_available:
                hours_needed = remaining / capacity
                finish = segment_start + timedelta(hours=hours_needed)
                return (finish - start).total_seconds() / 3600, finish
            remaining -= capacity * hours_available
        covered_until = slot_end
    return None


def _finish_label(value):
    return f"{value.strftime('%a, %b')} {value.day} · {_clock_label(value.isoformat())}"


def _weather_summary(weather, day_key, load, direction):
    hourly = weather.get("hourly") or {}
    day_entries = _day_weather(weather, day_key)
    daily = weather.get("daily") or {}
    daily_index = next((i for i, value in enumerate(daily.get("time", [])) if value == day_key), None)
    sunrise = _at(daily.get("sunrise"), daily_index) if daily_index is not None else None
    sunset = _at(daily.get("sunset"), daily_index) if daily_index is not None else None
    sunrise_dt = _date(sunrise)
    sunset_dt = _date(sunset)
    sunset_weather = None
    if sunset_dt and day_entries:
        before_sunset = [
            entry for entry in day_entries
            if sunset_dt - timedelta(hours=2) <= entry[1] < sunset_dt
        ]
        sunset_entry = max(before_sunset, key=lambda entry: entry[1]) if before_sunset else min(
            day_entries, key=lambda entry: abs((entry[1] - sunset_dt).total_seconds())
        )
        sunset_index = sunset_entry[0]
        sunset_weather = {
            "temperature_c": _number(_at(hourly.get("temperature_2m"), sunset_index)),
            "relative_humidity_percent": _number(
                _at(hourly.get("relative_humidity_2m"), sunset_index)
            ),
            "dew_point_c": _number(_at(hourly.get("dew_point_2m"), sunset_index)),
        }
    day_start = datetime.fromisoformat(day_key)
    hang_after = max(
        day_start.replace(hour=10),
        sunrise_dt + timedelta(hours=2) if sunrise_dt else day_start.replace(hour=10),
    )
    bring_in_dt = (
        sunset_dt - timedelta(minutes=_bring_in_buffer_minutes(sunset_weather))
        if sunset_dt else day_start.replace(hour=20)
    )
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
    wind_context = {
        "balcony_facing": direction,
        "date": day_key,
        "drying_window": {
            "start": best_start.isoformat(),
            "end": best_end.isoformat(),
        },
        "hourly_observations": [
            {
                "time": part[3].strftime("%H:%M"),
                "wind_direction_from_degrees": _number(
                    _at(hourly.get("wind_direction_10m"), part[2])
                ),
                "wind_speed_kmh": _number(_at(hourly.get("wind_speed_10m"), part[2])),
            }
            for part in window
        ],
    }
    uv_max = _number(_at(daily.get("uv_index_max"), daily_index), 0) if daily_index is not None else 0
    rain_max = _number(_at(daily.get("precipitation_probability_max"), daily_index), 0) if daily_index is not None else 0
    max_temp = _number(_at(daily.get("temperature_2m_max"), daily_index))
    min_temp = _number(_at(daily.get("temperature_2m_min"), daily_index))
    air = weather.get("air_quality") or {}
    air_times = (air.get("hourly") or {}).get("time") or []
    window_time = window[0][3]
    same_day_air_indices = [
        i for i, value in enumerate(air_times)
        if isinstance(value, str)
        and value[:10] == day_key
        and _date(value)
        and _number(_at((air.get("hourly") or {}).get("us_aqi"), i)) is not None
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
    return {
        "date": day_key, "window_start": best_start.isoformat(), "window_end": best_end.isoformat(),
        "window_capacity": raw_capacity, "daily_capacity": sum(part[1] for part in scored),
        "window_hours": len(window),
        "sunset": sunset, "sunrise": sunrise, "sunset_weather": sunset_weather,
        "daylight_window": daylight_window,
        "uv_max": uv_max, "rain_max": rain_max, "max_temp": max_temp,
        "min_temp": min_temp, "aqi": aqi, "pm25": pm25, "dew_close": dew_close,
        "frost": frost,
        "wind_context": wind_context,
        "cloud_cover": cloud_cover,
        "humidity_percent": sum(humidity_values) / len(humidity_values) if humidity_values else None,
        "dew_point_c": sum(dew_values) / len(dew_values) if dew_values else None,
        "wind_speed_kmh": sum(wind_values) / len(wind_values) if wind_values else None,
        "rain_chance": rain_max,
        "surface_pressure_hpa": _number(_at(hourly.get("surface_pressure"), window[0][2])),
        "window_average_capacity": best[0],
    }


def _bring_in_buffer_minutes(sunset_weather):
    if not isinstance(sunset_weather, dict):
        return 90

    risks = []
    humidity = _number(sunset_weather.get("relative_humidity_percent"))
    if humidity is not None:
        risks.append(max(0, min(1, (humidity - 55) / 35)))
    temperature = _number(sunset_weather.get("temperature_c"))
    if temperature is not None:
        risks.append(max(0, min(1, (18 - temperature) / 18)))
    dew_point = _number(sunset_weather.get("dew_point_c"))
    if temperature is not None and dew_point is not None:
        risks.append(max(0, min(1, (4 - (temperature - dew_point)) / 4)))

    if not risks:
        return 90
    risk = sum(risks) / len(risks)
    return max(60, min(120, int(round((60 + 60 * risk) / 15) * 15)))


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
    raw_hang_at = load_data.get("hang_at")
    hang_at = _date(raw_hang_at)
    if raw_hang_at not in (None, "") and hang_at is None:
        raise ValueError("Enter a valid local date and time for hanging laundry.")
    if hang_at and hang_at.tzinfo:
        raise ValueError("Use the forecast's local date and time for hanging laundry.")
    plan_date = hang_at.date().isoformat() if hang_at else today
    current = next((day for day in days if day["date"] == plan_date), None)
    if current is None:
        raise ValueError("Choose a hang date within the available daily forecast.")
    plan_day_label = "today" if plan_date == today else f"the selected day ({current['date']})"
    current_entries = _day_weather(weather, plan_date)
    all_current_entries = [
        (index, parsed) for index, parsed in _hourly_rows(weather)
        if parsed.date().isoformat() == plan_date
    ]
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
    sunset_at = _date(current["sunset"])
    bring_in = None
    if sunset_at and outdoor_possible:
        bring_in = (
            sunset_at - timedelta(minutes=_bring_in_buffer_minutes(current["sunset_weather"]))
        ).isoformat()
        if hang_at and hang_at >= _date(bring_in):
            outdoor_possible = False
            bring_in = None
    else:
        outdoor_possible = False
    setup = str(load_data.get("indoor_setup") or "fan")
    if setup not in INDOOR_FACTORS:
        setup = "fan"
    indoor_factor = INDOOR_FACTORS[setup]
    indoor_capacity = sum(
        _hour_capacity(weather, index, load, direction, indoor_factor)[0]
        for index, _ in all_current_entries
    )
    indoor_rate = indoor_capacity / max(len(all_current_entries), 1)
    indoor_estimate = window_need / max(indoor_rate, 1)
    indoor_estimate_capped = indoor_estimate > MAX_ESTIMATE_HOURS
    indoor_display_hours = min(indoor_estimate, MAX_ESTIMATE_HOURS)
    indoor_time_label = (
        f"More than {MAX_ESTIMATE_HOURS} hours"
        if indoor_estimate_capped else f"About {_format_hours(indoor_display_hours)}"
    )
    indoor_text = (
        f"{indoor_time_label} {INDOOR_LABELS[setup]}. "
        "This uses forecast humidity as a proxy because indoor humidity isn’t measured; "
        "ventilate the room and leave space between items."
    )
    if not outdoor_possible:
        verdict = {"type": "indoor", "label": "DRY INDOORS", "title": f"Give the indoors a go {plan_day_label}."}
        split = f"Skip outdoor drying {plan_day_label}. Move the whole load indoors {INDOOR_LABELS[setup]}; allow about {_format_hours(indoor_estimate)}."
    else:
        outside_h = min(duration, current["window_hours"])
        outside_water = min(window_need, outdoor_capacity)
        remaining = max(0, window_need - outside_water)
        inside_h = remaining / max(indoor_rate, 1)
        if duration <= 4 and daily_hours >= window_need and not load["slow_items"]:
            verdict = {"type": "outside", "label": "GOOD TO GO", "title": "A little fresh air will do it."}
            split = f"Hang outside for around {_format_hours(duration)} in the best window. Check seams and waistbands before bringing everything in."
        else:
            verdict = {"type": "split", "label": "SPLIT PLAN", "title": "Let the outdoors do the first shift."}
            split = f"Give it about {_format_hours(outside_h)} outside, then finish indoors {INDOOR_LABELS[setup]} for roughly {_format_hours(inside_h)}."
    advice = []
    if current["dew_close"]:
        advice.append(f"The dew point is close to the air temperature: skip hanging out {plan_day_label}, as clothes can stay damp or pick up moisture.")
    elif current.get("sunrise") and _date(current["window_start"]) and _date(current["window_start"]) < _date(current["sunrise"]) + timedelta(hours=2):
        advice.append("Wait until morning dew has lifted, around 10–11 AM, before hanging the load.")
    if current["frost"]:
        advice.append("Frost warning: below 2°C, clothes dry very slowly and can stiffen. Check seams, waistbands and pockets indoors.")
    if current["rain_max"] >= 40:
        advice.append("Rain or drizzle is in the forecast; keep the rack indoors and ventilate the room.")
    if current["cloud_cover"] >= 90:
        advice.append("Thick cloud is expected through the best window, so indoor drying is the more reliable choice.")
    colour = load_data.get("colour", "mixed")
    notes = str(load_data.get("notes") or "")
    notes_mark_colourfast = (
        re.search(r"\b(dark|black|navy)\b", notes, re.IGNORECASE)
        and re.search(r"colourfast|colorfast|don't release colou?r|do not release colou?r|doesn't bleed|does not bleed", notes, re.IGNORECASE)
    )
    if current["uv_max"] >= 6 and colour in ("dark", "bright") and not load_data.get("colourfast") and not notes_mark_colourfast:
        advice.append(f"UV is strong {plan_day_label}. Turn dark or bright items inside out or keep them in the shade to reduce fading.")
    elif current["uv_max"] >= 6 and colour in ("white", "mixed"):
        advice.append(f"UV reaches {current['uv_max']:.0f} {plan_day_label}; it can freshen whites, towels and bedsheets. UV helps sanitise, but does not dry clothes by itself.")
    elif current["uv_max"] < 3 and load["bedsheets"]:
        best_uv = max(days, key=lambda day: day["uv_max"])
        if best_uv["date"] != plan_date:
            advice.append(f"UV is low {plan_day_label}. For bedsheets, consider {best_uv['date']} when UV is forecast to reach {best_uv['uv_max']:.0f}.")
    if poor_air:
        advice.append(f"Air quality is poor (AQI {aqi:.0f}" + (f", PM2.5 {current['pm25']:.0f} µg/m³" if current["pm25"] is not None else "") + "); keep clean laundry inside.")
    elif aqi is not None:
        advice.append(f"Air quality looks okay for drying outdoors (AQI {aqi:.0f}).")
    if load["slow_items"]:
        advice.append("Thick items (" + ", ".join(load["slow_items"]) + ") dry slowly; give them an extra spin and finish indoors. Dry woolens flat in shade.")
    if load["thickest_item"]:
        selected = load["thickest_item"]
        gsm_text = (
            f"GSM wasn’t provided, so a general {selected['gsm_assumption']:g} GSM assumption is used"
            if selected["gsm_assumption"] else f"about {selected['gsm']:g} GSM"
        )
        advice.append(
            f"Estimate uses {selected['label']} ({selected['thickness_mm']:g} mm; {gsm_text}) "
            "as the load's slowest item; load size and spacing can change the actual time."
        )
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
    window_day = current
    if hang_at and _date(current["window_end"]) <= hang_at:
        window_day = next(
            (day for day in days if day["date"] > plan_date and day["daylight_window"]),
            current,
        )
    best_window = {
        "start": window_day["window_start"],
        "end": window_day["window_end"],
        "hours": window_day["window_hours"],
    } if window_day["daylight_window"] else None
    chart_entries = current_entries if outdoor_possible else all_current_entries
    chart_factor = 1.0 if outdoor_possible else indoor_factor
    window_start = _date(current["window_start"])
    window_end = _date(current["window_end"])
    cumulative_dried = 0.0
    hourly_contributions = []
    for index, parsed in chart_entries:
        capacity, _ = _hour_capacity(weather, index, load, direction, chart_factor)
        contribution = min(capacity, max(0, window_need - cumulative_dried))
        cumulative_dried += contribution
        hourly_contributions.append({
            "time": parsed.isoformat(),
            "label": _clock_label(parsed.isoformat()),
            "capacity_g": round(capacity, 1),
            "contribution_g": round(contribution, 1),
            "cumulative_percent": round(min(100, cumulative_dried / window_need * 100), 1),
            "best_window": bool(window_start and window_end and window_start <= parsed < window_end),
        })
    hourly_plan = {
        "mode": "outdoor" if outdoor_possible else "indoor",
        "hours": hourly_contributions,
        "target_moisture_g": round(window_need),
        "progress_percent": round(min(100, cumulative_dried / window_need * 100), 1),
    }
    estimated_hours = duration if outdoor_possible else indoor_estimate
    if outdoor_possible and (duration > 4 or load["slow_items"]):
        estimated_hours = outside_h + inside_h
    estimated_finish_at = None
    estimated_finish_label = None
    if hang_at and load["thickest_item"]:
        hang_at = hang_at.replace(tzinfo=None)
        simulation = _forecast_drying_finish(
            weather,
            hang_at,
            load,
            direction,
            indoor_factor,
            _date(bring_in) if outdoor_possible and bring_in else None,
        )
        if simulation:
            estimated_hours, estimated_finish_at = simulation
            estimated_finish_label = _finish_label(estimated_finish_at)
            if outdoor_possible and bring_in:
                bring_in_at = _date(bring_in)
                if estimated_finish_at > bring_in_at:
                    indoor_finish_hours = (
                        estimated_finish_at - bring_in_at
                    ).total_seconds() / 3600
                    split = (
                        f"Bring the load indoors {INDOOR_LABELS[setup]} by "
                        f"{_clock_label(bring_in)} at the latest, then finish indoors "
                        f"for about {_format_hours(indoor_finish_hours)}."
                    )
                    verdict = {
                        "type": "split",
                        "label": "SPLIT PLAN",
                        "title": "Finish drying indoors before evening damp settles.",
                    }
                else:
                    split = (
                        f"Expected dry by {_clock_label(estimated_finish_at.isoformat())}. "
                        f"Bring the load indoors by {_clock_label(bring_in)} at the latest."
                    )
                    verdict = {
                        "type": "outside",
                        "label": "GOOD TO GO",
                        "title": "The load should dry outdoors before the evening cutoff.",
                    }
        else:
            estimated_hours = MAX_ESTIMATE_HOURS + 1
            estimated_finish_label = "Beyond the available forecast"
            if outdoor_possible and bring_in:
                split = (
                    f"Bring the load indoors {INDOOR_LABELS[setup]} by "
                    f"{_clock_label(bring_in)} at the latest. The remaining indoor dry time "
                    "extends beyond the available forecast."
                )
                verdict = {
                    "type": "split",
                    "label": "SPLIT PLAN",
                    "title": "Bring it indoors before the forecast runs out.",
                }
    estimated_hours_capped = estimated_hours > MAX_ESTIMATE_HOURS
    estimated_hours = min(estimated_hours, MAX_ESTIMATE_HOURS)
    if not outdoor_possible:
        bring_in_note = "Keep drying indoors; no outdoor bring-in time is recommended."
    elif estimated_finish_at and bring_in and estimated_finish_at > _date(bring_in):
        bring_in_note = "Latest outdoor cutoff; finish drying indoors afterward."
    elif not estimated_finish_at and estimated_finish_label == "Beyond the available forecast":
        bring_in_note = "Latest outdoor cutoff; the forecast cannot estimate the indoor finish."
    else:
        bring_in_note = "Latest optimal outdoor time; bring it in sooner if dry."
    recommendation_days = 14 if load["bedsheets"] else 7
    future = [day for day in days if day["date"] > plan_date][:recommendation_days]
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
        condition.append(
            f"AQI {day['aqi']:.0f}" if day["aqi"] is not None else "AQI unavailable"
        )
        uv_bonus = min(day["uv_max"], 8) * 0.35
        recommendations.append({
            "date": day["date"],
            "label": label_dt.strftime("%a, %b %d").replace(" 0", " "),
            "conditions": " · ".join(condition) or "Mild conditions",
            "estimated_hours": min(day_hours, MAX_ESTIMATE_HOURS),
            "estimated_hours_capped": day_hours > MAX_ESTIMATE_HOURS,
            "temperature_high_c": day["max_temp"],
            "uv_index": day["uv_max"],
            "rain_chance": day["rain_max"],
            "aqi": day["aqi"],
            "_rank": day_hours - uv_bonus + (1.5 if not day["daylight_window"] else 0),
        })
    best_recommendation_date = (
        min(recommendations, key=lambda day: day["_rank"])["date"] if recommendations else None
    )
    recommendations.sort(key=lambda day: day["date"])
    for day in recommendations:
        del day["_rank"]
        day["is_best_day"] = day["date"] == best_recommendation_date
    condition_parts = []
    if current["max_temp"] is not None and current["min_temp"] is not None:
        condition_parts.append(f"{round(current['min_temp'])}–{round(current['max_temp'])}°C")
    condition_parts.append(f"UV {current['uv_max']:.0f}")
    if current["wind_speed_kmh"] is not None:
        condition_parts.append(f"Wind {current['wind_speed_kmh']:.0f} km/h")
    conditions = " · ".join(condition_parts)
    if current["surface_pressure_hpa"] is not None:
        conditions += f" · {current['surface_pressure_hpa']:.0f} hPa"
    if _number(weather.get("elevation")) is not None:
        conditions += f" · {round(_number(weather.get('elevation')))} m elevation"
    if aqi is not None:
        conditions += f" · AQI {aqi:.0f}"
    window_summary = (
        f"Best window: {_clock_label(window_day['window_start'])}–{_clock_label(window_day['window_end'])}. "
        if window_day["daylight_window"] else "There isn’t a safe daylight window before bring-in time. "
    )
    summary = window_summary + (
        f"Cold air, dew or rain makes outdoor drying a poor bet {plan_day_label}."
        if not outdoor_possible else f"There’s some useful drying time in the forecast for {plan_day_label}."
    )
    return {
        "verdict": verdict,
        "summary": summary,
        "estimated_hours": round(max(0.25, estimated_hours), 2),
        "estimated_hours_capped": estimated_hours_capped,
        "hang_at": hang_at.isoformat() if hang_at else None,
        "estimated_finish_at": estimated_finish_at.isoformat() if estimated_finish_at else None,
        "estimated_finish_label": estimated_finish_label,
        "best_window": best_window,
        "bring_in_at": bring_in,
        "bring_in_note": bring_in_note,
        "split_plan": split,
        "conditions": conditions,
        "indoor_estimate": indoor_text,
        "indoor_estimate_hours": round(indoor_display_hours, 2),
        "indoor_estimate_capped": indoor_estimate_capped,
        "indoor_assumption": "Forecast relative humidity is used as a proxy; room humidity is not measured.",
        "hourly_plan": hourly_plan,
        "advice": advice,
        "planner": {"days": recommendation_days, "recommendations": recommendations},
        "load_summary": {
            "item_count": load["count"], "retained_water_g": round(load["water_g"]),
            "slow_items": load["slow_items"],
            "thickest_item": load["thickest_item"],
        },
        "weather_summary": {
            "date": current["date"],
            "temperature_min_c": current["min_temp"],
            "temperature_max_c": current["max_temp"], "uv_max": current["uv_max"],
            "aqi": current["aqi"], "pm2_5": current["pm25"], "dew_close": current["dew_close"],
            "wind_speed_kmh": current["wind_speed_kmh"],
            "wind_context": current["wind_context"],
            "humidity_percent": current["humidity_percent"],
            "dew_point_c": current["dew_point_c"],
            "cloud_cover_percent": current["cloud_cover"],
            "rain_chance": current["rain_chance"],
            "surface_pressure_hpa": current["surface_pressure_hpa"],
        },
    }


