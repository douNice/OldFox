#!/usr/bin/env python3
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
ISSUE_LOGS = (
    "ai_factor_trader.log",
    "astra_gateway.log",
    "astra_gateway_supervisor.log",
    "astra_scheduler.log",
    "uvicorn.log",
)
OUTPUT_PREFIX = "daily_system_issues_"
_BEIJING = timezone(timedelta(hours=8))
_TIMESTAMP = re.compile(r"\[?(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")
_ISSUE = re.compile(r"error|critical|traceback|exception|失败|错误|超时|告警|异常", re.IGNORECASE)


def summarize_system_issues(target_day: date | None = None) -> Path:
    target_day = target_day or (datetime.now(_BEIJING).date() - timedelta(days=1))
    found: dict[str, list[str]] = {}
    paths = [LOGS / filename for filename in ISSUE_LOGS]
    paths.extend(LOGS.glob("uvicorn*.log"))
    for path in dict.fromkeys(paths):
        if not path.is_file():
            continue
        filename = path.name
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        issues = []
        for line in lines:
            timestamp = _TIMESTAMP.search(line)
            if timestamp and timestamp.group(1) == target_day.isoformat() and _ISSUE.search(line):
                issues.append(line)
        if issues:
            found[filename] = issues

    output = [f"系统问题汇总 | 日期：{target_day.isoformat()}（北京时间）", ""]
    total = sum(len(lines) for lines in found.values())
    output.append(f"问题日志条数：{total}")
    if not total:
        output.append("未在系统日志中发现匹配的问题记录。")
    else:
        counts = Counter({name: len(lines) for name, lines in found.items()})
        output.append("来源统计：" + "；".join(f"{name} {counts[name]} 条" for name in found))
        output.append("")
        output.append("问题明细：")
        for filename, lines in found.items():
            output.append(f"\n[{filename}]")
            output.extend(lines[-500:])
    output_path = LOGS / f"{OUTPUT_PREFIX}{target_day.isoformat()}.log"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(output) + "\n", encoding="utf-8")
    print(f"系统问题汇总已写入：{output_path}")
    return output_path


if __name__ == "__main__":
    summarize_system_issues()
