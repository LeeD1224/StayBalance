from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from staybalance.adapters.web.server import create_handler
from staybalance.adapters.web.state import AppState


class WebApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        dist = Path(self.temp.name) / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<h1>ok</h1>", encoding="utf-8")
        self.addCleanup(self.temp.cleanup)

        settings_file = str(Path(self.temp.name) / "settings.json")
        env = {
            "STAYBALANCE_STORAGE": "memory",
            "STAYBALANCE_PROVIDER": "local_json",
            "STAYBALANCE_PROVIDER_LOCAL_PATH": str(
                ROOT / "fixtures" / "hotels.sample.json"
            ),
            "STAYBALANCE_SETTINGS_FILE": settings_file,
            "STAYBALANCE_RESIDUAL_MODEL": "",
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.state = AppState(settings_file)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), create_handler(self.state, dist)
        )
        self.server.daemon_threads = True
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def request(
        self, path: str, *, method: str = "GET", body: dict | None = None
    ) -> tuple[int, dict]:
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)

    def test_status_and_spa_fallback(self) -> None:
        status, payload = self.request("/api/v1/status")
        self.assertEqual(status, 200)
        self.assertEqual(payload["storage"], "memory")
        status, payload = self.request("/api/v1/nope")
        self.assertEqual((status, payload["error"]["code"]), (404, "not_found"))
        status, payload = self.request("/missing.ico")
        self.assertEqual((status, payload["error"]["code"]), (404, "not_found"))
        with urlopen(self.base + "/recommend", timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"ok", response.read())

    def test_settings_patch_persists_and_unset_restores(self) -> None:
        status, payload = self.request(
            "/api/v1/settings",
            method="PATCH",
            body={"set": {"min_variance_reduction": 0.2}},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["values"]["min_variance_reduction"], 0.2)
        self.assertEqual(self.state.overlay, {"min_variance_reduction": 0.2})

        status, payload = self.request(
            "/api/v1/settings",
            method="PATCH",
            body={"unset": ["min_variance_reduction"]},
        )
        self.assertEqual(status, 200)
        self.assertNotIn("min_variance_reduction", payload["overrides"])

    def test_environment_only_field_is_rejected(self) -> None:
        status, payload = self.request(
            "/api/v1/settings",
            method="PATCH",
            body={"set": {"provider_token": "leak"}},
        )
        self.assertEqual((status, payload["error"]["code"]), (400, "environment_only"))


if __name__ == "__main__":
    unittest.main()
