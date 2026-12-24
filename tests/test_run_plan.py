"""Run plans, log access, the next-run hint and the schedule check. Standard library only."""
import copy
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_schedule import load_app  # noqa: E402


class RunPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.app = load_app(self.dir)
        self.project = self.dir / "project"
        self.project.mkdir()
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        self.tools = {}
        for tool in ("claude", "codex"):
            exe = bin_dir / tool
            exe.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
            self.tools[tool] = str(exe)
        self.app.PROMPTS_DIR.mkdir(parents=True)
        (self.app.PROMPTS_DIR / "quota_primer_claude.txt").write_text("claude prompt", encoding="utf-8")
        (self.app.PROMPTS_DIR / "quota_primer_codex.txt").write_text("codex prompt", encoding="utf-8")
        self.config = {
            "global": {"timezone": "Asia/Taipei", "timeout_seconds": 45},
            "projects": {"demo": {"path": str(self.project), "enabled": True, "tools": {
                tool: {"enabled": True, "command": self.tools[tool], "safe_mode": True} for tool in ("claude", "codex")}}},
            "strategies": {"quota_primer": {"prompt_file": "prompts/unused.txt"}},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, tool="claude", config=None, **kw):
        return self.app.build_run_plan(config or self.config, "demo", tool, "quota_primer", **kw)

    def test_claude_runs_in_the_project_with_print_mode(self):
        p = self.plan("claude")
        self.assertEqual(p.command_args, [self.tools["claude"], "-p", "claude prompt"])
        self.assertEqual(p.cwd, self.project)
        self.assertEqual(p.timeout_seconds, 45)
        self.assertIn("claude prompt", p.command_display)

    def test_codex_runs_read_only_with_the_project_as_cd(self):
        p = self.plan("codex")
        self.assertEqual(p.command_args[:3], [self.tools["codex"], "exec", "--cd"])
        self.assertEqual(p.command_args[3], str(self.project))
        self.assertEqual(p.command_args[4:6], ["--sandbox", "read-only"])
        self.assertEqual(p.command_args[-1], "codex prompt")
        self.assertEqual(p.cwd, self.app.BASE_DIR)

    def test_refusals(self):
        def refuse(expected, mutate=None, tool="claude", project="demo", strategy="quota_primer", **kw):
            config = copy.deepcopy(self.config)
            if mutate:
                mutate(config)
            with self.assertRaises(self.app.TokenGoblinError) as ctx:
                self.app.build_run_plan(config, project, tool, strategy, **kw)
            self.assertIn(expected, str(ctx.exception))

        refuse("Unknown project", project="nope")
        refuse("Tool must be claude or codex", tool="gpt")
        refuse("Unknown strategy", strategy="nope")
        refuse("Project is disabled", lambda c: c["projects"]["demo"].update(enabled=False))
        refuse("claude is disabled", lambda c: c["projects"]["demo"]["tools"]["claude"].update(enabled=False))
        refuse("safe_mode must stay true", lambda c: c["projects"]["demo"]["tools"]["claude"].update(safe_mode=False))
        refuse("shell control characters", lambda c: c["projects"]["demo"]["tools"]["claude"].update(command="claude; rm"))
        refuse("command was not found", lambda c: c["projects"]["demo"]["tools"]["claude"].update(command="/no/such/claude"))
        refuse("Project path does not exist", lambda c: c["projects"]["demo"].update(path=str(self.dir / "gone")))
        (self.app.PROMPTS_DIR / "quota_primer_claude.txt").unlink()
        refuse("Prompt file is missing")

    def test_dry_runs_may_skip_the_executable_and_project_checks(self):
        config = copy.deepcopy(self.config)
        config["projects"]["demo"]["path"] = str(self.dir / "gone")
        config["projects"]["demo"]["tools"]["claude"]["command"] = "/no/such/claude"
        p = self.app.build_run_plan(config, "demo", "claude", "quota_primer",
                                    allow_missing_project=True, allow_missing_executable=True)
        self.assertEqual(p.command_args[0], "/no/such/claude")

    def test_other_strategies_use_their_prompt_file(self):
        config = copy.deepcopy(self.config)
        config["strategies"]["review"] = {"prompt_file": str(self.dir / "review.txt")}
        (self.dir / "review.txt").write_text("review prompt", encoding="utf-8")
        p = self.app.build_run_plan(config, "demo", "claude", "review")
        self.assertEqual(p.command_args[-1], "review prompt")


class LogAndHintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.app = load_app(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_logs_are_read_only_inside_the_logs_folder(self):
        self.app.LOGS_DIR.mkdir(parents=True)
        inside = self.app.LOGS_DIR / "a.stdout.log"
        inside.write_text("x" * 30, encoding="utf-8")
        self.assertEqual(self.app.read_log_file(str(inside), limit=10), {"exists": True, "content": "x" * 10, "truncated": True})
        self.assertEqual(self.app.read_log_file(str(inside))["truncated"], False)
        outside = self.dir / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        self.assertEqual(self.app.read_log_file(str(outside))["error"], "path is outside logs")
        sneaky = str(self.app.LOGS_DIR / ".." / "secret.txt")
        self.assertEqual(self.app.read_log_file(sneaky)["error"], "path is outside logs")
        self.assertFalse(self.app.read_log_file(str(self.app.LOGS_DIR / "missing.log"))["exists"])
        self.assertFalse(self.app.read_log_file(None)["exists"])

    def test_preview_text_marks_the_cut(self):
        self.assertEqual(self.app.preview_text("abc", 5), "abc")
        self.assertEqual(self.app.preview_text("abcdefg", 3), "abc\n... truncated 4 characters ...")

    def test_safe_filename_part(self):
        self.assertEqual(self.app.safe_filename_part("my project/夜"), "my_project")
        self.assertEqual(self.app.safe_filename_part("..."), "run")

    def test_next_run_hint(self):
        config = {"global": {"timezone": "Asia/Taipei"}}
        tz = self.app.local_timezone(config)
        now = datetime(2026, 12, 23, 10, 0, tzinfo=tz)  # a Wednesday
        hint = lambda s: self.app.next_approximate_run(config, s)
        base = {"enabled": True, "time": "09:00"}
        with mock.patch.object(self.app, "now_local", return_value=now):
            self.assertEqual(hint({**base, "days": ["wed"]}), "2026-12-30T09:00+08:00")   # today's has passed
            self.assertEqual(hint({**base, "time": "11:30", "days": ["wed"]}), "2026-12-23T11:30+08:00")
            self.assertEqual(hint({**base, "days": ["fri", "mon"]}), "2026-12-25T09:00+08:00")
            self.assertIsNone(hint({**base, "enabled": False, "days": ["wed"]}))
            self.assertIsNone(hint({**base, "time": "9am", "days": ["wed"]}))
            self.assertIsNone(hint({**base, "days": []}))


class ScheduleCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.app = load_app(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_runs_eligible_schedules_and_logs_skips_when_verbose(self):
        config = {"global": {"timezone": "Asia/Taipei"}, "projects": {}, "strategies": {}, "schedules": [
            {"name": "due", "project": "demo", "tool": "claude", "strategy": "quota_primer", "notes": "n"},
            {"name": "off", "project": "demo", "tool": "claude", "strategy": "quota_primer"},
        ]}
        self.app.CONFIG_PATH.write_text(json.dumps(config), encoding="utf-8")
        verdicts = {"due": {"eligible": True, "reason": "eligible"}, "off": {"eligible": False, "reason": "schedule disabled"}}
        calls = []

        def fake_run(project, tool, strategy, schedule_name=None, notes=None):
            calls.append((project, tool, strategy, schedule_name, notes))
            return {"status": "success"}

        with mock.patch.object(self.app, "evaluate_schedule", side_effect=lambda c, s, dt: verdicts[s["name"]]), \
             mock.patch.object(self.app, "run_strategy", side_effect=fake_run), \
             mock.patch("builtins.print"):
            quiet = self.app.run_schedule_check(verbose=False)
            self.assertEqual(calls, [("demo", "claude", "quota_primer", "due", "n")])
            self.assertEqual(quiet[1], {"schedule_name": "off", "status": "skipped", "skip_reason": "schedule disabled"})
            self.assertEqual(self.app.today_summary(config)["skipped"], 0)    # not logged unless verbose
            loud = self.app.run_schedule_check(verbose=True)
        self.assertIn("id", loud[1])
        self.assertEqual(self.app.today_summary(config)["skipped"], 1)
        self.assertEqual(self.app.get_schedule_state("off")["last_status"], "skipped")

    def test_missing_config_is_a_clear_error(self):
        with self.assertRaises(self.app.TokenGoblinError):
            self.app.run_schedule_check()


if __name__ == "__main__":
    unittest.main()
