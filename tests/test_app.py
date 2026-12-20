import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import app


def forecast(hours=24, temperature=8, humidity=55, dew_point=0, rain=0, uv=3, days=1):
    base = datetime.fromisoformat("2026-12-20").date()
    dates = [(base + timedelta(days=offset)).isoformat() for offset in range(days)]
    times = [
        f"{date}T{hour:02d}:00"
        for date in dates
        for hour in range(24 if days > 1 else hours)
    ]
    return {
        "hourly": {
            "time": times,
            "temperature_2m": [temperature] * len(times),
            "relative_humidity_2m": [humidity] * len(times),
            "dew_point_2m": [dew_point] * len(times),
            "surface_pressure": [1010] * len(times),
            "wind_speed_10m": [5] * len(times),
            "wind_direction_10m": [0] * len(times),
            "cloud_cover": [20] * len(times),
            "precipitation_probability": [rain] * len(times),
            "uv_index": [uv] * len(times),
        },
        "daily": {
            "time": dates,
            "sunrise": [f"{date}T07:00" for date in dates],
            "sunset": [f"{date}T17:00" for date in dates],
            "uv_index_max": [uv] * days,
            "precipitation_probability_max": [rain] * days,
            "temperature_2m_max": [temperature + 3] * days,
            "temperature_2m_min": [temperature - 3] * days,
        },
        "air_quality": {
            "hourly": {
                "time": times[:min(len(times), 24 * 5)],
                "us_aqi": [30] * min(len(times), 24 * 5),
                "pm2_5": [8] * min(len(times), 24 * 5),
                "pm10": [15] * min(len(times), 24 * 5),
            }
        },
    }


class DryingPlanTests(unittest.TestCase):
    def test_requires_at_least_one_item(self):
        with self.assertRaisesRegex(ValueError, "at least one"):
            app._build_result(forecast(), {"regular": {}, "winter": {}})

    def test_plan_contains_window_and_indoor_fallback(self):
        result = app._build_result(
            forecast(), {"regular": {"tops": 3, "towels": 1}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertIn(result["verdict"]["type"], {"outside", "split", "indoor"})
        self.assertNotEqual(result["verdict"]["type"], "indoor")
        self.assertIsNotNone(result["best_window"]["start"])
        self.assertIn("fan", result["indoor_estimate"])
        self.assertEqual(result["planner"]["days"], 7)
        self.assertTrue(result["bring_in_at"])

    def test_best_window_waits_for_morning_dew_and_ends_before_bring_in(self):
        weather = forecast()
        weather["daily"]["sunset"] = ["2026-12-20T14:00"]
        result = app._build_result(
            weather, {"regular": {"tops": 2}, "winter": {}, "balcony_direction": "S"}
        )
        start = datetime.fromisoformat(result["best_window"]["start"])
        end = datetime.fromisoformat(result["best_window"]["end"])
        self.assertGreaterEqual(start.hour, 10)
        self.assertLessEqual(end, datetime.fromisoformat("2026-12-20T13:15"))

    def test_poor_air_quality_recommends_indoor_drying(self):
        weather = forecast()
        weather["air_quality"]["hourly"]["us_aqi"] = [
            145
        ] * len(weather["air_quality"]["hourly"]["time"])
        result = app._build_result(
            weather, {"regular": {"tops": 2}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(result["verdict"]["type"], "indoor")
        self.assertTrue(any("AQI 145" in tip for tip in result["advice"]))

    def test_thick_cloud_recommends_indoor_drying(self):
        weather = forecast()
        weather["hourly"]["cloud_cover"] = [98] * 24
        result = app._build_result(
            weather, {"regular": {"tops": 2}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(result["verdict"]["type"], "indoor")
        self.assertTrue(any("Thick cloud" in tip for tip in result["advice"]))

    def test_bedsheets_get_fourteen_day_planner(self):
        result = app._build_result(
            forecast(), {"regular": {"bedsheets": 1}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(result["planner"]["days"], 14)

    def test_bedsheet_chat_leads_with_best_day_and_uses_sheet_only_estimate(self):
        response = app.lambda_handler({
            "rawPath": "/api/chat",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({
                "message": "What's the best day to dry 10 bedsheets?",
                "weather": forecast(days=15),
                "load": {
                    "regular": {"tops": 10, "bedsheets": 0},
                    "winter": {},
                    "notes": "There are 3 hoodies too",
                    "balcony_direction": "S",
                    "indoor_setup": "fan",
                },
                "result": {"planner": {"days": 7, "recommendations": []}},
            }),
        }, None)
        reply = json.loads(response["body"])["reply"]
        self.assertTrue(reply.startswith("I compared 14 full upcoming forecast days"))
        self.assertIn("The top-ranked day for 10 bedsheets is", reply)
        self.assertIn("UV index", reply)
        self.assertIn("forecast high", reply)
        self.assertIn("rain chance", reply)
        self.assertIn("for 10 bedsheets", reply)
        self.assertEqual(json.loads(response["body"])["mode"], "deterministic")
        recommendations = app._build_result(
            forecast(days=15), {
                "regular": {"bedsheets": 1},
                "winter": {},
                "balcony_direction": "S",
            }
        )["planner"]["recommendations"]
        self.assertIn("I compared 14 full upcoming forecast days", reply)
        self.assertIn(recommendations[0]["label"], reply)
        self.assertIn(recommendations[1]["label"], reply)

    def test_bedsheet_chat_without_weather_explains_location_requirement(self):
        reply = app._rule_based_reply(
            "When should I wash my bedsheets?",
            {},
            None,
        )
        self.assertIn("14-day forecast", reply)
        self.assertIn("Use my location", reply)

    def test_chat_answers_other_prompts_with_forecast_basis(self):
        weather = forecast(days=15, temperature=12, uv=5)
        load = {
            "regular": {"tops": 2},
            "winter": {},
            "balcony_direction": "S",
            "indoor_setup": "fan",
        }
        response = app.lambda_handler({
            "rawPath": "/api/chat",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({
                "message": "Can I dry a jacket today?",
                "weather": weather,
                "load": load,
            }),
        }, None)
        reply = json.loads(response["body"])["reply"]
        self.assertIn("For a thick jacket", reply)
        self.assertIn("Forecast basis: I used your local weather forecast", reply)
        self.assertIn("high of 15°C", reply)
        self.assertIn("UV index 5", reply)
        self.assertIn("7 full upcoming days", reply)

    def test_chat_with_forecast_but_no_load_still_explains_available_data(self):
        response = app.lambda_handler({
            "rawPath": "/api/chat",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({
                "message": "What is the weather like for drying?",
                "weather": forecast(temperature=12, uv=5),
                "load": {"regular": {}, "winter": {}},
            }),
        }, None)
        reply = json.loads(response["body"])["reply"]
        self.assertIn("local forecast loaded", reply)
        self.assertIn("Forecast basis:", reply)
        self.assertIn("high of 15°C", reply)

    def test_fifteen_day_forecast_provides_fourteen_full_future_days(self):
        result = app._build_result(
            forecast(days=15), {"regular": {"bedsheets": 1}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(len(result["planner"]["recommendations"]), 14)
        self.assertIn("UV", result["planner"]["recommendations"][0]["conditions"])
        self.assertIsNotNone(result["planner"]["recommendations"][0]["temperature_high_c"])

    def test_winter_gsm_contributes_water_load_in_grams(self):
        profile = app._load_profile({
            "regular": {},
            "winter": {"hoodie": {"count": 1, "gsm": 340}},
        })
        self.assertAlmostEqual(profile["water_g"], 340 * 1.7 * 0.8)

    def test_note_hoodie_count_requires_confirmation_and_preserves_form_value(self):
        result = app._build_result(forecast(), {
            "regular": {"tops": 1},
            "winter": {"hoodie": {"count": 0, "gsm": 340}},
            "notes": "there are 3 hoodies",
            "balcony_direction": "S",
        })
        self.assertTrue(any("Confirm in chat" in tip for tip in result["advice"]))
        reply = app._rule_based_reply("Here is my plan", {
            "notes": "there are 3 hoodies",
            "winter": {"hoodie": {"count": 0}},
        }, result)
        self.assertIn("Reply yes", reply)

    def test_note_colourfast_dark_items_skip_uv_fading_warning(self):
        weather = forecast(temperature=15, humidity=35, dew_point=2, uv=8)
        result = app._build_result(weather, {
            "regular": {"tops": 1},
            "winter": {},
            "colour": "dark",
            "notes": "dark clothes that don't release color",
        })
        self.assertFalse(any("Turn dark or bright items" in tip for tip in result["advice"]))

    def test_http_handler_validates_payload_and_chat(self):
        invalid = app.lambda_handler({
            "rawPath": "/api/calculate",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"weather": forecast(), "load": {"regular": {}}}),
        }, None)
        self.assertEqual(invalid["statusCode"], 400)
        chat = app.lambda_handler({
            "rawPath": "/api/chat",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"message": "winter drying tips"}),
        }, None)
        self.assertEqual(chat["statusCode"], 200)
        self.assertIn("winter", json.loads(chat["body"])["reply"].lower())


if __name__ == "__main__":
    unittest.main()
