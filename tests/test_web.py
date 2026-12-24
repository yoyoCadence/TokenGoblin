"""Static files and run detail endpoint of the local UI server. Standard library only."""
import http.client
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_schedule import load_app  # noqa: E402


class WebTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = load_app(Path(self.tmp.name))
        self.app.init_project()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.app.TokenGoblinHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path):
        port = self.server.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res.status, res.getheader("Content-Type"), body

    def test_ui_files_have_fixed_types_even_when_the_system_mapping_is_wrong(self):
        # simulate a Windows registry that maps .js and .css to text/plain
        original = self.app.mimetypes.guess_type
        self.app.mimetypes.guess_type = lambda *_a, **_k: ("text/plain", None)
        self.addCleanup(setattr, self.app.mimetypes, "guess_type", original)
        for path, expected in (("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")):
            status, content_type, _ = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(content_type.startswith(expected), f"{path}: {content_type}")

    def test_a_run_id_that_is_not_a_number_is_not_found(self):
        status, _, body = self.get("/api/run/abc")
        self.assertEqual(status, 404)
        self.assertIn(b"Run not found", body)

    def test_an_unknown_run_is_not_found(self):
        status, _, _ = self.get("/api/run/999")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
