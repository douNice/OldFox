"""站内通知中心存储。

每个用户一份独立的通知流水（sqlite，默认 ``data/astra_notifications.db``，
可用 ``ASTRA_NOTIFY_DB`` 覆盖）。通知是**只属于该用户**的数据，查询必须带
``user_id``；管理员不在此库读取用户通知内容。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ["ASTRA_NOTIFY_DB"]) if os.environ.get("ASTRA_NOTIFY_DB") else ROOT / "data" / "astra_notifications.db"
BJ_TZ = timezone(timedelta(hours=8))

#: 通知类别：交易、账户与连接、风控、系统、社区（第三阶段起用）。
KINDS = ("trade", "account", "risk", "system", "community")
LEVELS = ("info", "success", "warning", "error")
MAX_TITLE_LENGTH = 120
MAX_BODY_LENGTH = 2000

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL DEFAULT 'system',
  level TEXT NOT NULL DEFAULT 'info',
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  meta TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL,
  read_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, id);
CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(user_id, read_at);
"""


def _now() -> int:
    return int(time.time())


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, BJ_TZ).strftime("%Y-%m-%d %H:%M:%S") if epoch else ""


class NotificationStore:
    def __init__(self, path: Optional[Path] = None):
        self._explicit_path = path
        self._prepared: Path | None = None

    @property
    def path(self) -> Path:
        # 调用期解析：测试沙箱会 patch 模块级 DB_PATH。
        return self._explicit_path if self._explicit_path is not None else DB_PATH

    def _prepare(self) -> None:
        import sqlite3

        path = self.path
        if self._prepared == path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=30)
        try:
            connection.executescript(SCHEMA)
        finally:
            connection.close()
        self._prepared = path

    def _connect(self):
        import sqlite3

        self._prepare()
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _public(row) -> dict[str, Any]:
        record = dict(row)
        try:
            record["meta"] = json.loads(record.get("meta") or "{}")
        except json.JSONDecodeError:
            record["meta"] = {}
        record["created_at_text"] = _iso(int(record.get("created_at") or 0))
        record["read"] = bool(record.get("read_at"))
        return record

    def add(self, user_id: int, title: str, body: str = "", kind: str = "system",
            level: str = "info", meta: dict[str, Any] | None = None) -> dict[str, Any]:
        title = str(title or "").strip()[:MAX_TITLE_LENGTH]
        if not title:
            raise ValueError("通知标题不能为空")
        kind = kind if kind in KINDS else "system"
        level = level if level in LEVELS else "info"
        payload = json.dumps(meta or {}, ensure_ascii=False)[:4000]
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO notifications(user_id,kind,level,title,body,meta,created_at) VALUES (?,?,?,?,?,?,?)",
                (int(user_id), kind, level, title, str(body or "")[:MAX_BODY_LENGTH], payload, _now()),
            )
            row = connection.execute("SELECT * FROM notifications WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._public(row)

    def list(self, user_id: int, *, limit: int = 50, before_id: int = 0,
             unread_only: bool = False, kind: str = "") -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        clauses = ["user_id=?"]
        params: list[Any] = [int(user_id)]
        if before_id:
            clauses.append("id<?")
            params.append(int(before_id))
        if unread_only:
            clauses.append("read_at=0")
        if kind in KINDS:
            clauses.append("kind=?")
            params.append(kind)
        where = " AND ".join(clauses)
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM notifications WHERE {where} ORDER BY id DESC LIMIT ?", (*params, limit)
            ).fetchall()
            unread = connection.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at=0", (int(user_id),)
            ).fetchone()[0]
        items = [self._public(row) for row in rows]
        return {
            "items": items,
            "unread": int(unread),
            "next_before_id": items[-1]["id"] if items else 0,
            "has_more": len(items) == limit,
        }

    def mark_read(self, user_id: int, ids: Iterable[int] | None = None) -> int:
        now = _now()
        with self._connect() as connection:
            if ids is None:
                cursor = connection.execute(
                    "UPDATE notifications SET read_at=? WHERE user_id=? AND read_at=0", (now, int(user_id))
                )
            else:
                wanted = [int(i) for i in ids][:500]
                if not wanted:
                    return 0
                marks = ",".join("?" for _ in wanted)
                cursor = connection.execute(
                    f"UPDATE notifications SET read_at=? WHERE user_id=? AND read_at=0 AND id IN ({marks})",
                    (now, int(user_id), *wanted),
                )
        return int(cursor.rowcount or 0)

    def delete(self, user_id: int, notification_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM notifications WHERE id=? AND user_id=?", (int(notification_id), int(user_id))
            )
        return bool(cursor.rowcount)

    def prune(self, user_id: int, keep: int = 500) -> int:
        """只保留最近 ``keep`` 条，避免通知表无限增长。"""
        keep = max(20, int(keep))
        with self._connect() as connection:
            cursor = connection.execute(
                """DELETE FROM notifications WHERE user_id=? AND id NOT IN
                   (SELECT id FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT ?)""",
                (int(user_id), int(user_id), keep),
            )
        return int(cursor.rowcount or 0)
