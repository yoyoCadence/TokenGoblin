"""A run that times out is recorded as a timeout. Standard library only."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "tokengoblin" / "tokengoblin.py"


class RunTimeoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        spec = importlib.util.spec_from_file_location("tokengoblin_timeout_app", APP)
        app = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = app
        spec.loader.exec_module(app)
        app.DATA_DIR = tmp / "data"
        app.DB_PATH = app.DATA_DIR / "tokengoblin.sqlite"
        app.LOGS_DIR = tmp / "logs"
        app.load_config = lambda required=True: {"global": {"timezone": "Asia/Taipei"}}
        app.build_run_plan = lambda config, project, tool, strategy, **kw: app.RunPlan(
            project=project, tool=tool, strategy=strategy, project_path=tmp, prompt_path=tmp / "p.txt",
            prompt_text="hi", command_args=["claude", "-p", "hi"], command_display="claude -p hi", cwd=tmp, timeout_seconds=5)
        self.app = app

    def tearDown(self):
        self.tmp.cleanup()

    def test_timeout_with_partial_bytes_output(self):
        def timed_out(*args, **kwargs):
            # what subprocess.run raises: captured output is bytes even with text=True
            raise subprocess.TimeoutExpired(args[0], 5, output=b"partial \xe2\x9c\x93", stderr=b"warn")
        self.app.subprocess.run = timed_out
        try:
            result = self.app.run_strategy("demo", "claude", "quota_primer")
        finally:
            self.app.subprocess.run = subprocess.run
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["stdout_preview"], "partial ✓")
        self.assertIn("warn", result["stderr_preview"])
        self.assertIn("timed out after 5 seconds", result["stderr_preview"])
        row = self.app.get_run_detail(result["id"])
        self.assertEqual(row["status"], "timeout")  # not left as "running"


class RunOutputTest(RunTimeoutTest):
    def test_output_is_read_as_utf8_and_stdin_is_closed(self):
        seen = {}

        def fake_run(args, **kwargs):
            seen.update(kwargs)
            # what a UTF-8 CLI prints, decoded the way the call asks for
            raw = "完成 ✓".encode("utf-8")
            return subprocess.CompletedProcess(args, 0, stdout=raw.decode(kwargs.get("encoding") or "cp950", kwargs.get("errors", "strict")), stderr="")

        self.app.subprocess.run = fake_run
        try:
            result = self.app.run_strategy("demo", "claude", "quota_primer")
        finally:
            self.app.subprocess.run = subprocess.run
        self.assertEqual(seen.get("encoding"), "utf-8")
        self.assertIs(seen.get("stdin"), subprocess.DEVNULL)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["stdout_preview"], "完成 ✓")


if __name__ == "__main__":
    unittest.main()
