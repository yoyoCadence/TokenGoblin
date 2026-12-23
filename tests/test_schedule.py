"""Schedule evaluation tests. Standard library only: python -m unittest discover -s tests"""
import importlib.util
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "tokengoblin" / "tokengoblin.py"


def load_app(tmp: Path):
    spec = importlib.util.spec_from_file_location("tokengoblin_app", APP)
    app = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = app  # dataclasses look their module up while the class is built
    spec.loader.exec_module(app)
    # keep every file the app writes inside the temporary folder
    app.DATA_DIR = tmp / "data"
    app.DB_PATH = app.DATA_DIR / "tokengoblin.sqlite"
    app.LOGS_DIR = tmp / "logs"
    app.PROMPTS_DIR = tmp / "prompts"
    app.CONFIG_PATH = tmp / "config.json"
    return app


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.app = load_app(self.dir)
        self.app.init_db()
        project = self.dir / "project"
        project.mkdir()
        self.app.PROMPTS_DIR.mkdir()
        self.prompt = self.app.PROMPTS_DIR / "p.txt"
        self.prompt.write_text("hi", encoding="utf-8")
        self.config = {
            "global": {"timezone": "Asia/Taipei", "max_total_runs_per_day": 0},
            "projects": {"demo": {"path": str(project), "enabled": True,
                                  "tools": {"claude": {"enabled": True, "command": "claude"}}}},
            "strategies": {"quota_primer": {"cooldown_minutes": 0, "max_runs_per_day": 3}},
        }
        self.app.prompt_file_for = lambda config, tool, strategy: self.prompt
        self.tz = self.app.local_timezone(self.config)

    def tearDown(self):
        self.tmp.cleanup()

    def schedule(self, time, days):
        return {"name": "s", "enabled": True, "project": "demo", "tool": "claude", "strategy": "quota_primer",
                "time": time, "days": days}

    def at(self, y, mo, d, h, mi):
        return datetime(y, mo, d, h, mi, tzinfo=self.tz)

    def test_inside_and_outside_the_window(self):
        s = self.schedule("09:00", ["wed"])  # 2026-12-23 is a Wednesday
        self.assertTrue(self.app.evaluate_schedule(self.config, s, self.at(2026, 12, 23, 9, 5))["eligible"])
        self.assertEqual(self.app.evaluate_schedule(self.config, s, self.at(2026, 12, 23, 9, 10))["reason"], "outside execution window")
        self.assertEqual(self.app.evaluate_schedule(self.config, s, self.at(2026, 12, 23, 8, 59))["reason"], "outside execution window")

    def test_window_that_runs_past_midnight(self):
        s = self.schedule("23:55", ["wed"])
        # 00:02 Thursday is still inside Wednesday's 23:55–00:05 window
        result = self.app.evaluate_schedule(self.config, s, self.at(2026, 12, 24, 0, 2))
        self.assertTrue(result["eligible"], result)
        self.assertEqual(self.app.schedule_window(self.config, s, self.at(2026, 12, 24, 0, 2))[0], self.at(2026, 12, 23, 23, 55))
        # and a Thursday-only schedule does not fire from Wednesday's late window
        thu = self.schedule("23:55", ["thu"])
        self.assertEqual(self.app.evaluate_schedule(self.config, thu, self.at(2026, 12, 24, 0, 2))["reason"], "not scheduled for wed")
        self.assertEqual(self.app.evaluate_schedule(self.config, s, self.at(2026, 12, 24, 0, 5))["reason"], "not scheduled for thu")

    def test_day_filter_and_invalid_time(self):
        self.assertEqual(self.app.evaluate_schedule(self.config, self.schedule("09:00", ["mon"]), self.at(2026, 12, 23, 9, 1))["reason"],
                         "not scheduled for wed")
        self.assertEqual(self.app.evaluate_schedule(self.config, self.schedule("9am", ["wed"]), self.at(2026, 12, 23, 9, 1))["reason"],
                         "invalid schedule time")

    def test_a_run_in_the_window_blocks_a_second_one(self):
        s = self.schedule("09:00", ["wed"])
        now = self.at(2026, 12, 23, 9, 3)
        real_now = self.app.now_local
        self.app.now_local = lambda config=None: now - timedelta(minutes=1)
        try:
            self.app.insert_run(config=self.config, schedule_name="s", project="demo", tool="claude", strategy="quota_primer",
                                command="claude", prompt_file=str(self.prompt), status="success")
        finally:
            self.app.now_local = real_now
        self.assertEqual(self.app.evaluate_schedule(self.config, s, now)["reason"], "already ran in this execution window")


if __name__ == "__main__":
    unittest.main()
