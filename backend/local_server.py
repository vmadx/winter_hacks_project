"""Run the website and its Python API locally: python backend/local_server.py."""

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app import lambda_handler


ENV_FILE = Path(__file__).with_name(".env")


def _load_local_env():
    if not ENV_FILE.is_file():
        return
    for line_number, line in enumerate(ENV_FILE.read_text(encoding="utf-8").splitlines(), 1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        if "=" not in value:
            raise ValueError(f"{ENV_FILE.name}:{line_number} must use KEY=VALUE format.")
        name, setting = value.split("=", 1)
        name = name.strip()
        if not name:
            raise ValueError(f"{ENV_FILE.name}:{line_number} is missing a variable name.")
        setting = setting.strip()
        if len(setting) >= 2 and setting[0] == setting[-1] and setting[0] in {"'", '"'}:
            setting = setting[1:-1]
        os.environ.setdefault(name, setting)


_load_local_env()

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND), **kwargs)

    def _respond_api(self, method):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        response = lambda_handler({
            "rawPath": self.path,
            "requestContext": {"http": {"method": method}},
            "body": raw,
        }, None)
        body = response["body"].encode("utf-8")
        self.send_response(response["statusCode"])
        for key, value in response["headers"].items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._respond_api("GET")
        else:
            super().do_GET()

    def do_POST(self):
        self._respond_api("POST")


if __name__ == "__main__":
    print("WinterWasher: http://localhost:8000")
    ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
