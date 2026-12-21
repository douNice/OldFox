"""Standalone process scheduler for ASTRA maintenance jobs.

It owns scheduling but deliberately invokes existing scripts as isolated processes,
which preserves each script's file lock and fail-closed behavior.
"""
from __future__ import annotations
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

try:
    from astra_backend.schedule_store import load_schedule
except ModuleNotFoundError:
    from schedule_store import load_schedule

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
DATA = ROOT / "data"
LOGS = ROOT / "logs"
_BJ = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)


class BeijingFormatter(logging.Formatter):
    """Convert each record's creation epoch, never the formatting wall clock."""

    @staticmethod
    def converter(timestamp):
        return datetime.fromtimestamp(timestamp, _BJ).timetuple()


def configure_logging() -> None:
    # Only this scheduler's handler uses Beijing time; leave global logging alone.
    LOGS.mkdir(exist_ok=True)
    if not logger.handlers:
        handler = logging.FileHandler(LOGS / "astra_scheduler.log")
        handler.setFormatter(BeijingFormatter(
            "%(asctime)s +08:00 %(levelname)s %(message)s"
        ))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

JOBS = {
    "trader": ("ai_factor_trader.py", 15 * 60),
    "factor_library": ("factor_library.py", 60),
    "news": ("news_sentiment_harvester.py", 10 * 60),
    "daily_briefing": ("daily_summary_and_backup.py", None),
    "self_improvement": ("self_improvement_engine.py", None),
    "nightly_backup": ("nightly_backup_and_clean.py", None),
    "daily_system_issues": ("daily_system_issue_summary.py", None),
}


def run_script(name: str, extra_env: dict[str, str] | None = None) -> None:
    script = SCRIPTS / JOBS[name][0]
    env = {**os.environ, **extra_env} if extra_env else None
    result = subprocess.run([sys.executable, str(script)], cwd=ROOT, text=True, capture_output=True, timeout=600, env=env)
    label = f"{name}[{extra_env['ASTRA_ACCOUNT_ID']}]" if extra_env and extra_env.get("ASTRA_ACCOUNT_ID") else name
    if result.returncode:
        logger.error("job=%s rc=%s stderr=%s", label, result.returncode, result.stderr[-1000:])
    else:
        logger.info("job=%s completed stdout=%s", label, result.stdout[-500:])


def run_traders() -> None:
    """每个启用的交易账户一个独立进程：独立数据目录、独立凭证、独立锁。

    无启用账户时回退为单进程（主数据目录 + 主凭证），保持原有部署行为。
    """
    try:
        from astra_backend.trading_accounts import account_data_dir, list_accounts, runtime_overrides
    except Exception as exc:  # pragma: no cover - 导入失败不应阻断传统单账户
        logger.error("trading_accounts unavailable: %s", exc)
        run_script("trader")
        return
    active = [a for a in list_accounts() if a.get("enabled") and a.get("has_credentials")]
    if not active:
        run_script("trader")
        return
    for account in active:
        account_id = str(account["id"])
        overrides = runtime_overrides(account_id)
        if not overrides:
            continue
        run_script("trader", {
            "ASTRA_ACCOUNT_ID": account_id,
            "ASTRA_DATA_DIR": str(account_data_dir(account_id)),
            "ASTRA_EDITION": str(overrides["venue"]).upper(),
        })


def due_daily(now: datetime, schedule_time: str, last_run: datetime | None) -> bool:
    try:
        hour, minute = [int(part) for part in schedule_time.split(":", 1)]
    except (TypeError, ValueError):
        return False
    if (now.hour, now.minute) != (hour, minute):
        return False
    return not last_run or last_run.date() != now.date() or (last_run.hour, last_run.minute) != (hour, minute)


def main() -> None:
    configure_logging()
    DATA.mkdir(exist_ok=True)
    lock_path = DATA / ".astra_scheduler.lock"
    lock_fp = None
    lock_guard = None
    if fcntl is not None:
        lock_fp = lock_path.open("w", encoding="utf-8")
        try:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            lock_fp.close()
            raise SystemExit("ASTRA standalone scheduler already running") from exc
    else:
        from astra_backend.file_locks import NonBlockingFileLock

        lock_guard = NonBlockingFileLock(lock_path)
        if not lock_guard.try_acquire():
            raise SystemExit("ASTRA standalone scheduler already running")
    try:
        tz = timezone(timedelta(hours=8))
        last: dict[str, datetime | None] = {key: None for key in JOBS}
        logger.info("ASTRA standalone scheduler v6.6.2 started")
        while True:
            now = datetime.now(tz).replace(second=0, microsecond=0)
            current = datetime.now(tz)
            if not last["trader"] or (current - last["trader"]).total_seconds() >= 15 * 60:
                run_traders()
                last["trader"] = datetime.now(tz)
            if not last["factor_library"] or (current - last["factor_library"]).total_seconds() >= 60:
                run_script("factor_library")
                last["factor_library"] = datetime.now(tz)
            if not last["news"] or (current - last["news"]).total_seconds() >= 10 * 60:
                run_script("news")
                last["news"] = datetime.now(tz)
            schedule = load_schedule()
            briefing_times = schedule.get("briefing_times", ["08:00", "20:00"])
            if any(due_daily(now, schedule_time, last["daily_briefing"]) for schedule_time in briefing_times):
                run_script("daily_briefing")
                last["daily_briefing"] = now
            if due_daily(now, schedule.get("self_improvement_time", "20:00"), last["self_improvement"]):
                run_script("self_improvement")
                last["self_improvement"] = now
            if due_daily(now, schedule.get("backup_time", "02:00"), last["nightly_backup"]):
                run_script("nightly_backup")
                last["nightly_backup"] = now
            if due_daily(now, "00:00", last["daily_system_issues"]):
                run_script("daily_system_issues")
                last["daily_system_issues"] = now
            time.sleep(5)
    finally:
        if lock_guard is not None:
            lock_guard.release()
        if lock_fp is not None:
            lock_fp.close()


if __name__ == "__main__":
    main()
