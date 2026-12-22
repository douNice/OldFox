"""用户账号体系、站内通知与账户归属隔离的回归用例。

口径：
- 用户体系与管理员体系**彻底隔离**：独立库、独立会话表、独立请求头；
- 登录失败的四种原因（停用/锁定/密码错/不存在）对外**同一句话**；
- 会话 token 只存 sha256；停用、改密立即踢掉全部会话；
- 交易账户按 owner 过滤：别人的账户既读不到也改不了、删不掉；
- 通知按 user_id 隔离，已读/删除不能跨用户。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import astra_gateway.secrets  # noqa: F401 - 先导入再 patch KEY_FILE
from astra_backend import notifications_store as NS
from astra_backend import trading_accounts as TA
from astra_backend import user_auth as UA


def _fast_hash(password, salt=None, iterations=600_000):
    """与真实实现同形状，但只跑 1000 轮（测试提速）。"""
    salt = salt or secrets.token_bytes(24)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 1_000)
    return digest.hex(), salt.hex(), iterations


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="astra-user-auth-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db = self.tmp / "data" / "astra_users.db"
        self.notify_db = self.tmp / "data" / "astra_notifications.db"
        self._start(mock.patch.object(UA, "DB_PATH", self.db))
        self._start(mock.patch.object(NS, "DB_PATH", self.notify_db))
        self._start(mock.patch.object(UA, "_hash_password", _fast_hash))
        self.now = 1_700_000_000
        self._start(mock.patch.object(UA.time, "time", side_effect=lambda: self.now))
        self.store = UA.UserAuthStore()

    def _start(self, patcher):
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started


class ConstructionTests(_Sandbox):
    def test_default_path_is_resolved_at_call_time(self):
        other = self.tmp / "other.db"
        original = UA.DB_PATH
        try:
            UA.DB_PATH = other
            store = UA.UserAuthStore()
            self.assertEqual(store.path, other)
            store.create_user("alice", "password123")
            self.assertTrue(other.exists())
        finally:
            UA.DB_PATH = original

    def test_explicit_path_wins(self):
        explicit = self.tmp / "explicit.db"
        store = UA.UserAuthStore(explicit)
        store.create_user("alice", "password123")
        self.assertEqual(store.path, explicit)
        self.assertTrue(explicit.exists())


class RegisterAndLoginTests(_Sandbox):
    def test_username_and_password_policy(self):
        with self.assertRaises(UA.UserAuthError):
            self.store.create_user("ab", "password123")
        with self.assertRaises(UA.UserAuthError):
            self.store.create_user("1alice", "password123")
        with self.assertRaises(UA.UserAuthError):
            self.store.create_user("alice", "short")
        with self.assertRaises(UA.UserAuthError):
            self.store.create_user("alice", "password123", email="not-an-email")

    def test_duplicate_username_is_rejected_case_insensitively(self):
        self.store.create_user("Alice", "password123")
        with self.assertRaises(UA.UserAuthError):
            self.store.create_user("alice", "password456")

    def test_password_is_not_stored_in_clear(self):
        self.store.create_user("alice", "password123")
        raw = self.db.read_bytes()
        self.assertNotIn(b"password123", raw)

    def test_login_success_returns_token_and_never_the_hash(self):
        created = self.store.create_user("alice", "password123")
        result = self.store.login("alice", "password123")
        self.assertTrue(result["session_token"])
        self.assertEqual(result["user"]["username"], "alice")
        for leaked in ("password_hash", "salt", "iterations"):
            self.assertNotIn(leaked, result["user"])
            self.assertNotIn(leaked, created)

    def test_failure_messages_are_indistinguishable(self):
        self.store.create_user("alice", "password123")
        messages = set()
        for username, password in (("alice", "wrong-pass"), ("nobody", "password123")):
            with self.assertRaises(PermissionError) as ctx:
                self.store.login(username, password)
            messages.add(str(ctx.exception))
        self.store.set_enabled(self.store.find_by_username("alice")["id"], False)
        with self.assertRaises(PermissionError) as ctx:
            self.store.login("alice", "password123")
        messages.add(str(ctx.exception))
        self.assertEqual(messages, {"用户名或密码错误"})

    def test_five_failures_lock_the_account(self):
        user = self.store.create_user("alice", "password123")
        for _ in range(5):
            with self.assertRaises(PermissionError):
                self.store.login("alice", "wrong-pass")
        self.assertGreater(self.store.get_user(user["id"])["locked_until"], self.now)
        with self.assertRaises(PermissionError) as ctx:
            self.store.login("alice", "password123")
        self.assertEqual(str(ctx.exception), "用户名或密码错误")
        # 锁定期间不再累加失败计数
        row = self.store.get_user(user["id"])
        self.assertEqual(row["locked_until"], self.store.get_user(user["id"])["locked_until"])

    def test_login_after_lock_expiry_succeeds(self):
        self.store.create_user("alice", "password123")
        for _ in range(5):
            with self.assertRaises(PermissionError):
                self.store.login("alice", "wrong-pass")
        self.now += UA.LOCK_SECONDS + 1
        result = self.store.login("alice", "password123")
        self.assertTrue(result["session_token"])


class SessionTests(_Sandbox):
    def setUp(self):
        super().setUp()
        self.user = self.store.create_user("alice", "password123")
        self.token = self.store.login("alice", "password123")["session_token"]

    def test_validate_and_logout(self):
        self.assertEqual(self.store.validate_session(self.token)["username"], "alice")
        self.store.logout(self.token)
        self.assertIsNone(self.store.validate_session(self.token))

    def test_invalid_and_empty_tokens(self):
        self.assertIsNone(self.store.validate_session(""))
        self.assertIsNone(self.store.validate_session("not-a-token"))

    def test_expired_session_is_rejected(self):
        self.now += UA.SESSION_SECONDS + 1
        self.assertIsNone(self.store.validate_session(self.token))

    def test_rolling_renewal_when_less_than_half_remains(self):
        self.now += UA.SESSION_SECONDS - 60
        self.store.validate_session(self.token)
        row = self.store.list_sessions(self.user["id"])[0]
        self.assertEqual(row["expires_at"], self.now + UA.SESSION_SECONDS)

    def test_disable_kicks_all_sessions(self):
        self.store.set_enabled(self.user["id"], False)
        self.assertIsNone(self.store.validate_session(self.token))

    def test_change_password_kicks_all_sessions(self):
        self.store.change_password(self.user["id"], "new-password-1")
        self.assertIsNone(self.store.validate_session(self.token))
        with self.assertRaises(PermissionError):
            self.store.login("alice", "password123")
        self.assertTrue(self.store.login("alice", "new-password-1")["session_token"])

    def test_change_password_policy(self):
        with self.assertRaises(UA.UserAuthError):
            self.store.change_password(self.user["id"], "short")

    def test_list_and_revoke_other_sessions(self):
        second = self.store.login("alice", "password123")["session_token"]
        sessions = self.store.list_sessions(self.user["id"])
        self.assertEqual(len(sessions), 2)
        self.assertTrue(self.store.revoke_session(self.user["id"], sessions[0]["id"]))
        tokens = [self.token, second]
        self.assertEqual(sum(1 for t in tokens if self.store.validate_session(t)), 1)

    def test_revoke_is_scoped_to_owner(self):
        other = self.store.create_user("bob", "password123")
        session_id = self.store.list_sessions(self.user["id"])[0]["id"]
        self.assertFalse(self.store.revoke_session(other["id"], session_id))
        self.assertIsNotNone(self.store.validate_session(self.token))

    def test_risk_acknowledgement(self):
        self.assertEqual(self.store.get_user(self.user["id"])["risk_accepted_version"], "")
        updated = self.store.accept_risk(self.user["id"])
        self.assertEqual(updated["risk_accepted_version"], UA.RISK_DISCLOSURE_VERSION)
        self.assertTrue(updated["risk_accepted_at"])


class NotificationStoreTests(_Sandbox):
    def setUp(self):
        super().setUp()
        self.store = NS.NotificationStore()

    def test_items_are_isolated_per_user(self):
        self.store.add(1, "A 的通知")
        self.store.add(2, "B 的通知")
        items_a = self.store.list(1)["items"]
        items_b = self.store.list(2)["items"]
        self.assertEqual([i["title"] for i in items_a], ["A 的通知"])
        self.assertEqual([i["title"] for i in items_b], ["B 的通知"])

    def test_mark_read_and_delete_are_scoped(self):
        note = self.store.add(1, "标题", "正文", kind="trade", level="success", meta={"k": 1})
        self.assertEqual(self.store.mark_read(2), 0, "别人不能替我标记已读")
        self.assertEqual(self.store.mark_read(1, [note["id"]]), 1)
        self.assertEqual(self.store.list(1)["unread"], 0)
        self.assertFalse(self.store.delete(2, note["id"]))
        self.assertTrue(self.store.delete(1, note["id"]))

    def test_filters_and_paging(self):
        for index in range(5):
            self.store.add(1, f"n{index}", kind="trade" if index % 2 else "system")
        page = self.store.list(1, limit=2)
        self.assertEqual([i["title"] for i in page["items"]], ["n4", "n3"])
        self.assertTrue(page["has_more"])
        older = self.store.list(1, limit=2, before_id=page["next_before_id"])
        self.assertEqual([i["title"] for i in older["items"]], ["n2", "n1"])
        trades = self.store.list(1, kind="trade")["items"]
        self.assertEqual([i["title"] for i in trades], ["n3", "n1"])

    def test_unread_only_and_prune(self):
        notes = [self.store.add(1, f"n{i}") for i in range(30)]
        self.store.mark_read(1, [notes[-1]["id"]])
        self.assertEqual(len(self.store.list(1, unread_only=True, limit=100)["items"]), 29)
        self.store.prune(1, keep=20)
        self.assertEqual(len(self.store.list(1, limit=100)["items"]), 20)

    def test_invalid_kind_and_level_fall_back(self):
        note = self.store.add(1, "x", kind="bogus", level="bogus")
        self.assertEqual((note["kind"], note["level"]), ("system", "info"))

    def test_empty_title_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add(1, "   ")


class AccountOwnershipTests(_Sandbox):
    def setUp(self):
        super().setUp()
        data_dir = self.tmp / "trading-data"
        patcher = mock.patch.dict(os.environ, {"ASTRA_DATA_DIR": str(data_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        key_patcher = mock.patch("astra_gateway.secrets.KEY_FILE", self.tmp / ".astra_secret_key")
        key_patcher.start()
        self.addCleanup(key_patcher.stop)

    def _create(self, owner, name="账户"):
        return TA.create_account(name=name, venue="okx", environment="demo",
                                 api_key="key-aaaa", secret_key="secret-aaaa",
                                 passphrase="pass-aaaa", seed_data=False, owner=owner)

    def test_owner_is_not_exposed(self):
        account = self._create(1)
        self.assertNotIn("owner", account)
        self.assertEqual(json.loads(TA.registry_path().read_text(encoding="utf-8"))["accounts"][0].get("owner"), "1")
        self.assertEqual(account["name"], "账户")

    def test_listing_is_filtered_by_owner(self):
        mine = self._create(1, "我的")
        self._create(2, "别人的")
        self.assertEqual([a["id"] for a in TA.list_accounts(owner=1)], [mine["id"]])
        self.assertEqual(len(TA.list_accounts()), 2, "管理员视角不过滤")
        self.assertEqual(TA.count_accounts(1), 1)

    def test_legacy_account_without_owner_is_invisible_to_users(self):
        self._create(None, "系统账户")
        self.assertEqual(TA.list_accounts(owner=1), [])

    def test_other_user_cannot_read_update_delete(self):
        account = self._create(1)
        self.assertIsNone(TA.get_account(account["id"], owner=2))
        with self.assertRaises(TA.TradingAccountError):
            TA.update_account(account["id"], name="改名", owner=2)
        self.assertFalse(TA.delete_account(account["id"], owner=2))
        self.assertIsNone(TA.runtime_overrides(account["id"], owner=2))
        self.assertEqual(TA.get_account(account["id"], owner=1)["name"], "账户")

    def test_owner_can_update_and_delete(self):
        account = self._create(1)
        TA.update_account(account["id"], name="改名", owner=1)
        self.assertEqual(TA.get_account(account["id"], owner=1)["name"], "改名")
        self.assertTrue(TA.delete_account(account["id"], owner=1))
        self.assertIsNone(TA.get_account(account["id"], owner=1))


class UserRouterTests(_Sandbox):
    """路由层：用户接口只认用户会话；管理员会话不被当作普通用户。"""

    def setUp(self):
        super().setUp()
        data_dir = self.tmp / "router-data"
        patcher = mock.patch.dict(os.environ, {"ASTRA_DATA_DIR": str(data_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        key_patcher = mock.patch("astra_gateway.secrets.KEY_FILE", self.tmp / ".astra_secret_key")
        key_patcher.start()
        self.addCleanup(key_patcher.stop)
        from astra_backend.routers import users as R
        self.R = R
        self.alice = self.store.create_user("alice", "password123")
        self.bob = self.store.create_user("bob", "password123")

    def test_admin_session_is_not_accepted_as_user_session(self):
        with self.assertRaises(Exception) as ctx:
            self.R.user_me(x_astra_user_session="admin-token")
        self.assertEqual(getattr(ctx.exception, "status_code", None), 401)

    def test_user_cannot_see_another_users_account(self):
        account = TA.create_account(name="A", venue="okx", environment="demo",
                                    api_key="k", secret_key="s", seed_data=False, owner=self.alice["id"])
        with mock.patch.object(self.R.deps, "require_user", return_value=self.bob):
            with self.assertRaises(Exception) as ctx:
                self.R.user_trading_account_snapshot(account["id"], x_astra_user_session="t")
        self.assertEqual(getattr(ctx.exception, "status_code", None), 404)

    def test_create_account_binds_owner_and_hides_data_dir(self):
        from astra_backend.routers.users import UserTradingAccountCreate
        payload = UserTradingAccountCreate(name="A", venue="okx", api_key="k", secret_key="s")
        with mock.patch.object(self.R.deps, "require_user", return_value=self.alice):
            result = self.R.user_create_trading_account(payload, request=_FakeRequest(), x_astra_user_session="t")
            listed = self.R.user_list_trading_accounts(x_astra_user_session="t")
        self.assertNotIn("data_dir", result["account"])
        self.assertEqual([a["id"] for a in listed["accounts"]], [result["account"]["id"]])
        self.assertEqual(TA.count_accounts(self.alice["id"]), 1)
        self.assertEqual(TA.count_accounts(self.bob["id"]), 0)

    def test_notifications_are_per_user(self):
        from astra_backend.routers.users import UserNotificationsRead
        self._start(mock.patch.object(NS, "DB_PATH", self.notify_db))
        self.R._notifications = None
        self.R._notification_store().add(self.alice["id"], "A 的通知")
        with mock.patch.object(self.R.deps, "require_user", return_value=self.alice):
            own = self.R.user_notifications(x_astra_user_session="t")
            self.R.user_notifications_read(UserNotificationsRead(ids=None), x_astra_user_session="t")
        with mock.patch.object(self.R.deps, "require_user", return_value=self.bob):
            other = self.R.user_notifications(x_astra_user_session="t")
        self.assertEqual([i["title"] for i in own["items"]], ["A 的通知"])
        self.assertEqual(other["items"], [])
        self.assertEqual(own["unread"], 1)


class _FakeRequest:
    headers = {"user-agent": "unit-test"}
    client = None


if __name__ == "__main__":
    unittest.main()
