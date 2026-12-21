"""HTTP entry point for the WinterWasher API."""

import json
import logging

from assistant import (
    BedrockConfigurationError,
    BedrockInvocationError,
    generate_fit_check,
    generate_reply,
    generate_wind_summary,
)
from planner import _build_result, _load_profile

logger = logging.getLogger(__name__)


def _response(status, body):
    return {
        "statusCode": status,
        "headers": {
            "content-type": "application/json; charset=utf-8",
            "cache-control": "no-store",
        },
        "body": json.dumps(body, separators=(",", ":"), allow_nan=False),
    }


def lambda_handler(event, context):
    """Handle HTTP API Gateway v2 routes and return JSON."""
    try:
        method = (
            event.get("requestContext", {}).get("http", {}).get("method")
            or event.get("httpMethod")
            or "GET"
        ).upper()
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
            result = _build_result(payload.get("weather"), payload.get("load"))
            try:
                result["wind_summary"] = generate_wind_summary(
                    result["weather_summary"]["wind_context"]
                )
                result["wind_summary_error"] = None
            except (BedrockConfigurationError, BedrockInvocationError) as error:
                logger.warning("Bedrock wind summary unavailable: %s", error)
                result["wind_summary"] = None
                result["wind_summary_error"] = str(error)
            return _response(200, result)
        if path.endswith("/fit-check"):
            weather = payload.get("weather")
            user_profile = payload.get("user_profile") or {}
            local_now = payload.get("local_now")
            if not isinstance(user_profile, dict):
                raise ValueError("User profile must be a JSON object.")
            if not isinstance(local_now, str):
                raise ValueError("Provide the current local date and time for the forecast location.")
            reply, mode, telemetry, notice = generate_fit_check(weather, user_profile, local_now)
            return _response(200, {
                "reply": reply,
                "mode": mode,
                "telemetry": telemetry,
                "notice": notice,
            })
        if path.endswith("/chat"):
            message = payload.get("message", "")
            if not isinstance(message, str) or not message.strip():
                return _response(400, {"error": "Write a question before sending."})

            load = payload.get("load") or {}
            weather = payload.get("weather")
            result = payload.get("result")
            user_profile = payload.get("user_profile") or {}
            local_now = payload.get("local_now")
            if not isinstance(load, dict):
                raise ValueError("Load must be a JSON object.")
            if not isinstance(user_profile, dict):
                raise ValueError("User profile must be a JSON object.")
            if local_now is not None and not isinstance(local_now, str):
                raise ValueError("Local time must be a string.")
            if weather is not None and not isinstance(weather, dict):
                raise ValueError("Weather must be a JSON object.")
            if not isinstance(result, dict):
                result = None
            if result is None and weather and _load_profile(load)["count"]:
                result = _build_result(weather, load)

            reply, mode = generate_reply(
                message=message.strip(),
                load=load,
                result=result,
                weather=weather,
                history=payload.get("history"),
                user_profile=user_profile,
                local_now=local_now,
            )
            return _response(200, {"reply": reply, "mode": mode})
        return _response(404, {"error": "Route not found."})
    except (ValueError, TypeError, json.JSONDecodeError) as error:
        return _response(400, {"error": str(error)})
    except (BedrockConfigurationError, BedrockInvocationError) as error:
        logger.warning("Bedrock request failed: %s", error)
        return _response(503, {"error": str(error)})
    except Exception:
        logger.exception("Unexpected WinterWasher API error")
        return _response(500, {"error": "The planning service encountered an unexpected error."})
