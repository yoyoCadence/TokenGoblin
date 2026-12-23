"""The local API answers only its own page. Standard library only: python -m unittest discover -s tests"""
import http.client
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "tokengoblin" / "tokengoblin.py"


def load_app(tmp: Path):
    spec = importlib.util.spec_from_file_location("tokengoblin_api_app", APP)
    app = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = app  # dataclasses look their module up while the class is built
    spec.loader.exec_module(app)
    app.BASE_DIR = tmp
    app.DATA_DIR = tmp / "data"
    app.DB_PATH = app.DATA_DIR / "tokengoblin.sqlite"
    app.CONFIG_PATH = tmp / "config.json"
    return app


class LocalApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = load_app(Path(self.tmp.name))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.app.TokenGoblinHandler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, path, skip_host=True)
        sent = {"Host": f"127.0.0.1:{self.port}"}
        sent.update(headers or {})
        data = body.encode("utf-8") if body is not None else b""
        if body is not None:
            sent["Content-Length"] = str(len(data))
        for key, value in sent.items():
            if value is not None:
                conn.putheader(key, value)
        conn.endheaders(data if body is not None else None)
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        return response.status, payload

    def test_own_page_reads_and_writes(self):
        status, _ = self.request("GET", "/api/task-scheduler-command")
        self.assertEqual(status, 200)
        status, _ = self.request("GET", "/api/task-scheduler-command", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(status, 200)
        # gets past the gate: an empty config is then refused by validation (400), not by the gate (403)
        status, body = self.request("POST", "/api/config", "{}", {"Content-Type": "application/json",
                                                                  "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 400, body)

    def test_other_host_names_are_refused(self):
        # a DNS-rebinding page reaches 127.0.0.1 under its own name
        status, _ = self.request("GET", "/api/config", headers={"Host": f"attacker.example:{self.port}"})
        self.assertEqual(status, 403)
        status, _ = self.request("POST", "/api/run", '{"project":"x"}', {"Host": "attacker.example", "Content-Type": "application/json"})
        self.assertEqual(status, 403)

    def test_cross_site_writes_are_refused(self):
        # a form or a no-preflight fetch from another site sends text/plain
        status, _ = self.request("POST", "/api/config", "{}", {"Content-Type": "text/plain"})
        self.assertEqual(status, 403)
        status, _ = self.request("POST", "/api/run", "{}", {"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertFalse(self.app.CONFIG_PATH.exists())


if __name__ == "__main__":
    unittest.main()
