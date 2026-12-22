"""普通用户账号与登录会话。

与管理员账号（``admin_auth``）**完全隔离**：独立的 sqlite 库、独立的会话表、
独立的请求头（``X-Astra-User-Session``）。管理员身份不能访问用户接口，用户身份
也不能访问管理后台接口。

存储：``data/astra_users.db``（可用 ``ASTRA_USER_DB`` 覆盖，供测试沙箱重定向）。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ["ASTRA_USER_DB"]) if os.environ.get("ASTRA_USER_DB") else ROOT / "data" / "astra_users.db"
BJ_TZ = timezone(timedelta(hours=8))
PBKDF2_ITERATIONS = 600_000
SESSION_SECONDS = int(os.getenv("ASTRA_USER_SESSION_SECONDS", str(7 * 24 * 60 * 60)))
USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{2,31}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8
MAX_FAILED_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
#: 风险提示版本：条款文案改动时递增，用户必须重新确认。
RISK_DISCLOSURE_VERSION = "2026-12-01"

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  email TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  iterations INTEGER NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  risk_accepted_version TEXT NOT NULL DEFAULT '',
  risk_accepted_at TEXT NOT NULL DEFAULT '',
  failed_attempts INTEGER NOT NULL DEFAULT 0,
  locked_until INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_login_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS user_sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token_hash TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  last_seen_at INTEGER NOT NULL,
  ip TEXT NOT NULL DEFAULT '',
  user_agent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_user_sessions_token ON user_sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id);
"""

PUBLIC_COLUMNS = (
    "id,username,email,enabled,risk_accepted_version,risk_accepted_at,"
    "created_at,updated_at,last_login_at,locked_until"
)


class UserAuthError(ValueError):
    """用户注册/资料输入无效。"""


def _now_text() -> str:
    return datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash_password(password: str, salt: bytes | None = None, iterations: int = PBKDF2_ITERATIONS) -> tuple[str, str, int]:
    salt = salt or secrets.token_bytes(24)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return digest.hex(), salt.hex(), iterations


def password_policy_error(password: str) -> str:
    """返回不满足密码策略的原因；空串表示通过。"""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"密码至少 {MIN_PASSWORD_LENGTH} 位"
    if len(password) > 128:
        return "密码最多 128 位"
    return ""


class UserAuthStore:
    def __init__(self, path: Optional[Path] = None):
        self._explicit_path = path
        self._prepared: Path | None = None

    @property
    def path(self) -> Path:
        # 调用期解析：测试沙箱会 patch 模块级 DB_PATH，实例不能把路径固定在构造时。
        return self._explicit_path if self._explicit_path is not None else DB_PATH

    def _prepare(self) -> None:
        path = self.path
        if self._prepared == path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(10):
            try:
                connection = sqlite3.connect(path, timeout=30)
                try:
                    connection.executescript(SCHEMA)
                finally:
                    connection.close()
                break
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < 9:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self._prepared = path

    def connect(self) -> sqlite3.Connection:
        self._prepare()
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def has_users(self) -> bool:
        with self.connect() as connection:
            return bool(connection.execute("SELECT 1 FROM users LIMIT 1").fetchone())

    def create_user(self, username: str, password: str, email: str = "") -> dict[str, Any]:
        username = str(username or "").strip()
        email = str(email or "").strip()
        if not USERNAME_RE.fullmatch(username):
            raise UserAuthError("用户名必须以字母开头，只能包含字母、数字、点、下划线或短横线，长度 3-32")
        if email and not EMAIL_RE.fullmatch(email):
            raise UserAuthError("邮箱格式不正确")
        policy = password_policy_error(password)
        if policy:
            raise UserAuthError(policy)
        password_hash, salt, iterations = _hash_password(password)
        now = _now_text()
        try:
            with self.connect() as connection:
                cursor = connection.execute(
                    "INSERT INTO users(username,email,password_hash,salt,iterations,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                    (username, email, password_hash, salt, iterations, now, now),
                )
                user_id = int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise UserAuthError("用户名已被占用") from exc
        return self.get_user(user_id)

    def get_user(self, user_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(f"SELECT {PUBLIC_COLUMNS} FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            raise UserAuthError("用户不存在")
        return dict(row)

    def find_by_username(self, username: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT {PUBLIC_COLUMNS} FROM users WHERE username=? COLLATE NOCASE", (str(username or "").strip(),)
            ).fetchone()
        return dict(row) if row else None

    def list_users(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        pattern = f"%{query.strip()}%"
        with self.connect() as connection:
            rows = connection.execute(
                f"SELECT {PUBLIC_COLUMNS} FROM users WHERE username LIKE ? OR email LIKE ? ORDER BY id DESC LIMIT ?",
                (pattern, pattern, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def verify_password(self, user_id: int, password: str) -> bool:
        with self.connect() as connection:
            row = connection.execute("SELECT password_hash,salt,iterations,enabled FROM users WHERE id=?", (user_id,)).fetchone()
        if not row or not row["enabled"]:
            return False
        digest, _, _ = _hash_password(password, bytes.fromhex(row["salt"]), int(row["iterations"]))
        return hmac.compare_digest(digest, row["password_hash"])

    def login(self, username: str, password: str, ip: str = "", user_agent: str = "") -> dict[str, Any]:
        now_epoch = int(time.time())
        generic = "用户名或密码错误"
        reason = generic
        failure_message = ""
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (str(username or "").strip(),)).fetchone()
            if row and not row["enabled"]:
                reason = "用户账号已停用"
                failure_message = generic
            elif row and int(row["locked_until"]) > now_epoch:
                remaining = max(1, int(row["locked_until"]) - now_epoch)
                minutes = (remaining + 59) // 60
                reason = f"账号锁定中，约 {minutes} 分钟后解锁"
                failure_message = generic
            valid = False
            if row and not failure_message:
                digest, _, _ = _hash_password(password, bytes.fromhex(row["salt"]), int(row["iterations"]))
                valid = hmac.compare_digest(digest, row["password_hash"])
            elif not row and not failure_message:
                # 恒时占位计算，避免按响应时间枚举用户名。
                _hash_password(password, b"\x00" * 24, PBKDF2_ITERATIONS)
            if not valid and not failure_message:
                if row:
                    failures = int(row["failed_attempts"]) + 1
                    locked_until = now_epoch + LOCK_SECONDS if failures >= MAX_FAILED_ATTEMPTS else 0
                    connection.execute(
                        "UPDATE users SET failed_attempts=?,locked_until=?,updated_at=? WHERE id=?",
                        (failures, locked_until, _now_text(), row["id"]),
                    )
                    reason = "触发 15 分钟锁定" if locked_until else f"密码错误，剩余尝试 {max(0, MAX_FAILED_ATTEMPTS - failures)} 次"
                else:
                    reason = "账号不存在"
                failure_message = generic
            if failure_message:
                connection.commit()
                print(f"[user_auth] login_denied user={str(username or '').strip()!r} reason={reason}", file=sys.stderr)
            else:
                token = secrets.token_urlsafe(48)
                expires = now_epoch + SESSION_SECONDS
                connection.execute("DELETE FROM user_sessions WHERE expires_at<=?", (now_epoch,))
                connection.execute(
                    "INSERT INTO user_sessions(token_hash,user_id,created_at,expires_at,last_seen_at,ip,user_agent) VALUES (?,?,?,?,?,?,?)",
                    (_token_hash(token), row["id"], now_epoch, expires, now_epoch, str(ip)[:64], str(user_agent)[:200]),
                )
                connection.execute(
                    "UPDATE users SET failed_attempts=0,locked_until=0,last_login_at=?,updated_at=? WHERE id=?",
                    (_now_text(), _now_text(), row["id"]),
                )
        if failure_message:
            raise PermissionError(failure_message)
        return {"session_token": token, "expires_at": expires, "user": self.get_user(int(row["id"]))}

    def validate_session(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        now_epoch = int(time.time())
        with self.connect() as connection:
            row = connection.execute(
                f"""SELECT u.id,u.username,u.email,u.enabled,u.risk_accepted_version,u.risk_accepted_at,
                          u.created_at,u.updated_at,u.last_login_at,s.id session_id,s.expires_at
                   FROM user_sessions s JOIN users u ON u.id=s.user_id
                   WHERE s.token_hash=? AND s.expires_at>? AND u.enabled=1""",
                (_token_hash(token), now_epoch),
            ).fetchone()
            if not row:
                return None
            new_expires = row["expires_at"]
            # 活跃会话平滑滚动续期：剩余有效期不足一半时顺延，避免长周期使用被踢出。
            if row["expires_at"] - now_epoch < SESSION_SECONDS // 2:
                new_expires = now_epoch + SESSION_SECONDS
            connection.execute(
                "UPDATE user_sessions SET last_seen_at=?,expires_at=? WHERE id=?",
                (now_epoch, new_expires, row["session_id"]),
            )
        return dict(row)

    def logout(self, token: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM user_sessions WHERE token_hash=?", (_token_hash(token),))

    def logout_user(self, user_id: int) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))

    def list_sessions(self, user_id: int) -> list[dict[str, Any]]:
        now_epoch = int(time.time())
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id,created_at,expires_at,last_seen_at,ip,user_agent FROM user_sessions WHERE user_id=? AND expires_at>? ORDER BY last_seen_at DESC",
                (user_id, now_epoch),
            ).fetchall()
        return [dict(row) for row in rows]

    def revoke_session(self, user_id: int, session_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM user_sessions WHERE id=? AND user_id=?", (int(session_id), user_id))
        return cursor.rowcount > 0

    def change_password(self, user_id: int, new_password: str) -> None:
        policy = password_policy_error(new_password)
        if policy:
            raise UserAuthError(policy)
        password_hash, salt, iterations = _hash_password(new_password)
        with self.connect() as connection:
            connection.execute(
                "UPDATE users SET password_hash=?,salt=?,iterations=?,updated_at=? WHERE id=?",
                (password_hash, salt, iterations, _now_text(), user_id),
            )
            # 改密后所有设备重新登录。
            connection.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))

    def accept_risk(self, user_id: int, version: str = RISK_DISCLOSURE_VERSION) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute(
                "UPDATE users SET risk_accepted_version=?,risk_accepted_at=?,updated_at=? WHERE id=?",
                (str(version), _now_text(), _now_text(), user_id),
            )
        return self.get_user(user_id)

    def set_enabled(self, user_id: int, enabled: bool) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise UserAuthError("用户不存在")
            connection.execute("UPDATE users SET enabled=?,updated_at=? WHERE id=?", (1 if enabled else 0, _now_text(), user_id))
            if not enabled:
                connection.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))
        return self.get_user(user_id)

    def delete_user(self, user_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM users WHERE id=?", (user_id,))
        return cursor.rowcount > 0
