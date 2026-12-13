"""开箱向导的初始本金基线（2026-11-17 / 2026-12 改为自动识别）。

## 守什么

`/api/v1/system/setup/apply` 原先只写 OKX / LLM / 风控 env，**从不碰本金基线**，
于是全新安装永远落回 `DEFAULT_CAPITAL = 10_000`，用户看到的累计盈亏/ROI
只是“当前权益减默认 10,000”，并非真实投入。

本文件钉住：

1. `SystemSetupRequest.initial_capital` 可选且必须 > 0；
2. 只有显式传入时才调用 `update_initial_capital`（留空不覆盖现有值）；
3. 向导前端不再手填，改为调用 `setup/capital-preview` 自动识别账户权益；
4. 中英文案都包含基线说明，且引导步骤提到它。
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from pydantic import ValidationError

from astra_backend.routers import system as A
from astra_backend.schemas import SystemSetupRequest, VenueTestConnectionRequest

BACKEND = Path(__file__).resolve().parents[2]
ROOT = BACKEND.parent.parent
MODAL = ROOT / "src" / "web" / "src" / "components" / "dashboard" / "QuickSetupModal.vue"
ZH = ROOT / "src" / "web" / "src" / "locales" / "zh" / "dash" / "firstRun.ts"
EN = ROOT / "src" / "web" / "src" / "locales" / "en" / "dash" / "firstRun.ts"


class SetupApplyBaselineTest(unittest.TestCase):
    def _apply(self, **overrides):
        payload = SystemSetupRequest(llm_model="", **overrides)
        with mock.patch.object(A, "admin_auth") as auth, \
                mock.patch.object(A, "update_env"), \
                mock.patch.object(A, "refresh_settings"), \
                mock.patch.object(A, "audit_record"), \
                mock.patch.object(A, "update_initial_capital") as update:
            auth.has_users.return_value = False
            result = A.system_setup_apply(payload)
        return result, update

    def test_explicit_capital_is_written_once(self):
        result, update = self._apply(initial_capital=4915.89)
        self.assertTrue(result["ok"])
        update.assert_called_once_with(4915.89)

    def test_blank_capital_keeps_the_existing_baseline(self):
        result, update = self._apply()
        self.assertTrue(result["ok"])
        update.assert_not_called()

    def test_zero_or_negative_capital_is_rejected_before_any_write(self):
        for bad in (0, -1, -0.01):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    SystemSetupRequest(initial_capital=bad)


class CapitalPreviewTest(unittest.TestCase):
    """向导第 3 步的自动识别接口：只读权益，未配置/鉴权失败时明确返回未识别。"""

    def _preview(self, equity=4915.89, **payload_kwargs):
        payload = VenueTestConnectionRequest(**payload_kwargs)
        with mock.patch.object(A, "admin_auth") as auth, \
                mock.patch("astra_backend.exchanges.diagnostics.detect_account_equity",
                           return_value=equity) as detect:
            auth.has_users.return_value = False
            result = A.system_setup_capital_preview(payload)
        return result, detect

    def test_preview_returns_detected_equity(self):
        result, detect = self._preview(venue="gate", environment="live",
                                       api_key="k", secret_key="s")
        self.assertTrue(result["ok"])
        self.assertEqual(result["equity_usdt"], 4915.89)
        detect.assert_called_once()

    def test_preview_without_credentials_skips_network(self):
        result, detect = self._preview(venue="gate", environment="live")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["equity_usdt"])
        detect.assert_not_called()

    def test_preview_requires_admin_once_users_exist(self):
        payload = VenueTestConnectionRequest(venue="gate", environment="live",
                                             api_key="k", secret_key="s")
        with mock.patch.object(A, "admin_auth") as auth, \
                mock.patch.object(A, "require_admin_header") as require, \
                mock.patch("astra_backend.exchanges.diagnostics.detect_account_equity",
                           return_value=1.0):
            auth.has_users.return_value = True
            A.system_setup_capital_preview(payload)
        require.assert_called_once()


class WizardWiringTest(unittest.TestCase):
    def test_modal_auto_detects_capital_instead_of_manual_input(self):
        src = MODAL.read_text(encoding="utf-8")
        self.assertIn("/api/v1/system/setup/capital-preview", src)
        self.assertIn("initial_capital: detectedCapital.value ?? undefined", src)

    def test_locales_expose_the_auto_detect_copy(self):
        for path in (ZH, EN):
            src = path.read_text(encoding="utf-8")
            for key in ("capitalBaseline:", "capitalBaselineHint:",
                        "capitalDetecting:", "capitalDetectFailed:"):
                self.assertIn(key, src, f"{path.name} 缺少 {key}")

    def test_first_run_steps_mention_the_baseline(self):
        zh = ZH.read_text(encoding="utf-8")
        en = EN.read_text(encoding="utf-8")
        self.assertIn("初始本金基线", zh)
        self.assertIn("initial capital baseline", en)


class SchemaAndRouterWiringTest(unittest.TestCase):
    def test_request_schema_has_optional_positive_capital(self):
        field = SystemSetupRequest.model_fields["initial_capital"]
        self.assertIsNone(field.default, "默认必须是 None（留空不覆盖）")

    def test_router_calls_the_baseline_writer(self):
        src = (BACKEND / "astra_backend" / "routers" / "system.py").read_text(encoding="utf-8")
        self.assertIn("update_initial_capital(float(payload.initial_capital))", src)


if __name__ == "__main__":
    unittest.main()
