"""Config validation, tool command checks and run queries. Standard library only."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_schedule import load_app  # noqa: E402


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = load_app(Path(self.tmp.name))
        self.good = self.app.default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def with_schedule(self, **changes):
        config = copy.deepcopy(self.good)
        schedule = {"name": "s", "enabled": True, "project": next(iter(config["projects"])), "tool": "claude",
                    "strategy": next(iter(config["strategies"])), "time": "09:00", "days": ["mon"],
                    "cooldown_minutes": 0, "max_runs_per_day": 1}
        schedule.update(changes)
        config["schedules"] = [schedule]
        return config

    def doctor_timezone(self, name):
        config = copy.deepcopy(self.good)
        config["global"]["timezone"] = name
        self.app.ensure_dirs()
        self.app.CONFIG_PATH.write_text(self.app.pretty_json(config), encoding="utf-8")
        return next(c for c in self.app.doctor_checks()["checks"] if c["name"] == "timezone")

    def test_doctor_reports_the_configured_timezone(self):
        check = self.doctor_timezone("Asia/Taipei")
        self.assertTrue(check["ok"])
        self.assertEqual(check["timezone"], "Asia/Taipei")

    def test_doctor_warns_when_the_timezone_cannot_be_used(self):
        check = self.doctor_timezone("Asia/Taipe")
        self.assertFalse(check["ok"])
        self.assertIn("tzdata", check["message"])
        self.assertIn("Asia/Taipe", check["message"])

    def test_default_config_is_valid(self):
        self.assertEqual(self.app.validate_config(self.good), [])
        self.assertEqual(self.app.validate_config(self.with_schedule()), [])

    def test_wrong_types_are_reported_not_raised(self):
        cases = {
            "project": (["demo"], "project does not exist"),
            "tool": ({"name": "claude"}, "tool must be claude or codex"),
            "strategy": (["quota_primer"], "strategy does not exist"),
            "days": ([["mon"]], "days must use"),
            "cooldown_minutes": (True, "cooldown_minutes must be an integer"),
            "max_runs_per_day": (1.5, "max_runs_per_day must be an integer"),
        }
        for key, (value, expected) in cases.items():
            with self.subTest(key=key):
                errors = self.app.validate_config(self.with_schedule(**{key: value}))
                self.assertTrue(any(expected in e for e in errors), errors)

    def test_other_problems(self):
        errors = self.app.validate_config(self.with_schedule(time="9:00", days=[], max_runs_per_day=-1))
        self.assertTrue(any("time must be HH:MM" in e for e in errors), errors)
        self.assertTrue(any("days must be a non-empty array" in e for e in errors), errors)
        self.assertTrue(any("cannot be negative" in e for e in errors), errors)
        two = self.with_schedule()
        two["schedules"].append(dict(two["schedules"][0]))
        self.assertTrue(any("is duplicated" in e for e in self.app.validate_config(two)))
        self.assertEqual(self.app.validate_config([]), ["config must be a JSON object"])
        unsafe = copy.deepcopy(self.good)
        project = next(iter(unsafe["projects"].values()))
        project["tools"]["codex"]["safe_mode"] = False
        self.assertTrue(any("safe_mode must stay true" in e for e in self.app.validate_config(unsafe)))
        edits = copy.deepcopy(self.good)
        next(iter(edits["strategies"].values()))["allow_file_edits"] = True
        self.assertTrue(any("allow_file_edits must be false" in e for e in self.app.validate_config(edits)))

    def test_global_settings(self):
        def errors_with(**values):
            config = copy.deepcopy(self.good)
            config["global"].update(values)
            return self.app.validate_config(config)

        self.assertEqual(errors_with(timeout_seconds=30, max_total_runs_per_day=0), [])
        self.assertEqual(errors_with(timeout_seconds="120"), [])   # the run converts it the same way
        for key, value in [("timeout_seconds", 0), ("timeout_seconds", "abc"), ("timeout_seconds", 1.5), ("timeout_seconds", None),
                           ("max_total_runs_per_day", -1), ("max_total_runs_per_day", True)]:
            with self.subTest(key=key, value=value):
                self.assertTrue(any(f"global {key} must be an integer" in e for e in errors_with(**{key: value})))
        broken = copy.deepcopy(self.good)
        broken["global"] = []
        self.assertIn("global must be an object", self.app.validate_config(broken))

    def test_save_config_refuses_an_invalid_config(self):
        with self.assertRaises(self.app.TokenGoblinError):
            self.app.save_config(self.with_schedule(tool=["claude"]))
        self.assertFalse(self.app.CONFIG_PATH.exists())

    def test_tool_commands(self):
        ok = self.app.safe_tool_command
        self.assertEqual(ok("claude", "claude"), (True, ""))
        self.assertTrue(ok("codex", '"C:/Users/me/AppData/Roaming/npm/codex.cmd"')[0])
        self.assertFalse(ok("claude", "")[0])
        self.assertFalse(ok("claude", "claude & del *")[0])
        self.assertFalse(ok("claude", "claude\nrm -rf /")[0])
        self.assertFalse(ok("codex", "/usr/bin/python")[0])


class QueryRunsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = load_app(Path(self.tmp.name))
        self.app.init_db()
        self.config = {"global": {"timezone": "Asia/Taipei"}}

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, date_key, status, project="demo", tool="claude"):
        with self.app.connect_db() as conn:
            conn.execute(
                "INSERT INTO runs (timestamp, date_key, project, tool, strategy, command, status)"
                " VALUES (?, ?, ?, ?, 'quota_primer', 'claude', ?)",
                (f"{date_key}T09:00:00+08:00", date_key, project, tool, status),
            )

    def test_ranges_filters_and_summary(self):
        today = self.app.date_key_for(self.app.now_local(self.config))
        from datetime import date, timedelta
        d = date.fromisoformat(today)
        six_ago, seven_ago = str(d - timedelta(days=6)), str(d - timedelta(days=7))
        self.add(today, "success")
        self.add(today, "failed", tool="codex")
        self.add(today, "skipped")
        self.add(six_ago, "success", project="other")
        self.add(seven_ago, "success")
        q = self.app.query_runs
        self.assertEqual(len(q(config=self.config)), 3)
        self.assertEqual(len(q(config=self.config, range_name="7d")), 4)
        self.assertEqual(len(q(config=self.config, range_name="all")), 5)
        self.assertEqual(len(q(config=self.config, last_days=1)), 3)
        self.assertEqual(len(q(config=self.config, last_days=8)), 5)
        self.assertEqual(len(q(config=self.config, range_name="all", project="other")), 1)
        self.assertEqual([r["tool"] for r in q(config=self.config, tool="codex")], ["codex"])
        self.assertEqual(len(q(config=self.config, range_name="all", limit=2)), 2)
        newest_first = q(config=self.config, range_name="all")
        self.assertEqual(newest_first[0]["id"], max(r["id"] for r in newest_first))
        summary = self.app.today_summary(self.config)
        self.assertEqual((summary["total"], summary["success"], summary["failed"], summary["skipped"]), (3, 1, 1, 1))
        # skipped runs do not count toward the daily total
        self.assertEqual(self.app.get_total_runs_today(self.config), 2)


if __name__ == "__main__":
    unittest.main()
