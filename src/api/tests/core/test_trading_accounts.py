"""多交易账户注册表：元数据、加密凭证与运行期接入。

口径：
- 凭证只写不回显：``list_accounts`` 只暴露 has_credentials / fingerprint；
- 凭证库加密落盘，明文 API Key 不得出现在文件字节中；
- 账户数据目录独立，持仓/台账等运行期文件按 ASTRA_DATA_DIR 隔离；
- ``runtime_overrides`` 是交易进程接入账户身份的唯一入口。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import astra_gateway.secrets  # noqa: F401 - 先导入再 patch KEY_FILE
from astra_backend import trading_accounts as TA


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # 凭证密钥库固定在沙箱（secrets.KEY_FILE 在导入期解析 ROOT）。
        self.key_file = self.root / ".astra_secret_key"
        patcher = mock.patch.dict(os.environ, {"ASTRA_DATA_DIR": str(self.root / "data")})
        patcher.start()
        self.addCleanup(patcher.stop)
        key_patcher = mock.patch("astra_gateway.secrets.KEY_FILE", self.key_file)
        key_patcher.start()
        self.addCleanup(key_patcher.stop)

    def _create(self, **kwargs):
        base = dict(name="主账户", venue="okx", environment="demo",
                    api_key="key-aaaa", secret_key="secret-aaaa", passphrase="pass-aaaa",
                    seed_data=False)
        base.update(kwargs)
        return TA.create_account(**base)


class RegistryTests(_Sandbox):
    def test_credentials_are_never_returned_in_clear(self):
        account = self._create()
        self.assertTrue(account["has_credentials"])
        self.assertNotIn("api_key", account)
        self.assertNotIn("secret_key", account)
        self.assertEqual(account["fingerprint"], TA.fingerprint("key-aaaa"))

    def test_secret_store_is_encrypted_on_disk(self):
        self._create()
        raw = TA.secrets_path().read_bytes()
        self.assertNotIn(b"secret-aaaa", raw)
        self.assertNotIn(b"key-aaaa", raw)
        self.assertEqual(TA.load_credentials(TA.list_accounts()[0]["id"])["api_key"], "key-aaaa")

    def test_metadata_registry_holds_no_secrets(self):
        self._create()
        text = TA.registry_path().read_text(encoding="utf-8")
        self.assertNotIn("secret-aaaa", text)
        self.assertNotIn("key-aaaa", text)

    def test_blank_fields_keep_existing_credentials(self):
        account = self._create()
        TA.update_account(account["id"], name="改名", api_key="", secret_key="")
        creds = TA.load_credentials(account["id"])
        self.assertEqual((creds["api_key"], creds["secret_key"]), ("key-aaaa", "secret-aaaa"))
        self.assertEqual(TA.get_account(account["id"])["name"], "改名")

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(TA.TradingAccountError):
            self._create(name="")
        with self.assertRaises(TA.TradingAccountError):
            self._create(environment="paper")
        with self.assertRaises(TA.TradingAccountError):
            self._create(api_key="", secret_key="")
        with self.assertRaises(TA.TradingAccountError):
            TA.delete_account("../escape")

    def test_delete_removes_credentials_and_keeps_data_by_default(self):
        account = self._create()
        data_dir = TA.account_data_dir(account["id"])
        data_dir.mkdir(parents=True)
        (data_dir / "position_trackers.json").write_text("{}", encoding="utf-8")
        self.assertTrue(TA.delete_account(account["id"]))
        self.assertEqual(TA.load_credentials(account["id"])["api_key"], "")
        self.assertTrue(data_dir.exists(), "默认只删账户，历史数据保留")
        self.assertTrue(TA.delete_account(account["id"]) is False)

    def test_delete_with_remove_data(self):
        account = self._create()
        data_dir = TA.account_data_dir(account["id"])
        data_dir.mkdir(parents=True)
        TA.delete_account(account["id"], remove_data=True)
        self.assertFalse(data_dir.exists())

    def test_corrupt_secret_store_never_overwritten_on_update(self):
        account = self._create()
        TA.secrets_path().write_bytes(b"not-a-fernet-token")
        with self.assertRaises(TA.TradingAccountError):
            TA.update_account(account["id"], api_key="key-bbbb")


class RuntimeTests(_Sandbox):
    def test_runtime_overrides_shape(self):
        account = self._create(venue="okx", environment="live")
        over = TA.runtime_overrides(account["id"])
        self.assertEqual(over["account_id"], account["id"])
        self.assertEqual((over["venue"], over["mode"]), ("okx", "live"))
        self.assertEqual(over["api_key"], "key-aaaa")

    def test_runtime_overrides_none_without_credentials(self):
        account = self._create()
        TA._clear_credentials(account["id"])
        self.assertIsNone(TA.runtime_overrides(account["id"]))
        self.assertIsNone(TA.runtime_overrides("missing"))

    def test_seed_copies_account_level_config_once(self):
        source = Path(os.environ["ASTRA_DATA_DIR"])
        source.mkdir(parents=True)
        (source / "instrument_pool.json").write_text(json.dumps({"instruments": ["BTC-USDT-SWAP"]}), encoding="utf-8")
        account = self._create(seed_data=True)
        target = TA.account_data_dir(account["id"]) / "instrument_pool.json"
        self.assertTrue(target.exists())
        target.write_text("{}", encoding="utf-8")
        TA.seed_account_data_dir(account["id"])
        self.assertEqual(target.read_text(encoding="utf-8"), "{}", "已存在时不覆盖账户自己的配置")


class SnapshotRouteTests(_Sandbox):
    """按账户读取余额/持仓/挂单：只读、独立取数、失败不伪造 0 值。"""

    def _call(self, account_id, session="tok"):
        from astra_backend.routers import trading_accounts as R
        with mock.patch.object(R, "require_admin_header", return_value={"id": 1}):
            return R.admin_trading_account_snapshot(account_id, x_astra_session=session)

    def test_requires_session(self):
        from astra_backend.routers import trading_accounts as R
        account = self._create()
        with self.assertRaises(Exception):
            R.admin_trading_account_snapshot(account["id"], x_astra_session=None)

    def test_missing_account_is_404(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            self._call("acc_missing")
        self.assertEqual(ctx.exception.status_code, 404)

    def test_not_ready_without_credentials_has_no_zero_balances(self):
        account = self._create()
        TA._clear_credentials(account["id"])
        out = self._call(account["id"])
        self.assertFalse(out["ready"])
        self.assertIsNone(out["balances"])
        self.assertIn("凭证", out["error"])

    def test_each_section_uses_the_selected_account_identity(self):
        account = self._create(venue="okx", environment="live")
        seen = {}

        def fake_balances(env):
            seen["env"] = env
            return [{"details": [{"ccy": "USDT", "eq": "12"}]}]

        def fake_positions(env):
            seen["positions"] = env.account_id
            return [{"instId": "BTC-USDT-SWAP"}]

        def fake_orders(env):
            raise RuntimeError("network down")

        before = dict(os.environ)
        from scripts import okx_rest
        with mock.patch.object(okx_rest, "balances", fake_balances), \
             mock.patch.object(okx_rest, "positions", fake_positions), \
             mock.patch.object(okx_rest, "pending_orders", fake_orders):
            out = self._call(account["id"])
        self.assertEqual(seen["env"].account_id, account["id"])
        self.assertEqual(seen["env"].mode, "live")
        self.assertEqual(seen["env"].venue, "okx")
        self.assertEqual(seen["env"].api_key, "key-aaaa")
        self.assertEqual(seen["positions"], account["id"])
        self.assertEqual(out["balances"][0]["details"][0]["eq"], "12")
        self.assertIsNone(out["pending_orders"])
        self.assertIn("pending_orders", out["errors"])
        self.assertNotIn("balances", out["errors"])
        self.assertEqual(dict(os.environ), before, "查询不得改动全局身份")


if __name__ == "__main__":
    unittest.main()
