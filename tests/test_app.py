import json
import os
import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import app
import assistant
import planner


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
    def setUp(self):
        self.bedrock_env = patch.dict(os.environ, {
            "BEDROCK_MODEL_ID": "",
            "GEMINI_API_KEY": "",
        })
        self.bedrock_env.start()
        self.addCleanup(self.bedrock_env.stop)

    def test_requires_at_least_one_item(self):
        with self.assertRaisesRegex(ValueError, "at least one"):
            planner._build_result(forecast(), {"regular": {}, "winter": {}})

    def test_plan_contains_window_and_indoor_fallback(self):
        result = planner._build_result(
            forecast(), {"regular": {"tops": 3, "towels": 1}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertIn(result["verdict"]["type"], {"outside", "split", "indoor"})
        self.assertNotEqual(result["verdict"]["type"], "indoor")
        self.assertIsNotNone(result["best_window"]["start"])
        self.assertIn("fan", result["indoor_estimate"])
        self.assertEqual(result["planner"]["days"], 7)
        self.assertTrue(result["bring_in_at"])

    def test_plan_exposes_wind_observations_for_the_selected_balcony(self):
        weather = forecast()
        weather["hourly"]["wind_direction_10m"] = [157.5] * 24
        weather["hourly"]["wind_speed_10m"] = [8] * 24
        result = planner._build_result(weather, {
            "regular": {"tops": 1}, "winter": {}, "balcony_direction": "SW",
        })

        context = result["weather_summary"]["wind_context"]
        self.assertEqual(context["balcony_facing"], "SW")
        self.assertTrue(context["hourly_observations"])
        self.assertTrue(all(
            observation["wind_direction_from_degrees"] == 157.5
            for observation in context["hourly_observations"]
        ))
        self.assertFalse(any("wind flows outward" in tip.lower() for tip in result["advice"]))

    def test_best_window_waits_for_morning_dew_and_ends_before_bring_in(self):
        weather = forecast()
        weather["daily"]["sunset"] = ["2026-12-20T14:00"]
        result = planner._build_result(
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
        result = planner._build_result(
            weather, {"regular": {"tops": 2}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(result["verdict"]["type"], "indoor")
        self.assertTrue(any("AQI 145" in tip for tip in result["advice"]))

    def test_humid_warm_outdoor_forecast_does_not_saturate_indoor_estimate(self):
        weather = forecast(temperature=27, humidity=75, dew_point=22)
        weather["air_quality"]["hourly"]["us_aqi"] = [
            145
        ] * len(weather["air_quality"]["hourly"]["time"])
        result = planner._build_result(weather, {
            "regular": {"tops": 1},
            "winter": {},
            "indoor_setup": "still",
        })

        self.assertEqual(result["hourly_plan"]["mode"], "indoor")
        self.assertFalse(result["indoor_estimate_capped"])
        self.assertLess(result["indoor_estimate_hours"], 72)
        self.assertEqual(len(result["hourly_plan"]["hours"]), 24)
        contributions = [hour["contribution_g"] for hour in result["hourly_plan"]["hours"]]
        self.assertGreater(sum(contributions), 0)
        self.assertEqual(
            result["hourly_plan"]["hours"][-1]["cumulative_percent"],
            result["hourly_plan"]["progress_percent"],
        )
        self.assertIn("humidity is used as a proxy", result["indoor_assumption"])

    def test_thick_cloud_recommends_indoor_drying(self):
        weather = forecast()
        weather["hourly"]["cloud_cover"] = [98] * 24
        result = planner._build_result(
            weather, {"regular": {"tops": 2}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(result["verdict"]["type"], "indoor")
        self.assertTrue(any("Thick cloud" in tip for tip in result["advice"]))

    def test_bedsheets_get_fourteen_day_planner(self):
        result = planner._build_result(
            forecast(), {"regular": {"bedsheets": 1}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(result["planner"]["days"], 14)

    def test_chat_without_model_uses_labeled_deterministic_plan_fallback(self):
        response = app.lambda_handler({
            "rawPath": "/api/chat",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({
                "message": "Can I dry a jacket today?",
                "weather": forecast(days=15, temperature=12, uv=5),
                "load": {"regular": {"tops": 2}, "winter": {}, "indoor_setup": "fan"},
            }),
        }, None)
        body = json.loads(response["body"])
        self.assertEqual(body["mode"], "deterministic")
        self.assertIn("For the load currently selected", body["reply"])
        self.assertIn("forecast high 15°C", body["reply"])
        self.assertIn("indoor conditions are approximate", body["reply"])

    def test_chat_without_weather_identifies_missing_forecast(self):
        response = app.lambda_handler({
            "rawPath": "/api/chat",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"message": "When should I dry my bedsheets?"}),
        }, None)
        self.assertIn("Load your local forecast", json.loads(response["body"])["reply"])

    def test_agent_receives_instructions_forecast_and_conversation_history(self):
        weather = forecast(days=2)
        history = [{"role": "user", "content": "What about sheets?"}]
        fake_agent = object()
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0"}):
            with patch.object(assistant, "_create_agent", return_value=fake_agent) as create_agent:
                with patch.object(assistant, "_invoke_agent", return_value="Bedrock answer") as invoke:
                    reply, mode = assistant.generate_reply(
                        "Which day is best?", {"regular": {"bedsheets": 1}},
                        None, weather, history, {"job": "field work"}, "2026-12-20T08:00",
                    )

        self.assertEqual((reply, mode), ("Bedrock answer", "bedrock"))
        instructions = create_agent.call_args.args[1]
        self.assertIn("Answer the user's actual question directly", instructions)
        context = json.loads(invoke.call_args.args[1].split("\n", 1)[1])
        self.assertEqual(context["conversation_history"], history)
        self.assertEqual(context["latest_message"], "Which day is best?")
        self.assertEqual(context["user_profile"], {"job": "field work"})
        self.assertEqual(context["forecast_local_now"], "2026-12-20T08:00")
        self.assertEqual(context["forecast"]["today"], "2026-12-20")

    def test_fit_check_without_bedrock_reports_unavailable_and_returns_no_advice(self):
        weather = forecast(days=2, temperature=20, rain=20)
        for index, timestamp in enumerate(weather["hourly"]["time"]):
            date, hour = timestamp[:10], int(timestamp[11:13])
            if date == "2026-12-20" and hour >= 18:
                weather["hourly"]["temperature_2m"][index] = 14
            elif date == "2026-12-21" and hour <= 6:
                weather["hourly"]["temperature_2m"][index] = 10
        response = app.lambda_handler({
            "rawPath": "/api/fit-check",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({
                "weather": weather,
                "user_profile": {"job": "field work"},
                "local_now": "2026-12-20T08:30",
            }),
        }, None)
        body = json.loads(response["body"])

        self.assertEqual(response["statusCode"], 503)
        self.assertIn("BEDROCK_MODEL_ID", body["error"])
        self.assertNotIn("reply", body)

        telemetry = assistant._fit_check_telemetry(weather, "2026-12-20T08:30")
        self.assertEqual(telemetry["overnight_low_c"], 10)

    def test_chat_does_not_generate_wardrobe_advice_without_bedrock(self):
        with self.assertRaisesRegex(assistant.BedrockConfigurationError, "Wardrobe advice is unavailable"):
            assistant.generate_reply(
                "Will it get cold tonight; should I carry a scarf?",
                {}, None, forecast(days=2, temperature=20),
                user_profile={"job": "field work"},
                local_now="2026-12-20T08:30",
            )

    def test_fit_check_passes_profile_and_telemetry_to_bedrock(self):
        fake_agent = object()
        weather = forecast(days=2, temperature=14)
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0"}):
            with patch.object(assistant, "_create_agent", return_value=fake_agent) as create_agent:
                with patch.object(assistant, "_invoke_agent", return_value="Carry a light layer.") as invoke:
                    reply, mode, telemetry, notice = assistant.generate_fit_check(
                        weather, {"job": "office work"}, "2026-12-20T08:00",
                    )

        self.assertEqual((reply, mode), ("Carry a light layer.", "bedrock"))
        self.assertEqual(telemetry["local_time"], "08:00")
        self.assertFalse(create_agent.call_args.kwargs["include_drying_tool"])
        self.assertIn("Do not apply fixed numeric cutoffs", create_agent.call_args.args[1])
        context = json.loads(invoke.call_args.args[1].split("\n", 1)[1])
        self.assertEqual(context["user_profile"], {"job": "office work"})
        self.assertEqual(context["forecast_telemetry"]["local_date"], "2026-12-20")
        self.assertIn("grounded", notice)

    def test_fit_check_uses_gemini_when_key_is_configured(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key-not-a-real-secret",
            "GEMINI_MODEL_ID": "gemini-test",
            "BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0",
        }):
            with patch.object(assistant, "_invoke_gemini", return_value="Forecast-based outfit advice.") as invoke:
                reply, mode, _, notice = assistant.generate_fit_check(
                    forecast(days=2), {"job": "office work"}, "2026-12-20T08:00",
                )

        self.assertEqual((reply, mode), ("Forecast-based outfit advice.", "gemini"))
        self.assertIn("Gemini", notice)
        self.assertIn("Do not apply fixed numeric cutoffs", invoke.call_args.args[0])

    def test_gemini_request_sends_api_key_in_header_and_extracts_text(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({
                    "candidates": [{
                        "content": {"parts": [{"text": "A useful summary."}]}
                    }]
                }).encode("utf-8")

        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key-not-a-real-secret",
            "GEMINI_MODEL_ID": "gemini-test",
        }):
            with patch.object(assistant, "urlopen", return_value=FakeResponse()) as urlopen:
                answer = assistant._invoke_gemini("Instructions", "Prompt")

        request = urlopen.call_args.args[0]
        self.assertEqual(answer, "A useful summary.")
        self.assertEqual(request.get_header("X-goog-api-key"), "test-key-not-a-real-secret")
        self.assertNotIn("test-key-not-a-real-secret", request.full_url)

    def test_fit_check_propagates_bedrock_failure_without_generating_advice(self):
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0"}):
            with patch.object(assistant, "_create_agent", return_value=object()):
                with patch.object(
                    assistant, "_invoke_agent", side_effect=assistant.BedrockInvocationError("model unavailable")
                ):
                    with self.assertRaisesRegex(assistant.BedrockInvocationError, "model unavailable"):
                        assistant.generate_fit_check(
                            forecast(temperature=12), {}, "2026-12-20T08:00",
                        )

    def test_wind_summary_uses_bedrock_for_direction_interpretation(self):
        weather = forecast()
        weather["hourly"]["wind_direction_10m"] = [157.5] * 24
        plan = planner._build_result(weather, {
            "regular": {"tops": 1}, "winter": {}, "balcony_direction": "SW",
        })
        wind_context = plan["weather_summary"]["wind_context"]

        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0"}):
            with patch.object(assistant, "_create_agent", return_value=object()) as create_agent:
                with patch.object(
                    assistant, "_invoke_agent",
                    return_value="SSE winds may give the southwest-facing rack a useful cross-breeze.",
                ) as invoke:
                    summary = assistant.generate_wind_summary(wind_context)

        self.assertEqual(
            summary,
            "SSE winds may give the southwest-facing rack a useful cross-breeze.",
        )
        self.assertFalse(create_agent.call_args.kwargs["include_drying_tool"])
        self.assertIn("Wind bearings indicate where the wind comes from", create_agent.call_args.args[1])
        prompt_context = json.loads(invoke.call_args.args[1].split("\n", 1)[1])
        self.assertEqual(prompt_context["balcony_facing"], "SW")
        self.assertEqual(prompt_context["hourly_observations"][0]["wind_direction_from_degrees"], 157.5)

    def test_bedrock_validation_error_includes_provider_detail(self):
        class FakeClientError(Exception):
            def __init__(self, message):
                self.response = {
                    "Error": {
                        "Code": "ValidationException",
                        "Message": message,
                    }
                }

        class FakeBotoCoreError(Exception):
            pass

        fake_botocore = types.ModuleType("botocore")
        fake_botocore.__path__ = []
        fake_exceptions = types.ModuleType("botocore.exceptions")
        fake_exceptions.BotoCoreError = FakeBotoCoreError
        fake_exceptions.ClientError = FakeClientError
        fake_botocore.exceptions = fake_exceptions

        def fail_with_validation_error(prompt):
            raise FakeClientError("The provided model identifier is invalid.")

        with patch.dict(sys.modules, {
            "botocore": fake_botocore,
            "botocore.exceptions": fake_exceptions,
        }):
            with self.assertRaisesRegex(
                assistant.BedrockInvocationError,
                "The provided model identifier is invalid",
            ):
                assistant._invoke_agent(fail_with_validation_error, "prompt")

    def test_bedrock_operation_not_allowed_identifies_account_restriction(self):
        class FakeClientError(Exception):
            response = {
                "Error": {"Code": "ValidationException", "Message": "Operation not allowed"}
            }

        class FakeBotoCoreError(Exception):
            pass

        fake_botocore = types.ModuleType("botocore")
        fake_botocore.__path__ = []
        fake_exceptions = types.ModuleType("botocore.exceptions")
        fake_exceptions.BotoCoreError = FakeBotoCoreError
        fake_exceptions.ClientError = FakeClientError
        fake_botocore.exceptions = fake_exceptions

        def fail_with_restriction(prompt):
            raise FakeClientError()

        with patch.dict(sys.modules, {
            "botocore": fake_botocore,
            "botocore.exceptions": fake_exceptions,
        }):
            with self.assertRaisesRegex(
                assistant.BedrockInvocationError,
                "account security restriction",
            ):
                assistant._invoke_agent(fail_with_restriction, "prompt")

    def test_agent_plan_tool_calculates_for_the_requested_load(self):
        captured = {}

        def fake_agent(**kwargs):
            captured.update(kwargs)
            return kwargs

        strands = types.ModuleType("strands")
        strands.Agent = fake_agent
        strands.tool = lambda function: function
        strands_models = types.ModuleType("strands.models")
        strands_models.BedrockModel = lambda **kwargs: kwargs
        with patch.dict(sys.modules, {"strands": strands, "strands.models": strands_models}):
            assistant._create_agent("test-model", "test instructions", forecast(days=15))

        self.assertEqual(captured["system_prompt"], "test instructions")
        self.assertEqual(len(captured["tools"]), 1)
        plan = captured["tools"][0]({
            "regular": {"bedsheets": 1},
            "winter": {},
            "balcony_direction": "S",
        })
        self.assertEqual(plan["recommendations"][0]["date"], "2026-12-21")
        self.assertIn("hourly_plan", plan)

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
        self.assertIn("forecast data", reply)
        self.assertIn("general fabric-care questions", reply)

    def test_fifteen_day_forecast_provides_fourteen_full_future_days(self):
        result = planner._build_result(
            forecast(days=15), {"regular": {"bedsheets": 1}, "winter": {}, "balcony_direction": "S"}
        )
        self.assertEqual(len(result["planner"]["recommendations"]), 14)
        self.assertIn("UV", result["planner"]["recommendations"][0]["conditions"])
        self.assertIsNotNone(result["planner"]["recommendations"][0]["temperature_high_c"])

    def test_unknown_custom_gsm_uses_labeled_general_assumption(self):
        profile = planner._load_profile({
            "thickest_item": {
                "key": "other", "label": "Wool rug", "thickness_mm": 4, "gsm": 0,
            }
        })

        self.assertEqual(profile["thickest_item"]["gsm"], 0)
        self.assertEqual(profile["thickest_item"]["gsm_assumption"], 350)
        self.assertAlmostEqual(profile["water_g"], 350 * 0.7 * 4 / 2)

    def test_hang_time_estimate_crosses_night_and_reports_local_finish_date(self):
        weather = forecast(days=15, temperature=25, humidity=20, dew_point=10)
        result = planner._build_result(weather, {
            "thickest_item": {
                "key": "other", "label": "Razai", "thickness_mm": 2, "gsm": 0,
            },
            "hang_at": "2026-12-20T23:30",
            "balcony_direction": "S",
        })

        finish = datetime.fromisoformat(result["estimated_finish_at"])
        self.assertGreater(finish, datetime.fromisoformat("2026-12-20T23:30"))
        self.assertGreater(finish.date(), datetime.fromisoformat("2026-12-20").date())
        self.assertIn(f"{finish.strftime('%a, %b')} {finish.day}", result["estimated_finish_label"])
        self.assertFalse(result["estimated_hours_capped"])
        self.assertGreater(
            datetime.fromisoformat(result["best_window"]["start"]),
            datetime.fromisoformat("2026-12-20T23:30"),
        )
        self.assertIsNone(result["bring_in_at"])
        self.assertIn("Keep drying indoors", result["bring_in_note"])

    def test_bring_in_cutoff_moves_earlier_for_cold_humid_evening(self):
        load = {
            "thickest_item": {"key": "tshirt"},
            "hang_at": "2026-12-20T10:00",
            "balcony_direction": "SW",
        }
        warm_weather = forecast(temperature=30, humidity=20, dew_point=10)
        cold_humid_weather = forecast(temperature=12, humidity=90, dew_point=8)

        warm = planner._build_result(warm_weather, load)
        cold_humid = planner._build_result(cold_humid_weather, load)

        self.assertEqual(warm["bring_in_at"], "2026-12-20T16:00:00")
        self.assertLess(
            datetime.fromisoformat(cold_humid["bring_in_at"]),
            datetime.fromisoformat(warm["bring_in_at"]),
        )

    def test_drying_after_sunset_switches_to_indoor_finish_at_bring_in(self):
        weather = forecast(days=2, temperature=20, humidity=55, dew_point=0)
        result = planner._build_result(weather, {
            "thickest_item": {
                "key": "other", "label": "Razai", "thickness_mm": 2, "gsm": 0,
            },
            "hang_at": "2026-12-20T15:00",
            "balcony_direction": "SW",
            "indoor_setup": "fan",
        })

        bring_in = datetime.fromisoformat(result["bring_in_at"])
        finish = datetime.fromisoformat(result["estimated_finish_at"])
        self.assertEqual(bring_in, datetime.fromisoformat("2026-12-20T16:00"))
        self.assertGreater(finish, datetime.fromisoformat("2026-12-20T17:00"))
        self.assertIn("finish indoors", result["split_plan"])
        self.assertIn("Latest outdoor cutoff", result["bring_in_note"])

    def test_high_nighttime_humidity_delays_the_finish_estimate(self):
        dry_night = forecast(days=15, temperature=25, humidity=20, dew_point=10)
        humid_night = forecast(days=15, temperature=25, humidity=20, dew_point=10)
        for index, timestamp in enumerate(humid_night["hourly"]["time"]):
            hour = int(timestamp[11:13])
            if hour >= 22 or hour < 6:
                humid_night["hourly"]["relative_humidity_2m"][index] = 100
        load = {
            "thickest_item": {
                "key": "other", "label": "Razai", "thickness_mm": 2, "gsm": 0,
            },
            "hang_at": "2026-12-20T22:00",
            "balcony_direction": "S",
        }

        dry_finish = datetime.fromisoformat(
            planner._build_result(dry_night, load)["estimated_finish_at"]
        )
        humid_finish = datetime.fromisoformat(
            planner._build_result(humid_night, load)["estimated_finish_at"]
        )
        self.assertGreater(humid_finish, dry_finish)

    def test_recommendations_are_chronological_and_always_state_aqi(self):
        weather = forecast(days=8)
        weather["air_quality"]["hourly"]["us_aqi"] = [
            None
        ] * len(weather["air_quality"]["hourly"]["time"])
        result = planner._build_result(weather, {
            "regular": {"tops": 1}, "winter": {}, "balcony_direction": "S",
        })
        recommendations = result["planner"]["recommendations"]

        dates = [day["date"] for day in recommendations]
        self.assertEqual(dates, sorted(dates))
        self.assertTrue(all("AQI unavailable" in day["conditions"] for day in recommendations))
        self.assertEqual(sum(day["is_best_day"] for day in recommendations), 1)

    def test_hang_time_outside_forecast_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "within the available hourly forecast"):
            planner._build_result(forecast(hours=10), {
                "thickest_item": {
                    "key": "other", "label": "Razai", "thickness_mm": 2, "gsm": 0,
                },
                "hang_at": "2026-12-20T10:00",
                "balcony_direction": "S",
            })

    def test_winter_gsm_contributes_water_load_in_grams(self):
        profile = planner._load_profile({
            "regular": {},
            "winter": {"hoodie": {"count": 1, "gsm": 340}},
        })
        self.assertAlmostEqual(profile["water_g"], 340 * 1.7 * 0.8)

    def test_note_hoodie_count_requires_confirmation_without_changing_load(self):
        load = {
            "regular": {"tops": 1},
            "winter": {"hoodie": {"count": 0, "gsm": 340}},
            "notes": "there are 3 hoodies",
            "balcony_direction": "S",
        }
        result = planner._build_result(forecast(), load)
        self.assertTrue(any("Confirm in chat" in tip for tip in result["advice"]))
        self.assertEqual(load["winter"]["hoodie"]["count"], 0)

    def test_note_colourfast_dark_items_skip_uv_fading_warning(self):
        weather = forecast(temperature=15, humidity=35, dew_point=2, uv=8)
        result = planner._build_result(weather, {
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
        self.assertIn("forecast", json.loads(chat["body"])["reply"].lower())

    def test_calculate_returns_plan_and_explicit_wind_summary_status_without_bedrock(self):
        response = app.lambda_handler({
            "rawPath": "/api/calculate",
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({
                "weather": forecast(),
                "load": {"regular": {"tops": 1}, "balcony_direction": "SW"},
            }),
        }, None)
        body = json.loads(response["body"])

        self.assertEqual(response["statusCode"], 200)
        self.assertIn("estimated_hours", body)
        self.assertIsNone(body["wind_summary"])
        self.assertIn("BEDROCK_MODEL_ID", body["wind_summary_error"])


if __name__ == "__main__":
    unittest.main()
