"""TokenGoblin local CLI and browser UI.

TokenGoblin is a conservative local control panel for scheduled AI CLI
quota priming, lightweight warm-up prompts, context hygiene checks, and run
history. The MVP intentionally uses only Python's standard library.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass
from datetime import datetime, time as datetime_time, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover - Python 3.11 includes zoneinfo.
    ZoneInfo = None  # type: ignore[assignment]


APP_NAME = "TokenGoblin"
APP_VERSION = "0.1.0"
DEFAULT_PORT = 8765
DEFAULT_TIMEOUT_SECONDS = 120
VALID_TOOLS = {"claude", "codex"}
VALID_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WINDOW_MINUTES = 10

BASE_DIR = Path(__file__).resolve().parent
ROOT_LAUNCHER = BASE_DIR.parent / "tokengoblin.py"
CONFIG_PATH = BASE_DIR / "config.json"
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "tokengoblin.sqlite"
LOGS_DIR = BASE_DIR / "logs"
PROMPTS_DIR = BASE_DIR / "prompts"
WEB_DIR = BASE_DIR / "web"


class TokenGoblinError(Exception):
    """A user-facing error that should be printed without a traceback."""


@dataclass
class RunPlan:
    project: str
    tool: str
    strategy: str
    project_path: Path
    prompt_path: Path
    prompt_text: str
    command_args: list[str]
    command_display: str
    cwd: Path
    timeout_seconds: int


def default_config() -> dict[str, Any]:
    return {
        "global": {
            "timezone": "Asia/Taipei",
            "default_cooldown_minutes": 120,
            "max_total_runs_per_day": 6,
            "timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
            "log_stdout": True,
            "log_stderr": True,
            "dry_run_by_default": False,
        },
        "projects": {
            "orbit": {
                "path": "C:/Users/YOUR_NAME/dev/Orbit",
                "enabled": True,
                "tools": {
                    "claude": {
                        "enabled": True,
                        "command": "claude",
                        "default_model": "",
                        "safe_mode": True,
                    },
                    "codex": {
                        "enabled": True,
                        "command": "codex",
                        "default_model": "",
                        "safe_mode": True,
                    },
                },
            }
        },
        "strategies": {
            "quota_primer": {
                "description": "Make a tiny safe AI call to start or refresh the user's observed quota window.",
                "prompt_file": "prompts/quota_primer_codex.txt",
                "cooldown_minutes": 240,
                "max_runs_per_day": 2,
                "allow_file_edits": False,
                "allow_network": False,
                "allow_package_install": False,
            },
            "warmup_light": {
                "description": "Read minimal project context and return READY summary.",
                "prompt_file": "prompts/warmup_light.txt",
                "cooldown_minutes": 120,
                "max_runs_per_day": 3,
                "allow_file_edits": False,
                "allow_network": False,
                "allow_package_install": False,
            },
            "context_hygiene": {
                "description": "Ask whether the current AI session should be resumed, compacted, cleared, or restarted.",
                "prompt_file": "prompts/context_hygiene.txt",
                "cooldown_minutes": 240,
                "max_runs_per_day": 2,
                "allow_file_edits": False,
                "allow_network": False,
                "allow_package_install": False,
            },
        },
        "schedules": [
            {
                "name": "morning_quota_primer",
                "enabled": True,
                "project": "orbit",
                "tool": "claude",
                "strategy": "quota_primer",
                "time": "07:30",
                "days": ["mon", "tue", "wed", "thu", "fri"],
                "cooldown_minutes": 240,
                "max_runs_per_day": 1,
                "notes": "Try to start observed quota window before morning work.",
            },
            {
                "name": "evening_warmup",
                "enabled": True,
                "project": "orbit",
                "tool": "codex",
                "strategy": "warmup_light",
                "time": "20:30",
                "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                "cooldown_minutes": 120,
                "max_runs_per_day": 1,
                "notes": "Prepare coding context before evening development.",
            },
        ],
    }


def prompt_templates() -> dict[str, str]:
    return {
        "quota_primer_claude.txt": """You are running in QUOTA_PRIMER mode.

Rules:
1. Do not modify files.
2. Do not run shell commands.
3. Do not inspect the repository broadly.
4. Do not install packages.
5. Do not access external services unless the CLI itself requires authentication.
6. Keep the response extremely short.

Purpose:
This is a lightweight scheduled call used to start or refresh the user's observed AI usage window before real work begins.

Reply exactly:

TOKEN_GOBLIN_PRIMER_READY
Tool: Claude Code
Mode: quota_primer
Next action: Start real work later with a specific task prompt.
""",
        "quota_primer_codex.txt": """You are running in QUOTA_PRIMER mode.

Rules:
1. Do not modify files.
2. Do not run shell commands.
3. Do not inspect the repository broadly.
4. Do not install packages.
5. Do not access external services unless the CLI itself requires authentication.
6. Keep the response extremely short.

Purpose:
This is a lightweight scheduled call used to start or refresh the user's observed AI usage window before real work begins.

Reply exactly:

TOKEN_GOBLIN_PRIMER_READY
Tool: Codex CLI
Mode: quota_primer
Next action: Start real work later with a specific task prompt.
""",
        "warmup_light.txt": """You are running in TOKEN_GOBLIN_WARMUP_LIGHT mode.

Rules:
1. Do not modify files.
2. Do not install packages.
3. Do not run destructive commands.
4. Do not scan the whole repository.
5. Read only the minimum files needed to understand the project:
   - AGENTS.md if present
   - CLAUDE.md if present
   - README if present
   - package.json / pyproject.toml only if needed
   - top-level folder structure only if needed
6. Keep output concise.

Return this format:

TOKEN_GOBLIN_WARMUP_READY
Project:
Likely current context:
Important files:
Risks:
Best next prompt:
""",
        "context_hygiene.txt": """You are running in TOKEN_GOBLIN_CONTEXT_HYGIENE mode.

Rules:
1. Do not modify files.
2. Do not install packages.
3. Do not run destructive commands.
4. Do not perform broad repository search.
5. Evaluate only whether the next coding session should continue, resume, compact, clear, or restart.

Return this format:

TOKEN_GOBLIN_CONTEXT_HYGIENE_REPORT
Recommended session action: continue / resume / compact / clear / restart / unknown
Reason:
Risk of stale context:
Risk of excessive token usage:
Recommended next prompt:
""",
    }


def pretty_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def local_timezone(config: dict[str, Any] | None = None) -> Any:
    timezone_name = (config or {}).get("global", {}).get("timezone", "Asia/Taipei")
    if ZoneInfo is not None:
        try:
            return ZoneInfo(timezone_name)
        except Exception:
            pass
    return None


def now_local(config: dict[str, Any] | None = None) -> datetime:
    tz = local_timezone(config)
    return datetime.now(tz) if tz is not None else datetime.now()


def date_key_for(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def timestamp_for(dt: datetime | None = None) -> str:
    return (dt or now_local()).isoformat(timespec="seconds")


def ensure_dirs() -> None:
    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    WEB_DIR.mkdir(parents=True, exist_ok=True)


def write_text_if_needed(path: Path, text: str, force: bool) -> bool:
    if path.exists() and not force:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              timestamp TEXT NOT NULL,
              date_key TEXT NOT NULL,
              schedule_name TEXT,
              project TEXT NOT NULL,
              tool TEXT NOT NULL,
              strategy TEXT NOT NULL,
              command TEXT NOT NULL,
              prompt_file TEXT,
              duration_seconds REAL,
              exit_code INTEGER,
              stdout_path TEXT,
              stderr_path TEXT,
              status TEXT NOT NULL,
              skip_reason TEXT,
              notes TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schedule_state (
              schedule_name TEXT PRIMARY KEY,
              last_run_timestamp TEXT,
              last_status TEXT,
              last_skip_reason TEXT
            )
            """
        )
        conn.commit()


def connect_db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        init_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def init_project(force: bool = False) -> dict[str, Any]:
    ensure_dirs()
    created: list[str] = []
    skipped: list[str] = []

    config_created = write_text_if_needed(CONFIG_PATH, pretty_json(default_config()), force)
    (created if config_created else skipped).append(str(CONFIG_PATH))

    for filename, text in prompt_templates().items():
        path = PROMPTS_DIR / filename
        was_created = write_text_if_needed(path, text, force)
        (created if was_created else skipped).append(str(path))

    init_db()
    created.append(str(DB_PATH))
    return {"created": created, "skipped": skipped}


def load_config(required: bool = True) -> dict[str, Any] | None:
    if not CONFIG_PATH.exists():
        if required:
            raise TokenGoblinError("config.json is missing. Run: python tokengoblin.py init")
        return None
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise TokenGoblinError(f"config.json is invalid JSON: {exc}") from exc


def parse_hhmm(value: str) -> datetime_time | None:
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(value or ""))
    if not match:
        return None
    return datetime_time(hour=int(match.group(1)), minute=int(match.group(2)))


def safe_tool_command(tool: str, command: str) -> tuple[bool, str]:
    cleaned = str(command or "").strip().strip('"')
    if not cleaned:
        return False, f"{tool} command is empty"
    if any(char in cleaned for char in ["\n", "\r", "&", "|", ";", "<", ">"]):
        return False, f"{tool} command contains shell control characters"
    command_name = Path(cleaned).name.lower()
    if tool not in command_name:
        return False, f"{tool} command should point to a {tool} executable or command alias"
    return True, ""


def validate_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(config, dict):
        return ["config must be a JSON object"]

    projects = config.get("projects")
    strategies = config.get("strategies")
    schedules = config.get("schedules", [])
    if not isinstance(projects, dict) or not projects:
        errors.append("projects must be a non-empty object")
        projects = {}
    if not isinstance(strategies, dict) or not strategies:
        errors.append("strategies must be a non-empty object")
        strategies = {}
    if not isinstance(schedules, list):
        errors.append("schedules must be an array")
        schedules = []

    global_config = config.get("global", {})
    if not isinstance(global_config, dict):
        errors.append("global must be an object")
        global_config = {}
    # build_run_plan and the schedule check read these as integers; a bad value would stop them with a traceback
    for key, minimum in [("timeout_seconds", 1), ("max_total_runs_per_day", 0)]:
        if key not in global_config:
            continue
        raw = global_config[key]
        try:
            if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
                raise ValueError
            value = int(raw)  # the same conversion the run uses, so "120" stays fine
        except (TypeError, ValueError, OverflowError):
            value = None
        if value is None or value < minimum:
            errors.append(f"global {key} must be an integer of at least {minimum}")

    for project_name, project in projects.items():
        if not isinstance(project, dict):
            errors.append(f"project {project_name} must be an object")
            continue
        if not project.get("path"):
            errors.append(f"project {project_name} is missing path")
        tools = project.get("tools", {})
        if not isinstance(tools, dict):
            errors.append(f"project {project_name} tools must be an object")
            continue
        for tool in VALID_TOOLS:
            tool_config = tools.get(tool)
            if not isinstance(tool_config, dict):
                errors.append(f"project {project_name} is missing {tool} tool config")
                continue
            ok, message = safe_tool_command(tool, str(tool_config.get("command", "")))
            if not ok:
                errors.append(f"project {project_name}: {message}")
            if tool_config.get("safe_mode") is False:
                errors.append(f"project {project_name}: {tool} safe_mode must stay true in MVP")

    for strategy_name, strategy in strategies.items():
        if not isinstance(strategy, dict):
            errors.append(f"strategy {strategy_name} must be an object")
            continue
        if not strategy.get("prompt_file"):
            errors.append(f"strategy {strategy_name} is missing prompt_file")
        for key in ["allow_file_edits", "allow_package_install"]:
            if strategy.get(key) is not False:
                errors.append(f"strategy {strategy_name}: {key} must be false in MVP")

    seen_schedule_names: set[str] = set()
    for index, schedule in enumerate(schedules):
        if not isinstance(schedule, dict):
            errors.append(f"schedule at index {index} must be an object")
            continue
        name = str(schedule.get("name", "")).strip()
        if not name:
            errors.append(f"schedule at index {index} is missing name")
        elif name in seen_schedule_names:
            errors.append(f"schedule {name} is duplicated")
        seen_schedule_names.add(name)

        # a list or object here would make the membership tests below raise instead of report
        project = schedule.get("project")
        tool = schedule.get("tool")
        strategy = schedule.get("strategy")
        if not isinstance(project, str) or project not in projects:
            errors.append(f"schedule {name or index}: project does not exist")
        if not isinstance(tool, str) or tool not in VALID_TOOLS:
            errors.append(f"schedule {name or index}: tool must be claude or codex")
        if not isinstance(strategy, str) or strategy not in strategies:
            errors.append(f"schedule {name or index}: strategy does not exist")
        if parse_hhmm(str(schedule.get("time", ""))) is None:
            errors.append(f"schedule {name or index}: time must be HH:MM")
        days = schedule.get("days", [])
        if not isinstance(days, list) or not days:
            errors.append(f"schedule {name or index}: days must be a non-empty array")
        elif any(not isinstance(day, str) or day not in VALID_DAYS for day in days):
            errors.append(f"schedule {name or index}: days must use mon/tue/wed/thu/fri/sat/sun")
        for numeric_key in ["cooldown_minutes", "max_runs_per_day"]:
            raw = schedule.get(numeric_key, 0)
            try:
                if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
                    raise ValueError
                value = int(raw)
            except (TypeError, ValueError, OverflowError):
                errors.append(f"schedule {name or index}: {numeric_key} must be an integer")
                continue
            if value < 0:
                errors.append(f"schedule {name or index}: {numeric_key} cannot be negative")

    return errors


def save_config(config: dict[str, Any]) -> Path | None:
    errors = validate_config(config)
    if errors:
        raise TokenGoblinError("; ".join(errors))
    backup_path: Path | None = None
    if CONFIG_PATH.exists():
        backup_name = f"config.backup.{now_local().strftime('%Y%m%d_%H%M%S')}.json"
        backup_path = BASE_DIR / backup_name
        shutil.copy2(CONFIG_PATH, backup_path)
    CONFIG_PATH.write_text(pretty_json(config), encoding="utf-8", newline="\n")
    return backup_path


def resolve_project_path(project_path: str) -> Path:
    path = Path(project_path).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def prompt_file_for(config: dict[str, Any], tool: str, strategy: str) -> Path:
    if strategy == "quota_primer":
        candidate = PROMPTS_DIR / f"quota_primer_{tool}.txt"
        if candidate.exists():
            return candidate
    strategy_config = config["strategies"][strategy]
    prompt_file = Path(str(strategy_config.get("prompt_file", "")))
    if not prompt_file.is_absolute():
        prompt_file = BASE_DIR / prompt_file
    return prompt_file


def normalize_command(command: str) -> str:
    return str(command or "").strip().strip('"')


def command_exists(command: str) -> tuple[bool, str | None]:
    cleaned = normalize_command(command)
    if not cleaned:
        return False, None
    command_path = Path(cleaned)
    if command_path.exists():
        return True, str(command_path)
    found = shutil.which(cleaned)
    return found is not None, found


def build_run_plan(
    config: dict[str, Any],
    project: str,
    tool: str,
    strategy: str,
    *,
    allow_missing_project: bool = False,
    allow_missing_executable: bool = False,
) -> RunPlan:
    if project not in config.get("projects", {}):
        raise TokenGoblinError(f"Unknown project: {project}")
    if tool not in VALID_TOOLS:
        raise TokenGoblinError("Tool must be claude or codex")
    if strategy not in config.get("strategies", {}):
        raise TokenGoblinError(f"Unknown strategy: {strategy}")

    project_config = config["projects"][project]
    if not project_config.get("enabled", False):
        raise TokenGoblinError(f"Project is disabled: {project}")
    tool_config = project_config.get("tools", {}).get(tool)
    if not tool_config or not tool_config.get("enabled", False):
        raise TokenGoblinError(f"{tool} is disabled for project {project}")
    if tool_config.get("safe_mode") is False:
        raise TokenGoblinError(f"{tool} safe_mode must stay true in MVP")

    command_name = normalize_command(str(tool_config.get("command", tool)))
    ok, message = safe_tool_command(tool, command_name)
    if not ok:
        raise TokenGoblinError(message)
    executable_found, resolved_executable = command_exists(command_name)
    if not executable_found and not allow_missing_executable:
        raise TokenGoblinError(f"{tool} command was not found: {command_name}")
    executable = resolved_executable or command_name

    project_path = resolve_project_path(str(project_config.get("path", "")))
    if not project_path.exists() and not allow_missing_project:
        raise TokenGoblinError(f"Project path does not exist: {project_path}")

    prompt_path = prompt_file_for(config, tool, strategy)
    if not prompt_path.exists():
        raise TokenGoblinError(f"Prompt file is missing: {prompt_path}")
    prompt_text = prompt_path.read_text(encoding="utf-8")
    timeout_seconds = int(config.get("global", {}).get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))

    if tool == "claude":
        command_args = [executable, "-p", prompt_text]
        cwd = project_path
    else:
        command_args = [
            executable,
            "exec",
            "--cd",
            str(project_path),
            "--sandbox",
            "read-only",
            "--ask-for-approval",
            "on-request",
            prompt_text,
        ]
        cwd = BASE_DIR

    return RunPlan(
        project=project,
        tool=tool,
        strategy=strategy,
        project_path=project_path,
        prompt_path=prompt_path,
        prompt_text=prompt_text,
        command_args=command_args,
        command_display=subprocess.list2cmdline(command_args),
        cwd=cwd,
        timeout_seconds=timeout_seconds,
    )


def safe_filename_part(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return cleaned.strip("._") or "run"


def make_log_paths(project: str, tool: str, strategy: str, schedule_name: str | None = None) -> tuple[Path, Path]:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = now_local().strftime("%Y%m%d_%H%M%S")
    parts = [stamp, project, tool, strategy]
    if schedule_name:
        parts.append(schedule_name)
    base = "_".join(safe_filename_part(part) for part in parts)
    return LOGS_DIR / f"{base}.stdout.log", LOGS_DIR / f"{base}.stderr.log"


def insert_run(
    *,
    config: dict[str, Any] | None,
    schedule_name: str | None,
    project: str,
    tool: str,
    strategy: str,
    command: str,
    prompt_file: str | None,
    status: str,
    stdout_path: str | None = None,
    stderr_path: str | None = None,
    notes: str | None = None,
    skip_reason: str | None = None,
    duration_seconds: float | None = None,
    exit_code: int | None = None,
) -> int:
    dt = now_local(config)
    with connect_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO runs (
              timestamp, date_key, schedule_name, project, tool, strategy, command,
              prompt_file, duration_seconds, exit_code, stdout_path, stderr_path,
              status, skip_reason, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                timestamp_for(dt),
                date_key_for(dt),
                schedule_name,
                project,
                tool,
                strategy,
                command,
                prompt_file,
                duration_seconds,
                exit_code,
                stdout_path,
                stderr_path,
                status,
                skip_reason,
                notes,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def update_run(
    run_id: int,
    *,
    duration_seconds: float | None,
    exit_code: int | None,
    status: str,
    skip_reason: str | None = None,
) -> None:
    with connect_db() as conn:
        conn.execute(
            """
            UPDATE runs
            SET duration_seconds = ?, exit_code = ?, status = ?, skip_reason = ?
            WHERE id = ?
            """,
            (duration_seconds, exit_code, status, skip_reason, run_id),
        )
        conn.commit()


def update_schedule_state(schedule_name: str, status: str, skip_reason: str | None = None) -> None:
    with connect_db() as conn:
        conn.execute(
            """
            INSERT INTO schedule_state (schedule_name, last_run_timestamp, last_status, last_skip_reason)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(schedule_name) DO UPDATE SET
              last_run_timestamp = excluded.last_run_timestamp,
              last_status = excluded.last_status,
              last_skip_reason = excluded.last_skip_reason
            """,
            (schedule_name, timestamp_for(), status, skip_reason),
        )
        conn.commit()


def preview_text(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... truncated {len(text) - limit} characters ..."


def read_log_file(path_value: str | None, limit: int = 200_000) -> dict[str, Any]:
    if not path_value:
        return {"exists": False, "content": "", "truncated": False}
    path = Path(path_value)
    try:
        resolved = path.resolve()
        logs_root = LOGS_DIR.resolve()
        if not resolved.is_relative_to(logs_root):
            return {"exists": False, "content": "", "truncated": False, "error": "path is outside logs"}
    except Exception:
        return {"exists": False, "content": "", "truncated": False, "error": "invalid path"}
    if not path.exists():
        return {"exists": False, "content": "", "truncated": False}
    content = path.read_text(encoding="utf-8", errors="replace")
    truncated = len(content) > limit
    return {"exists": True, "content": content[:limit], "truncated": truncated}


def failure_result(
    *,
    config: dict[str, Any] | None,
    schedule_name: str | None,
    project: str,
    tool: str,
    strategy: str,
    command: str,
    prompt_file: str | None,
    message: str,
    notes: str | None,
) -> dict[str, Any]:
    stdout_path, stderr_path = make_log_paths(project, tool, strategy, schedule_name)
    stdout_path.write_text("", encoding="utf-8")
    stderr_path.write_text(message + "\n", encoding="utf-8")
    run_id = insert_run(
        config=config,
        schedule_name=schedule_name,
        project=project,
        tool=tool,
        strategy=strategy,
        command=command,
        prompt_file=prompt_file,
        status="failed",
        stdout_path=str(stdout_path),
        stderr_path=str(stderr_path),
        notes=notes,
        skip_reason=message,
        duration_seconds=0,
        exit_code=None,
    )
    if schedule_name:
        update_schedule_state(schedule_name, "failed", message)
    return {
        "id": run_id,
        "status": "failed",
        "exit_code": None,
        "duration_seconds": 0,
        "command": command,
        "prompt_file": prompt_file,
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
        "stdout_preview": "",
        "stderr_preview": message,
        "skip_reason": message,
    }


def as_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value


def run_strategy(
    project: str,
    tool: str,
    strategy: str,
    *,
    schedule_name: str | None = None,
    notes: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    config = load_config(required=True)
    assert config is not None

    try:
        plan = build_run_plan(
            config,
            project,
            tool,
            strategy,
            allow_missing_project=dry_run,
            allow_missing_executable=dry_run,
        )
    except TokenGoblinError as exc:
        if dry_run:
            raise
        command = f"{tool} {strategy}"
        prompt_file = None
        try:
            prompt_file = str(prompt_file_for(config, tool, strategy))
        except Exception:
            pass
        return failure_result(
            config=config,
            schedule_name=schedule_name,
            project=project,
            tool=tool,
            strategy=strategy,
            command=command,
            prompt_file=prompt_file,
            message=str(exc),
            notes=notes,
        )

    if dry_run:
        return {
            "dry_run": True,
            "project": project,
            "tool": tool,
            "strategy": strategy,
            "command": plan.command_display,
            "prompt_file": str(plan.prompt_path),
            "project_path": str(plan.project_path),
            "timeout_seconds": plan.timeout_seconds,
        }

    stdout_path, stderr_path = make_log_paths(project, tool, strategy, schedule_name)
    run_id = insert_run(
        config=config,
        schedule_name=schedule_name,
        project=project,
        tool=tool,
        strategy=strategy,
        command=plan.command_display,
        prompt_file=str(plan.prompt_path),
        status="running",
        stdout_path=str(stdout_path),
        stderr_path=str(stderr_path),
        notes=notes,
    )

    start = time.monotonic()
    stdout = ""
    stderr = ""
    exit_code: int | None = None
    status = "failed"
    skip_reason: str | None = None

    try:
        completed = subprocess.run(
            plan.command_args,
            cwd=str(plan.cwd),
            capture_output=True,
            text=True,
            # Claude Code and Codex print UTF-8; without this, Windows decodes with the console code page (cp950 on
            # zh-TW) and every Chinese character in the logs turns into replacement marks.
            encoding="utf-8",
            timeout=plan.timeout_seconds,
            errors="replace",
            # the prompt is an argument; nothing should wait on the scheduler's (or the UI server's) stdin
            stdin=subprocess.DEVNULL,
            shell=False,
        )
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        exit_code = completed.returncode
        status = "success" if completed.returncode == 0 else "failed"
    except subprocess.TimeoutExpired as exc:
        # On a timeout the captured output is bytes even with text=True.
        stdout = as_text(exc.stdout)
        stderr = as_text(exc.stderr) + f"\nCommand timed out after {plan.timeout_seconds} seconds.\n"
        exit_code = None
        status = "timeout"
        skip_reason = "timeout"
    except OSError as exc:
        stderr = str(exc) + "\n"
        exit_code = None
        status = "failed"
        skip_reason = str(exc)

    duration = round(time.monotonic() - start, 3)
    stdout_path.write_text(stdout, encoding="utf-8", errors="replace")
    stderr_path.write_text(stderr, encoding="utf-8", errors="replace")
    update_run(run_id, duration_seconds=duration, exit_code=exit_code, status=status, skip_reason=skip_reason)
    if schedule_name:
        update_schedule_state(schedule_name, status, skip_reason)

    return {
        "id": run_id,
        "status": status,
        "exit_code": exit_code,
        "duration_seconds": duration,
        "command": plan.command_display,
        "prompt_file": str(plan.prompt_path),
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
        "stdout_preview": preview_text(stdout),
        "stderr_preview": preview_text(stderr),
        "skip_reason": skip_reason,
    }


def get_total_runs_today(config: dict[str, Any] | None = None) -> int:
    key = date_key_for(now_local(config))
    with connect_db() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count FROM runs
            WHERE date_key = ? AND status NOT IN ('skipped', 'dry_run')
            """,
            (key,),
        ).fetchone()
        return int(row["count"])


def count_schedule_runs_today(schedule_name: str, config: dict[str, Any] | None = None) -> int:
    key = date_key_for(now_local(config))
    with connect_db() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count FROM runs
            WHERE date_key = ? AND schedule_name = ? AND status NOT IN ('skipped', 'dry_run')
            """,
            (key, schedule_name),
        ).fetchone()
        return int(row["count"])


def recent_actual_schedule_run(schedule_name: str) -> dict[str, Any] | None:
    with connect_db() as conn:
        row = conn.execute(
            """
            SELECT * FROM runs
            WHERE schedule_name = ? AND status NOT IN ('skipped', 'dry_run')
            ORDER BY id DESC
            LIMIT 1
            """,
            (schedule_name,),
        ).fetchone()
        return row_to_dict(row)


def schedule_ran_in_window(schedule_name: str, window_start: datetime, window_end: datetime) -> bool:
    with connect_db() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count FROM runs
            WHERE schedule_name = ?
              AND status NOT IN ('skipped', 'dry_run')
              AND timestamp >= ?
              AND timestamp < ?
            """,
            (schedule_name, timestamp_for(window_start), timestamp_for(window_end)),
        ).fetchone()
        return int(row["count"]) > 0


def today_summary(config: dict[str, Any] | None = None) -> dict[str, int]:
    key = date_key_for(now_local(config))
    summary = {"total": 0, "success": 0, "failed": 0, "skipped": 0, "timeout": 0, "running": 0}
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS count FROM runs WHERE date_key = ? GROUP BY status",
            (key,),
        ).fetchall()
    for row in rows:
        status = row["status"]
        count = int(row["count"])
        summary[status] = count
        summary["total"] += count
    return summary


def get_last_run() -> dict[str, Any] | None:
    with connect_db() as conn:
        row = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        return row_to_dict(row)


def query_runs(
    *,
    config: dict[str, Any] | None = None,
    range_name: str = "today",
    last_days: int | None = None,
    project: str | None = None,
    tool: str | None = None,
    strategy: str | None = None,
    status: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    current = now_local(config)
    if last_days is not None:
        start_date = (current - timedelta(days=max(last_days - 1, 0))).strftime("%Y-%m-%d")
        clauses.append("date_key >= ?")
        params.append(start_date)
    elif range_name == "today":
        clauses.append("date_key = ?")
        params.append(date_key_for(current))
    elif range_name == "7d":
        clauses.append("date_key >= ?")
        params.append((current - timedelta(days=6)).strftime("%Y-%m-%d"))

    for column, value in [
        ("project", project),
        ("tool", tool),
        ("strategy", strategy),
        ("status", status),
    ]:
        if value:
            clauses.append(f"{column} = ?")
            params.append(value)

    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with connect_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]


def get_run_detail(run_id: int) -> dict[str, Any] | None:
    with connect_db() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        detail = dict(row)
    detail["stdout"] = read_log_file(detail.get("stdout_path"))
    detail["stderr"] = read_log_file(detail.get("stderr_path"))
    return detail


def schedule_window(config: dict[str, Any], schedule: dict[str, Any], dt: datetime) -> tuple[datetime, datetime] | None:
    """The execution window that holds dt, else today's. A window that starts late in the evening runs past
    midnight, so yesterday's window is the one that holds a check made just after midnight."""
    parsed_time = parse_hhmm(str(schedule.get("time", "")))
    if parsed_time is None:
        return None
    windows = []
    for days_back in (0, 1):
        day = dt - timedelta(days=days_back)
        start = day.replace(hour=parsed_time.hour, minute=parsed_time.minute, second=0, microsecond=0)
        windows.append((start, start + timedelta(minutes=WINDOW_MINUTES)))
    return next((w for w in windows if w[0] <= dt < w[1]), windows[0])


def evaluate_schedule(
    config: dict[str, Any],
    schedule: dict[str, Any],
    dt: datetime | None = None,
) -> dict[str, Any]:
    current = dt or now_local(config)
    name = str(schedule.get("name", ""))
    if not schedule.get("enabled", False):
        return {"eligible": False, "reason": "schedule disabled"}

    project_name = schedule.get("project")
    tool = schedule.get("tool")
    strategy = schedule.get("strategy")
    projects = config.get("projects", {})
    strategies = config.get("strategies", {})
    if project_name not in projects:
        return {"eligible": False, "reason": "project not configured"}
    project_config = projects[project_name]
    if not project_config.get("enabled", False):
        return {"eligible": False, "reason": "project disabled"}
    if tool not in VALID_TOOLS:
        return {"eligible": False, "reason": "invalid tool"}
    tool_config = project_config.get("tools", {}).get(tool)
    if not tool_config or not tool_config.get("enabled", False):
        return {"eligible": False, "reason": "tool disabled"}
    if strategy not in strategies:
        return {"eligible": False, "reason": "strategy not configured"}

    window = schedule_window(config, schedule, current)
    if window is None:
        return {"eligible": False, "reason": "invalid schedule time"}
    window_start, window_end = window
    # The day the window belongs to: for a check just after midnight, the day the window opened.
    weekday = VALID_DAYS[window_start.weekday()]
    if weekday not in schedule.get("days", []):
        return {"eligible": False, "reason": f"not scheduled for {weekday}"}
    if not (window_start <= current < window_end):
        return {"eligible": False, "reason": "outside execution window"}
    if schedule_ran_in_window(name, window_start, window_end):
        return {"eligible": False, "reason": "already ran in this execution window"}

    cooldown = int(schedule.get("cooldown_minutes", strategies[strategy].get("cooldown_minutes", 0)))
    last_run = recent_actual_schedule_run(name)
    if last_run:
        try:
            last_dt = datetime.fromisoformat(last_run["timestamp"])
            if current - last_dt < timedelta(minutes=cooldown):
                return {"eligible": False, "reason": "cooldown active"}
        except Exception:
            pass

    max_runs = int(schedule.get("max_runs_per_day", strategies[strategy].get("max_runs_per_day", 1)))
    if count_schedule_runs_today(name, config) >= max_runs:
        return {"eligible": False, "reason": "schedule max runs reached"}

    max_total = int(config.get("global", {}).get("max_total_runs_per_day", 0))
    if max_total and get_total_runs_today(config) >= max_total:
        return {"eligible": False, "reason": "global max runs reached"}

    project_path = resolve_project_path(str(project_config.get("path", "")))
    if not project_path.exists():
        return {"eligible": False, "reason": f"project path missing: {project_path}"}

    prompt_path = prompt_file_for(config, str(tool), str(strategy))
    if not prompt_path.exists():
        return {"eligible": False, "reason": f"prompt file missing: {prompt_path}"}

    return {"eligible": True, "reason": "eligible"}


def log_schedule_skip(config: dict[str, Any], schedule: dict[str, Any], reason: str) -> int:
    return insert_run(
        config=config,
        schedule_name=str(schedule.get("name", "")),
        project=str(schedule.get("project", "")),
        tool=str(schedule.get("tool", "")),
        strategy=str(schedule.get("strategy", "")),
        command="",
        prompt_file=None,
        status="skipped",
        skip_reason=reason,
        notes=str(schedule.get("notes", "")),
    )


def run_schedule_check(verbose: bool = False) -> list[dict[str, Any]]:
    config = load_config(required=True)
    assert config is not None
    init_db()
    results: list[dict[str, Any]] = []
    current = now_local(config)
    for schedule in config.get("schedules", []):
        name = str(schedule.get("name", ""))
        evaluation = evaluate_schedule(config, schedule, current)
        if evaluation["eligible"]:
            result = run_strategy(
                str(schedule.get("project", "")),
                str(schedule.get("tool", "")),
                str(schedule.get("strategy", "")),
                schedule_name=name,
                notes=str(schedule.get("notes", "")),
            )
            result["schedule_name"] = name
            results.append(result)
        else:
            reason = str(evaluation["reason"])
            result = {"schedule_name": name, "status": "skipped", "skip_reason": reason}
            if verbose:
                skip_id = log_schedule_skip(config, schedule, reason)
                update_schedule_state(name, "skipped", reason)
                result["id"] = skip_id
                print(f"Skipped {name}: {reason}")
            results.append(result)
    return results


def get_schedule_state(schedule_name: str) -> dict[str, Any] | None:
    with connect_db() as conn:
        row = conn.execute(
            "SELECT * FROM schedule_state WHERE schedule_name = ?",
            (schedule_name,),
        ).fetchone()
        return row_to_dict(row)


def next_approximate_run(config: dict[str, Any], schedule: dict[str, Any]) -> str | None:
    parsed_time = parse_hhmm(str(schedule.get("time", "")))
    if parsed_time is None or not schedule.get("enabled", False):
        return None
    current = now_local(config)
    days = set(schedule.get("days", []))
    for offset in range(0, 15):
        candidate_date = current.date() + timedelta(days=offset)
        weekday = VALID_DAYS[candidate_date.weekday()]
        if weekday not in days:
            continue
        candidate = datetime.combine(candidate_date, parsed_time, tzinfo=current.tzinfo)
        if candidate >= current:
            return candidate.isoformat(timespec="minutes")
    return None


def schedules_with_state(config: dict[str, Any]) -> list[dict[str, Any]]:
    current = now_local(config)
    enriched: list[dict[str, Any]] = []
    for schedule in config.get("schedules", []):
        name = str(schedule.get("name", ""))
        item = dict(schedule)
        item["state"] = get_schedule_state(name)
        item["evaluation"] = evaluate_schedule(config, schedule, current)
        item["next_approximate_run"] = next_approximate_run(config, schedule)
        item["today_count"] = count_schedule_runs_today(name, config)
        enriched.append(item)
    return enriched


def tool_availability(config: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    availability: dict[str, dict[str, Any]] = {
        "claude": {"configured": False, "found": False, "path": None},
        "codex": {"configured": False, "found": False, "path": None},
    }
    if not config:
        return availability
    for project in config.get("projects", {}).values():
        for tool in VALID_TOOLS:
            tool_config = project.get("tools", {}).get(tool, {})
            if tool_config.get("enabled", False):
                availability[tool]["configured"] = True
                found, path = command_exists(str(tool_config.get("command", tool)))
                availability[tool]["found"] = availability[tool]["found"] or found
                availability[tool]["path"] = availability[tool]["path"] or path
    return availability


def doctor_checks() -> dict[str, Any]:
    config = load_config(required=False)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, message: str, **extra: Any) -> None:
        payload = {"name": name, "ok": ok, "message": message}
        payload.update(extra)
        checks.append(payload)

    add("platform", platform.system().lower() == "windows", f"Running on {platform.system()}")
    add("config", CONFIG_PATH.exists(), f"config.json {'found' if CONFIG_PATH.exists() else 'missing'}", path=str(CONFIG_PATH))
    add("database", DB_PATH.exists(), f"database {'found' if DB_PATH.exists() else 'missing'}", path=str(DB_PATH))
    add("logs", LOGS_DIR.exists() and os.access(LOGS_DIR, os.W_OK), f"logs folder {'writable' if LOGS_DIR.exists() else 'missing'}", path=str(LOGS_DIR))
    add("web", WEB_DIR.exists(), f"web folder {'found' if WEB_DIR.exists() else 'missing'}", path=str(WEB_DIR))

    if config is None:
        add("config_valid", False, "Run python tokengoblin.py init before using TokenGoblin")
        return {"ok": False, "checks": checks}

    validation_errors = validate_config(config)
    add("config_valid", not validation_errors, "config valid" if not validation_errors else "; ".join(validation_errors))

    # Schedules, daily limits and run dates follow global.timezone. Without time zone data (Windows has none unless
    # the tzdata package is installed) or with a misspelt name, the computer's own clock zone is used instead.
    timezone_name = str(config.get("global", {}).get("timezone", "Asia/Taipei"))
    if local_timezone(config) is not None:
        add("timezone", True, f"timezone {timezone_name}", timezone=timezone_name)
    else:
        add(
            "timezone",
            False,
            f"timezone {timezone_name} is not available, so schedules use this computer's own time zone. "
            "Check the name (for example Asia/Taipei) or install time zone data: py -3 -m pip install tzdata",
            timezone=timezone_name,
        )

    prompt_paths: set[Path] = set()
    for strategy_name in config.get("strategies", {}):
        for tool in VALID_TOOLS if strategy_name == "quota_primer" else ["codex"]:
            try:
                prompt_paths.add(prompt_file_for(config, tool, strategy_name))
            except Exception:
                pass
    for prompt_path in sorted(prompt_paths):
        add("prompt", prompt_path.exists(), f"{prompt_path.name} {'found' if prompt_path.exists() else 'missing'}", path=str(prompt_path))

    for project_name, project in config.get("projects", {}).items():
        path = resolve_project_path(str(project.get("path", "")))
        add("project_path", path.exists(), f"{project_name}: {path}", project=project_name, path=str(path))
        for tool in VALID_TOOLS:
            tool_config = project.get("tools", {}).get(tool, {})
            if not tool_config.get("enabled", False):
                add("cli", True, f"{project_name}: {tool} disabled", project=project_name, tool=tool)
                continue
            command = str(tool_config.get("command", tool))
            safe, safe_message = safe_tool_command(tool, command)
            if not safe:
                add("cli", False, f"{project_name}: {safe_message}", project=project_name, tool=tool)
                continue
            found, path = command_exists(command)
            add("cli", found, f"{project_name}: {tool} {'found' if found else 'not found'}", project=project_name, tool=tool, path=path)

    return {"ok": all(item["ok"] for item in checks), "checks": checks}


def status_payload() -> dict[str, Any]:
    config = load_config(required=False)
    init_db()
    schedules = schedules_with_state(config) if config else []
    next_jobs = [item for item in schedules if item.get("next_approximate_run")]
    next_jobs.sort(key=lambda item: item["next_approximate_run"])
    return {
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
        "current_time": timestamp_for(now_local(config)),
        "config_exists": CONFIG_PATH.exists(),
        "db_exists": DB_PATH.exists(),
        "today_summary": today_summary(config),
        "last_run": get_last_run(),
        "next_scheduled_job": next_jobs[0] if next_jobs else None,
        "tool_availability": tool_availability(config),
        "database_status": "ok" if DB_PATH.exists() else "missing",
        "config_status": "ok" if config else "missing",
    }


def task_scheduler_command() -> dict[str, str]:
    script = ROOT_LAUNCHER if ROOT_LAUNCHER.exists() else Path(__file__).resolve()
    python_exe = Path(sys.executable).resolve()
    task_run = f'\\"{python_exe}\\" \\"{script}\\" schedule-check'
    command = (
        'schtasks /Create /TN "TokenGoblin Schedule Check" /SC MINUTE /MO 5 '
        f'/TR "{task_run}" /F'
    )
    powershell = (
        "$Action = New-ScheduledTaskAction "
        f'-Execute "{python_exe}" '
        f'-Argument "\\"{script}\\" schedule-check"; '
        '$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) '
        '-RepetitionInterval (New-TimeSpan -Minutes 5); '
        'Register-ScheduledTask -TaskName "TokenGoblin Schedule Check" '
        "-Action $Action -Trigger $Trigger -Force"
    )
    return {"command": command, "powershell": powershell, "python": str(python_exe), "script": str(script)}


def print_report(args: argparse.Namespace) -> None:
    config = load_config(required=False)
    init_db()
    range_name = "today" if args.today else "all"
    last_days = args.last
    runs = query_runs(
        config=config,
        range_name=range_name,
        last_days=last_days,
        project=args.project,
        tool=args.tool,
        strategy=args.strategy,
        status=args.status,
        limit=200,
    )
    title = "TokenGoblin Report - Today" if args.today else "TokenGoblin Report"
    if last_days:
        title = f"TokenGoblin Report - Last {last_days} Days"
    print(title)
    print()
    total = len(runs)
    success = sum(1 for run in runs if run["status"] == "success")
    failed = sum(1 for run in runs if run["status"] == "failed")
    skipped = sum(1 for run in runs if run["status"] == "skipped")
    print(f"Total runs: {total}")
    print(f"Successful runs: {success}")
    print(f"Failed runs: {failed}")
    print(f"Skipped runs: {skipped}")
    print("By tool:")
    for tool in sorted({run["tool"] for run in runs}):
        print(f"  {tool}: {sum(1 for run in runs if run['tool'] == tool)}")
    print("By strategy:")
    for strategy in sorted({run["strategy"] for run in runs}):
        print(f"  {strategy}: {sum(1 for run in runs if run['strategy'] == strategy)}")
    print()
    print("Recent runs:")
    print(f"{'ID':<5} {'Timestamp':<25} {'Project':<12} {'Tool':<8} {'Strategy':<18} {'Status':<10} {'Exit':<5}")
    print("-" * 92)
    for run in runs[:25]:
        exit_code = "" if run["exit_code"] is None else str(run["exit_code"])
        print(
            f"{run['id']:<5} {run['timestamp']:<25} {run['project']:<12} {run['tool']:<8} "
            f"{run['strategy']:<18} {run['status']:<10} {exit_code:<5}"
        )


STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class TokenGoblinHandler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{APP_VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), format % args))

    def send_json(self, payload: Any, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, message: str, status: int = 400) -> None:
        self.send_json({"ok": False, "error": message}, status)

    def read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise TokenGoblinError(f"Invalid JSON payload: {exc}") from exc
        if not isinstance(payload, dict):
            raise TokenGoblinError("JSON payload must be an object")
        return payload

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/api/status":
                self.send_json(status_payload())
            elif path == "/api/config":
                config = load_config(required=False)
                self.send_json({"exists": config is not None, "config": config or default_config()})
            elif path == "/api/runs":
                config = load_config(required=False)
                range_name = query.get("range", ["today"])[0]
                runs = query_runs(
                    config=config,
                    range_name=range_name,
                    project=query.get("project", [None])[0] or None,
                    tool=query.get("tool", [None])[0] or None,
                    strategy=query.get("strategy", [None])[0] or None,
                    status=query.get("status", [None])[0] or None,
                )
                self.send_json({"runs": runs})
            elif path.startswith("/api/run/"):
                tail = path.rsplit("/", 1)[-1]
                detail = get_run_detail(int(tail)) if tail.isdigit() else None
                if not detail:
                    self.send_error_json("Run not found", HTTPStatus.NOT_FOUND)
                else:
                    self.send_json({"run": detail})
            elif path == "/api/doctor":
                self.send_json(doctor_checks())
            elif path == "/api/schedules":
                config = load_config(required=True)
                assert config is not None
                self.send_json({"schedules": schedules_with_state(config)})
            elif path == "/api/task-scheduler-command":
                self.send_json(task_scheduler_command())
            else:
                self.serve_static(path)
        except TokenGoblinError as exc:
            self.send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # pragma: no cover - keeps local API friendly.
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            payload = self.read_json_body()
            if path == "/api/config":
                config = payload.get("config", payload)
                if not isinstance(config, dict):
                    raise TokenGoblinError("config must be an object")
                backup = save_config(config)
                self.send_json({"ok": True, "backup": str(backup) if backup else None})
            elif path == "/api/run":
                result = run_strategy(
                    str(payload.get("project", "")),
                    str(payload.get("tool", "")),
                    str(payload.get("strategy", "")),
                    dry_run=bool(payload.get("dry_run", False)),
                )
                self.send_json({"ok": True, "result": result})
            elif path == "/api/schedule-check":
                results = run_schedule_check(verbose=False)
                self.send_json({"ok": True, "results": results})
            else:
                self.send_error_json("Unknown endpoint", HTTPStatus.NOT_FOUND)
        except TokenGoblinError as exc:
            self.send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # pragma: no cover
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def serve_static(self, path: str) -> None:
        rel = "index.html" if path in {"", "/"} else unquote(path).lstrip("/")
        full_path = (WEB_DIR / rel).resolve()
        try:
            if not full_path.is_relative_to(WEB_DIR.resolve()):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
        except Exception:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not full_path.exists() or not full_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content = full_path.read_bytes()
        # Python's mimetypes reads the Windows registry, where other software can map .js or .css to text/plain;
        # a browser then refuses the stylesheet. The UI's own file types are fixed here.
        content_type = STATIC_TYPES.get(full_path.suffix.lower()) or mimetypes.guess_type(str(full_path))[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def run_ui(port: int, open_browser: bool) -> None:
    if not WEB_DIR.exists():
        raise TokenGoblinError(f"web folder is missing: {WEB_DIR}")
    host = "127.0.0.1"
    server = ThreadingHTTPServer((host, port), TokenGoblinHandler)
    url = f"http://{host}:{port}"
    print(f"TokenGoblin UI running at {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping TokenGoblin UI.")
    finally:
        server.server_close()


def command_init(args: argparse.Namespace) -> int:
    result = init_project(force=args.force)
    print("TokenGoblin initialized.")
    if result["created"]:
        print("Created or refreshed:")
        for path in result["created"]:
            print(f"  {path}")
    if result["skipped"]:
        print("Kept existing files:")
        for path in result["skipped"]:
            print(f"  {path}")
    return 0


def command_dry_run(args: argparse.Namespace) -> int:
    result = run_strategy(args.project, args.tool, args.strategy, dry_run=True)
    print("TokenGoblin dry run")
    print(f"Project: {result['project']}")
    print(f"Tool: {result['tool']}")
    print(f"Strategy: {result['strategy']}")
    print(f"Project path: {result['project_path']}")
    print(f"Prompt file: {result['prompt_file']}")
    print(f"Timeout: {result['timeout_seconds']} seconds")
    print("Command:")
    print(result["command"])
    return 0


def command_run(args: argparse.Namespace) -> int:
    result = run_strategy(args.project, args.tool, args.strategy)
    print(f"Run ID: {result['id']}")
    print(f"Status: {result['status']}")
    print(f"Exit code: {result['exit_code']}")
    print(f"Duration: {result['duration_seconds']} seconds")
    print(f"Stdout log: {result['stdout_path']}")
    print(f"Stderr log: {result['stderr_path']}")
    if result.get("stderr_preview"):
        print("Stderr preview:")
        print(result["stderr_preview"])
    return 0 if result["status"] == "success" else 1


def command_schedule_check(args: argparse.Namespace) -> int:
    results = run_schedule_check(verbose=args.verbose)
    if not args.verbose:
        for result in results:
            if result.get("status") == "skipped":
                continue
            print(f"{result.get('schedule_name')}: {result.get('status')}")
    return 0


def command_doctor(_args: argparse.Namespace) -> int:
    report = doctor_checks()
    print("TokenGoblin Doctor")
    for check in report["checks"]:
        mark = "OK" if check["ok"] else "WARN"
        print(f"[{mark}] {check['message']}")
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tokengoblin.py", description="TokenGoblin local AI CLI scheduling utility")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Create config, prompts, folders, and SQLite database")
    init_parser.add_argument("--force", action="store_true", help="Overwrite generated config and prompt files")
    init_parser.set_defaults(func=command_init)

    run_parser = subparsers.add_parser("run", help="Run a configured strategy immediately")
    run_parser.add_argument("--project", required=True)
    run_parser.add_argument("--tool", required=True, choices=sorted(VALID_TOOLS))
    run_parser.add_argument("--strategy", required=True)
    run_parser.set_defaults(func=command_run)

    dry_parser = subparsers.add_parser("dry-run", help="Print the command without calling an AI CLI")
    dry_parser.add_argument("--project", required=True)
    dry_parser.add_argument("--tool", required=True, choices=sorted(VALID_TOOLS))
    dry_parser.add_argument("--strategy", required=True)
    dry_parser.set_defaults(func=command_dry_run)

    schedule_parser = subparsers.add_parser("schedule-check", help="Run due schedules")
    schedule_parser.add_argument("--verbose", action="store_true", help="Print and log skipped schedules")
    schedule_parser.set_defaults(func=command_schedule_check)

    report_parser = subparsers.add_parser("report", help="Print recent run history")
    report_parser.add_argument("--today", action="store_true")
    report_parser.add_argument("--last", type=int, help="Show the last N days")
    report_parser.add_argument("--project")
    report_parser.add_argument("--tool", choices=sorted(VALID_TOOLS))
    report_parser.add_argument("--strategy")
    report_parser.add_argument("--status")
    report_parser.set_defaults(func=print_report)

    doctor_parser = subparsers.add_parser("doctor", help="Check config, prompts, database, and external CLIs")
    doctor_parser.set_defaults(func=command_doctor)

    ui_parser = subparsers.add_parser("ui", help="Start the local browser UI")
    ui_parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    ui_parser.add_argument("--open", action="store_true", help="Open the browser automatically")
    ui_parser.set_defaults(func=lambda args: (run_ui(args.port, args.open) or 0))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except TokenGoblinError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
