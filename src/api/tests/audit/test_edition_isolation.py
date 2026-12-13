"""Standalone single-edition isolation and SEO leak tests (gate edition)."""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

from astra_backend.editions import get_edition
from astra_backend.exchanges.registry import registered_venues
from astra_backend.routers import dashboard as dash_router
from astra_backend.routers import system as sys_router


class StandaloneEditionIsolationTests(unittest.TestCase):
    def _call_admin_about(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "gateway.db"
            with (
                mock.patch.object(sys_router, "require_admin_header"),
                mock.patch.object(sys_router, "refresh_settings"),
                mock.patch.object(sys_router, "read_pid", return_value=None),
                mock.patch.object(sys_router, "process_running", return_value=False),
                mock.patch.object(sys_router, "GATEWAY_DB_PATH", db_path),
                mock.patch.object(sys_router, "app_attr", side_effect=lambda name, default=None: default),
            ):
                return sys_router.admin_about(x_astra_admin_token="test", x_astra_session=None)

    def test_edition_isolation_across_api_and_seo(self):
        env_vars = {
            "ASTRA_EDITION": 'gate',
            "ASTRA_STRICT_PROMO_MODE": "0",
            "ASTRA_SITE_URL": "",
            "ASTRA_REPO_URL": "",
        }
        with mock.patch.dict(os.environ, env_vars):
            ed = get_edition()
            self.assertEqual(ed.venue, 'gate')
            self.assertEqual(registered_venues(), ['gate'])

            payload = sys_router.system_edition()
            self.assertEqual(payload["venue"], 'gate')
            self.assertEqual(payload["btc_symbol"], 'BTC_USDT')
            self.assertEqual(payload["symbol_suffix"], '_USDT')
            self.assertEqual(payload["site_url"], 'https://gate.astraquant.top')
            self.assertEqual(payload["repo_url"], 'https://github.com/laomobiji/OldFox')
            self.assertEqual(payload["sibling_editions"], [])
            for removed in ("tradeskill_url", "docs_guide_url", "rebates_url"):
                self.assertNotIn(removed, payload)

            with mock.patch.dict(os.environ, {"ASTRA_SHOWCASE_SIBLINGS": "1"}):
                showcase_payload = sys_router.system_edition()
                self.assertEqual(len(showcase_payload["sibling_editions"]), 3)
                self.assertTrue(
                    any(item["venue"] == 'gate' and item["current"] for item in showcase_payload["sibling_editions"])
                )

            with mock.patch.object(sys_router, "refresh_settings"):
                refs = sys_router.referral_channels()
            channels = refs.get("channels", [])
            self.assertEqual(len(channels), 1)
            self.assertEqual(channels[0]["key"], 'gate')
            self.assertEqual(channels[0]["code"], 'LAOMOBIJ')
            self.assertEqual(refs.get("partner_channels", []), [])

            about = self._call_admin_about()
            self.assertEqual(about["product"]["edition"], 'gate')
            self.assertIn('gate', about["channels"])
            for term in ('okx', 'binance'):
                self.assertNotIn(term, about["repository"]["url"].lower())
                self.assertNotIn(term, about["channels"])

            robots = asyncio.run(dash_router.robots_txt()).body.decode("utf-8")
            self.assertIn('https://gate.astraquant.top/sitemap.xml', robots)

            sitemap = asyncio.run(dash_router.sitemap_xml()).body.decode("utf-8")
            self.assertIn('https://gate.astraquant.top/', sitemap)

            llms = asyncio.run(dash_router.llms_txt()).body.decode("utf-8")
            self.assertIn('https://gate.astraquant.top/', llms)
            for term in ('okx', 'binance'):
                self.assertNotIn(term, llms.lower())

            self.assertTrue(ed.is_valid_symbol('BTC_USDT'))
            for bad_sym in ('BTC-USDT', 'BTC_USDT_PERP', 'USDT', 'BTCUSDT'):
                self.assertFalse(ed.is_valid_symbol(bad_sym))
                with self.assertRaises(HTTPException) as ctx:
                    dash_router.market_candles(bad_sym)
                self.assertEqual(ctx.exception.status_code, 400)

    def test_strict_promo_mode_strips_referrals_and_channels(self):
        with mock.patch.dict(os.environ, {"ASTRA_EDITION": 'gate', "ASTRA_STRICT_PROMO_MODE": "1", "ASTRA_SHOWCASE_SIBLINGS": "1"}):
            payload = sys_router.system_edition()
            self.assertTrue(payload["strict_promo_mode"])
            self.assertEqual(payload["sibling_editions"], [])
            self.assertNotIn("rebates_url", payload)
            with mock.patch.object(sys_router, "refresh_settings"):
                refs = sys_router.referral_channels()
            self.assertEqual(refs.get("channels", []), [])
            self.assertEqual(refs.get("partner_channels", []), [])
            about = self._call_admin_about()
            self.assertEqual(about["channels"], {})

    def test_dashboard_cache_not_ready_and_payload_labels_match_edition(self):
        import datetime as _dt
        from astra_backend import dashboard_cache as dc
        from astra_backend.dashboard_payload.market import _load_multi_venue_portfolio
        from astra_backend.dashboard_payload.order_view import collect_pending_order_rows
        from astra_backend.dashboard_payload.position_view import collect_position_rows
        from astra_backend.portfolio_aggregator import aggregate_venue_accounts
        from scripts import okx_rest

        tz_bj = _dt.timezone(_dt.timedelta(hours=8))
        with mock.patch.dict(os.environ, {"ASTRA_EDITION": 'gate', "ASTRA_TRADING_ENV": 'demo'}):
            msg = dc._not_ready_text()
            self.assertIn('Gate', msg)
            for term in ('okx', 'binance'):
                self.assertNotIn(term, msg.lower())

            with mock.patch.object(dc, "CACHE_DATA", None),                  mock.patch.object(dc, "LAST_CACHE_TIME", 0),                  mock.patch.object(dc, "_is_meaningful_dashboard_snapshot", return_value=False),                  mock.patch.object(dc.okx_rest, "balances", side_effect=okx_rest.OKXNotConfigured("no key")),                  mock.patch.object(dc.okx_rest, "positions", side_effect=okx_rest.OKXNotConfigured("no key")),                  mock.patch.object(dc.okx_rest, "pending_orders", side_effect=okx_rest.OKXNotConfigured("no key")):
                dc.update_cache_cycle()
                health = dc.CACHE_DATA["data_health"]
                self.assertEqual(health["status"], "NOT_READY")
                self.assertEqual(health["message"], msg)
                for err in health["errors"]:
                    self.assertIn('Gate', err)
                    for term in ('okx', 'binance'):
                        self.assertNotIn(term, err.lower())

            pos_rows = []
            collect_position_rows(
                [{"instId": 'BTC_USDT', "pos": "1", "avgPx": "100", "markPx": "105", "upl": "5"}],
                pos_rows,
                {},
                load_instruments=lambda: [{"instId": 'BTC_USDT', "ctVal": 1.0}],
            )
            self.assertEqual(pos_rows[0]["venue"], 'gate')
            self.assertEqual(pos_rows[0]["name"], "BTC")

            ord_rows = []
            collect_pending_order_rows(
                [{"instId": 'BTC_USDT', "ordId": "1", "side": "buy", "posSide": "long", "px": "100", "sz": "1"}],
                ord_rows,
                tz_beijing=tz_bj,
                datetime=_dt,
            )
            self.assertEqual(ord_rows[0]["venue"], 'gate')
            self.assertEqual(ord_rows[0]["name"], "BTC")

            agg = aggregate_venue_accounts(
                {'gate': {"status": "ready", "equity": 100.0, "available": 80.0}},
                'demo',
            )
            self.assertEqual(agg["reporting_venues"], ['gate'])

            with mock.patch("scripts.okx_runtime.current_environment", return_value=mock.Mock(mode='demo')):
                mv = _load_multi_venue_portfolio(100.0, 80.0, [], [])
            self.assertEqual(mv["reporting_venues"], ['gate'])

    def test_prompt_schema_and_decision_alias_localization(self):
        from scripts import ai_brain_trader as abt
        from scripts.brain.cycle_parts import normalize_position_management
        from scripts.brain.decisions import assemble_decision_cache
        from scripts.trader.cycle_snapshot import venue_position_span

        okx_btc = "-".join(("BTC", "USDT", "SWAP"))
        okx_eth = "-".join(("ETH", "USDT", "SWAP"))
        native_btc = 'BTC_USDT'
        native_eth = 'ETH_USDT'
        native_sol = 'SOL_USDT'

        with mock.patch.dict(os.environ, {"ASTRA_EDITION": 'gate'}):
            sys_prompt = abt.get_effective_system_prompt()
            self.assertIn(native_btc, sys_prompt)
            self.assertNotIn(okx_btc, sys_prompt)

            with tempfile.TemporaryDirectory() as tmp:
                pkgs = [
                    {"instId": native_btc, "name": "BTC", "price": 100.0, "data_quality": "valid"},
                    {"instId": native_eth, "name": "ETH", "price": 10.0, "data_quality": "valid"},
                    {"instId": native_sol, "name": "SOL", "price": 5.0, "data_quality": "valid"},
                ]
                cache = assemble_decision_cache(
                    pkgs,
                    {
                        native_btc: {"action": "WAIT", "confidence": 75, "summary_reason": "native key"},
                        okx_eth: {"action": "WAIT", "confidence": 65, "summary_reason": "okx alias key"},
                    },
                    set(),
                    {},
                    "2026-12-02 20:00:00",
                    "macro",
                    data_dir=tmp,
                    max_leverage=5.0,
                    min_leverage=2.0,
                    safe_float=lambda v, d=0.0: float(v or d),
                    get_system_version_tag=lambda: "v9",
                    validate=lambda p, d, a, s: ("WAIT", "", 0.0),
                )
                self.assertEqual(cache[native_btc]["decision"]["decision_source"], "model")
                self.assertEqual(cache[native_btc]["decision"]["summary_reason"], "native key")
                self.assertEqual(cache[native_eth]["decision"]["decision_source"], "model")
                self.assertEqual(cache[native_eth]["decision"]["summary_reason"], "okx alias key")
                self.assertEqual(cache[native_sol]["decision"]["decision_source"], "omitted")

            pos_mgmt = normalize_position_management(
                [
                    {"instId": native_btc, "action": "HOLD", "confidence": 80, "reason": "ok"},
                    {"instId": okx_eth, "action": "UPDATE_SL", "suggested_sl_price": 9.5, "confidence": 85, "reason": "alias"},
                    {"instId": "-".join(("DOGE", "USDT", "SWAP")), "action": "CLOSE_MARKET", "confidence": 90, "reason": "unknown"},
                ],
                {native_btc, native_eth},
                safe_float=lambda v, d=0.0: float(v or d),
            )
            by_id = {row["instId"]: row for row in pos_mgmt}
            self.assertEqual(set(by_id), {native_btc, native_eth})
            self.assertEqual(by_id[native_btc]["reason"], "ok")
            self.assertEqual(by_id[native_eth]["action"], "UPDATE_SL")
            self.assertEqual(by_id[native_eth]["suggested_sl_price"], 9.5)

            span = venue_position_span(okx_count=1, okx_long=1, okx_short=0, max_positions=6)
            self.assertIn("｜" + 'gate' + " 1", span)
            self.assertNotIn("okx", span.lower())


if __name__ == "__main__":
    unittest.main()
