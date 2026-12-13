"""聪明钱单源采集（factors/smart_money.py）收口 —— Gate 专版。

取数源只有**一个**：Gate V4 公共合约统计
`GET /futures/usdt/contract_stats?contract=<CCY>_USDT&interval=5m`
（`scripts/venues/gate_public.py` 封装），不存在任何备源链。

本模块的**全部价值**在模块 docstring 的那条：

> 数据源不可用、或该合约没有 `lsr_account` 时返回 `None`，保留**显式缺失语义，
> 绝不伪造虚假中性信号**。

这条不是修辞 —— 下游 `brain/packages.py` 的 `smart_money.available` 就是据此判断的，
而提示词里对"数据源缺失"与"多空均衡"给出的是**完全不同**的指令
（前者明写"本项不构成任何方向的证据，禁止臆测填充"）。

第二条钉的是 taker 口径：Gate 给的是**合约张数**，必须乘以「USD 面值」
（`open_interest_usd / open_interest` 反推）才是 `netNotionalUsdt`；
反推不出来就显式留 `"--"`，**不许**拿张数冒充美元、也不许拿 `lsr_taker` 顶替账户比。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent.parent
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from scripts.factors import smart_money as sm  # noqa: E402

_OKX_HINTS = ("okx", "rubik")


class _Resp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _stat(**over):
    """一条 Gate `contract_stats` 原始行：面值 = 50000/1000 = 50 U/张。"""
    row = {
        "time": 1789138000,
        "lsr_account": 1.63,
        "lsr_taker": 1.12,
        "open_interest": 1000,
        "open_interest_usd": 50000,
        "long_taker_size": 300,
        "short_taker_size": 100,
        "mark_price": 50000,
    }
    row.update(over)
    return row


class _HttpMixin:
    def setUp(self):
        self.urls: list[str] = []
        sm._reset_cache_for_tests()

    def _opener(self, routes):
        def opener(req, timeout=None):
            url = req.full_url
            self.urls.append(url)
            for key, value in routes.items():
                if key in url:
                    if isinstance(value, Exception):
                        raise value
                    return _Resp(value)
            raise AssertionError(f"未路由的 URL: {url}")
        return opener

    def _run(self, routes, ccy="BTC", **kw):
        with patch.object(sm.gate_public.urllib.request, "urlopen", self._opener(routes)), \
             patch.object(sm.time, "sleep", lambda *_: None):
            return sm.fetch_smart_money_for_symbol(ccy, price=100.0, **kw)


class SourcePreferenceTests(_HttpMixin, unittest.TestCase):
    """★ Gate 合约统计单源：命中即返回、取不到即 None（无备源链可兜底）。"""

    def test_gate_contract_stats_is_the_only_source_queried(self):
        res = self._run({"contract_stats": [_stat()]})
        self.assertEqual(res["lsRatio"], 1.63)
        self.assertAlmostEqual(res["weighted_long_pct"], 62.0)
        self.assertTrue(all("api.gateio.ws" in u for u in self.urls), self.urls)
        self.assertTrue(all("contract=BTC_USDT" in u for u in self.urls), self.urls)
        self.assertFalse(any(hint in u for u in self.urls for hint in _OKX_HINTS), self.urls)

    def test_single_source_down_returns_none_not_a_neutral_stub(self):
        # ★★ 模块 docstring：**绝不伪造虚假中性信号**
        res = self._run({"contract_stats": OSError("down")})
        self.assertIsNone(res)
        self.assertEqual(len(self.urls), 3, "传输层失败按既有节奏重试 3 次")

    def test_result_without_long_short_ratio_returns_none(self):
        with patch.object(sm, "_fetch_from_gate", lambda *a, **k: {"notional": {}}):
            self.assertIsNone(sm.fetch_smart_money_for_symbol("BTC"))

    def test_truthy_result_with_long_short_ratio_is_returned_verbatim(self):
        payload = {"longShortRatio": {"weightedLongRatio": 0.5}}
        with patch.object(sm, "_fetch_from_gate", lambda *a, **k: payload):
            self.assertIs(sm.fetch_smart_money_for_symbol("BTC"), payload)

    def test_no_fallback_source_hook_remains(self):
        # 多所移除后不存在任何备源 `_fetch_from_*`：单源失败即 None，绝不换所重试。
        self.assertFalse(hasattr(sm, "_fetch_from_binance"))
        self.assertFalse(hasattr(sm, "_fetch_from_okx_rubik"))

    def test_blank_currency_short_circuits_without_any_request(self):
        for ccy in ("", "   ", None):
            with self.subTest(ccy=ccy):
                self.urls = []
                self.assertIsNone(self._run({}, ccy))
                self.assertEqual(self.urls, [], "空币种不许发请求")


class GateContractStatsTests(_HttpMixin, unittest.TestCase):
    def _gate(self, routes, price=0.0):
        with patch.object(sm.gate_public.urllib.request, "urlopen", self._opener(routes)), \
             patch.object(sm.time, "sleep", lambda *_: None):
            return sm._fetch_from_gate("BTC", price=price)

    def test_the_newest_row_wins_and_weighted_long_is_derived(self):
        res = self._gate({"contract_stats": [_stat(lsr_account=1.0),
                                             _stat(time=1789138300, lsr_account=3.0)]})
        # 3.0 / (1 + 3.0) = 0.75
        self.assertEqual(res["longShortRatio"]["weightedLongRatio"], 0.75)
        self.assertEqual(res["lsRatio"], 3.0)

    def test_the_exchange_ratio_is_kept_verbatim(self):
        res = self._gate({"contract_stats": [_stat(lsr_account=2.5)]})
        self.assertEqual(res["longShortRatio"],
                         {"weightedLongRatio": res["longShortRatio"]["weightedLongRatio"],
                          "longShortRatio": 2.5})

    def test_a_row_without_lsr_account_falls_back_to_the_previous_row(self):
        res = self._gate({"contract_stats": [_stat(lsr_account=2.0),
                                             _stat(time=1789138300, lsr_account=None)]})
        self.assertEqual(res["lsRatio"], 2.0)

    def test_no_lsr_account_at_all_returns_none(self):
        # ★ 判据只有账户多空比：不许拿 lsr_taker 之类的其它口径顶上
        self.assertIsNone(self._gate({"contract_stats": [_stat(lsr_account=None,
                                                               lsr_taker=2.2)]}))

    def test_an_empty_row_list_returns_none(self):
        self.assertIsNone(self._gate({"contract_stats": []}))

    def test_a_non_list_payload_returns_none(self):
        self.assertIsNone(self._gate({"contract_stats": {"detail": "bad request"}}))

    def test_taker_net_is_contracts_times_the_usd_face_value(self):
        # (300 - 100) 张 × 50 U/张 = 10000 U
        res = self._gate({"contract_stats": [_stat()]}, price=100.0)
        self.assertEqual(res["notional"]["netNotionalUsdt"], 10000.0)
        self.assertEqual(res["takerNetUsd"], "1.0万 U")

    def test_the_small_branch_rounds_to_whole_usdt(self):
        res = self._gate({"contract_stats": [_stat(long_taker_size=106,
                                                   short_taker_size=100)]})
        self.assertEqual(res["notional"]["netNotionalUsdt"], 300.0)
        # `round(x, 0)` ⇒ float ⇒ 带 ".0"
        self.assertEqual(res["takerNetUsd"], "300.0 U")

    def test_a_negative_net_taker_flow_keeps_its_sign(self):
        res = self._gate({"contract_stats": [_stat(long_taker_size=100,
                                                   short_taker_size=600)]})
        self.assertEqual(res["notional"]["netNotionalUsdt"], -25000.0)
        self.assertEqual(res["takerNetUsd"], "-2.5万 U")

    def test_taker_failure_leaves_the_placeholder(self):
        # 没有 open_interest_usd ⇒ 反推不出一张合约值多少 U ⇒ 显式 "--"
        res = self._gate({"contract_stats": [_stat(open_interest_usd=None)]})
        self.assertEqual(res["takerNetUsd"], "--")
        self.assertEqual(res["notional"]["netNotionalUsdt"], 0.0)

    def test_win_rate_stays_empty_because_gate_has_no_equivalent(self):
        self.assertEqual(self._gate({"contract_stats": [_stat()]})["winRate"], {})

    def test_returned_keys_match_the_contract(self):
        res = self._gate({"contract_stats": [_stat()]})
        self.assertEqual(set(res), {"longShortRatio", "notional", "winRate",
                                    "takerNetUsd", "lsRatio", "weighted_long_pct"})

    def test_price_argument_does_not_affect_anything_here(self):
        a = self._gate({"contract_stats": [_stat()]}, price=1.0)
        b = self._gate({"contract_stats": [_stat()]}, price=99999.0)
        self.assertEqual(a, b)

    def test_a_second_call_within_the_ttl_reuses_the_cached_rows(self):
        with patch.object(sm.gate_public.urllib.request, "urlopen",
                          self._opener({"contract_stats": [_stat()]})):
            first = sm._fetch_from_gate("BTC")
            second = sm._fetch_from_gate("BTC")
        self.assertEqual(len(self.urls), 1, "同一轮里不许对同一合约重复取数")
        self.assertEqual(first, second)


class PoolTests(unittest.TestCase):
    """池采集：并发 + **只保留真正取到的**（取不到的不许留成 None 占位）。"""

    def _pool(self, instruments, results, **kw):
        seen = []

        def fake(ccy, price=0.0, *, timeout=3.5):
            seen.append((ccy, price, timeout))
            return results.get(ccy)

        with patch.object(sm, "fetch_smart_money_for_symbol", fake):
            out = sm.fetch_smart_money_pool(instruments, **kw)
        return out, seen

    def test_empty_instrument_list_returns_an_empty_pool(self):
        out, seen = self._pool([], {})
        self.assertEqual(out, {})
        self.assertEqual(seen, [], "空池不许建线程池、不许发请求")

    def test_currency_is_taken_from_ccy_then_name_then_inst_id(self):
        instruments = [{"ccy": "BTC"}, {"name": "ETH"}, {"instId": "SOL-USDT-SWAP"}]
        out, seen = self._pool(instruments, {"BTC": {"a": 1}, "ETH": {"a": 1},
                                             "SOL": {"a": 1}})
        self.assertEqual(sorted(c for c, _, _ in seen), ["BTC", "ETH", "SOL"])
        self.assertEqual(sorted(out), ["BTC", "ETH", "SOL"])

    def test_inst_id_without_a_dash_yields_an_empty_currency(self):
        out, seen = self._pool([{"instId": "WEIRD"}], {"": {"a": 1}})
        self.assertEqual(seen[0][0], "")
        self.assertEqual(out, {}, "空币种的结果不许进池")

    def test_failed_symbols_are_omitted_not_stored_as_none(self):
        # ★★ "保留显式缺失语义"：取不到就是**没有这个键**，
        #    而不是 `{"DOGE": None}`（后者会让下游以为"查过了，是中性"）
        out, _ = self._pool([{"ccy": "BTC"}, {"ccy": "DOGE"}], {"BTC": {"a": 1}})
        self.assertEqual(out, {"BTC": {"a": 1}})
        self.assertNotIn("DOGE", out)

    def test_a_falsy_result_is_also_omitted(self):
        out, _ = self._pool([{"ccy": "BTC"}], {"BTC": {}})
        self.assertEqual(out, {})

    def test_price_is_forwarded_as_a_float(self):
        _, seen = self._pool([{"ccy": "BTC", "price": "123.5"}], {"BTC": {"a": 1}})
        self.assertEqual(seen[0][1], 123.5)

    def test_missing_price_becomes_zero(self):
        _, seen = self._pool([{"ccy": "BTC"}], {"BTC": {"a": 1}})
        self.assertEqual(seen[0][1], 0.0)

    def test_timeout_is_forwarded(self):
        _, seen = self._pool([{"ccy": "BTC"}], {"BTC": {"a": 1}}, timeout=9.5)
        self.assertEqual(seen[0][2], 9.5)

    def test_workers_are_capped_by_the_instrument_count(self):
        # `min(max_workers, len(instruments))` —— 单标的池不该开 6 个线程
        with patch.object(sm, "ThreadPoolExecutor") as pool:
            pool.return_value.__enter__.return_value.map.return_value = iter([])
            sm.fetch_smart_money_pool([{"ccy": "BTC"}], max_workers=6)
        pool.assert_called_once_with(max_workers=1)

    def test_workers_use_the_requested_value_when_instruments_are_plenty(self):
        items = [{"ccy": f"C{i}"} for i in range(10)]
        with patch.object(sm, "ThreadPoolExecutor") as pool:
            pool.return_value.__enter__.return_value.map.return_value = iter([])
            sm.fetch_smart_money_pool(items, max_workers=3)
        pool.assert_called_once_with(max_workers=3)

    def test_real_concurrency_collects_every_symbol(self):
        # 不打桩线程池：真跑一次并发，确认结果与串行等价
        instruments = [{"ccy": c, "name": c} for c in ("BTC", "ETH", "SOL", "DOGE", "XRP")]
        payload = {"longShortRatio": {"weightedLongRatio": 0.6}, "winRate": {}}
        out, _ = self._pool(instruments, {c: dict(payload) for c in
                                          ("BTC", "ETH", "SOL", "DOGE", "XRP")})
        self.assertEqual(sorted(out), ["BTC", "DOGE", "ETH", "SOL", "XRP"])


if __name__ == "__main__":
    unittest.main()
