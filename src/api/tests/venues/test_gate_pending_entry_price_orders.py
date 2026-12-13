"""Gate 在途开仓价格委托的归一化与过滤语义。

背景：Gate 上带 ``tpsl_*_trigger_price`` 的开仓单会落成价格委托（price order），
不出现在 ``/orders?status=open``；只看常规挂单会漏判，导致同标的重复开仓。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts.venues import gate_rest  # noqa: E402


class _Adapter:
    def __init__(self, rows):
        self.rows = list(rows)
        self.calls = []

    def fetch_price_orders(self, symbol=None, *, status="open", limit=100, env=None):
        self.calls.append((symbol, status, limit))
        return list(self.rows)


def _call(rows, inst_id=None, adapter=None):
    adapter = adapter or _Adapter(rows)
    with mock.patch.object(gate_rest, "_resolve_env", lambda env=None: object()), \
            mock.patch.object(gate_rest, "_adapter_for", lambda selected: adapter):
        return gate_rest.pending_entry_price_orders(inst_id), adapter


class PendingEntryPriceOrdersTest(unittest.TestCase):
    def test_open_entry_orders_are_normalized(self):
        rows = [
            {"id": 11, "status": "open", "order_type": "plan", "create_time": 1700000000,
             "initial": {"contract": "BTC_USDT", "size": 3, "price": "50000", "text": "t-1"}},
            {"id": 12, "status": "open", "order_type": "plan", "create_time": 1700000001,
             "initial": {"contract": "ETH_USDT", "size": -2, "price": "3000", "text": "t-2"}},
        ]
        out, _ = _call(rows)
        self.assertEqual([row["instId"] for row in out], ["BTC_USDT", "ETH_USDT"])
        self.assertEqual([row["posSide"] for row in out], ["long", "short"])
        self.assertEqual([row["side"] for row in out], ["buy", "sell"])
        self.assertEqual(out[0]["ordId"], "11")
        self.assertEqual(out[0]["state"], "live")
        self.assertEqual(out[0]["cTime"], "1700000000000")
        self.assertTrue(out[0]["priceOrder"])

    def test_protective_and_non_open_orders_are_ignored(self):
        rows = [
            {"id": 21, "status": "open", "order_type": "plan",
             "initial": {"contract": "SOL_USDT", "size": -1, "reduce_only": True}},
            {"id": 22, "status": "open", "order_type": "plan",
             "initial": {"contract": "XRP_USDT", "size": -1, "auto_size": "close_long"}},
            {"id": 23, "status": "open", "order_type": "close-long-order",
             "initial": {"contract": "DOGE_USDT", "size": -1}},
            {"id": 24, "status": "finished", "order_type": "plan",
             "initial": {"contract": "ADA_USDT", "size": 1}},
        ]
        out, _ = _call(rows)
        self.assertEqual(out, [], "保护腿/已结束委托都不是在途开仓单")

    def test_inst_filter_is_forwarded_to_the_venue(self):
        out, adapter = _call([], inst_id="BTC_USDT")
        self.assertEqual(out, [])
        self.assertEqual(adapter.calls, [("BTC_USDT", "open", 100)])

    def test_adapter_without_price_orders_support_yields_empty(self):
        class _NoPriceOrders:
            pass

        out, _ = _call([], adapter=_NoPriceOrders())
        self.assertEqual(out, [], "其他交易所没有价格委托概念时按无在途处理")


class BillsNormalizationTest(unittest.TestCase):
    """Gate 账单要归一成 OKX 口径，否则战绩统计（笔数/胜率/盈亏）全为 0。"""

    def _bills(self, rows):
        class _Book:
            def fetch_account_book(self, *, limit=100, offset=0, from_ts=None, to_ts=None,
                                   entry_type=None, env=None):
                return list(rows)

        with mock.patch.object(gate_rest, "_resolve_env", lambda env=None: object()), \
                mock.patch.object(gate_rest, "_adapter_for", lambda selected: _Book()):
            return gate_rest.bills(limit=100)

    def test_close_pnl_and_fee_are_merged_into_one_trade_row(self):
        out = self._bills([
            {"id": 1, "time": 1700000000, "type": "pnl", "change": "-1.9", "balance": "50", "text": "ETH_USDT:111"},
            {"id": 2, "time": 1700000000, "type": "fee", "change": "-0.12", "balance": "49.88", "text": "ETH_USDT:111"},
        ])
        pnl_row = next(r for r in out if r["rawType"] == "pnl")
        self.assertEqual(pnl_row["type"], "2")
        self.assertEqual(pnl_row["subType"], "5")
        self.assertEqual(pnl_row["instId"], "ETH-USDT-SWAP")
        self.assertEqual(pnl_row["pnl"], "-1.9")
        self.assertEqual(pnl_row["fee"], "-0.12", "平仓手续费要并回同一笔盈亏行")
        fee_row = next(r for r in out if r["rawType"] == "fee")
        self.assertEqual(fee_row["fee"], "0", "已并入平仓行的手续费不能重复累计")

    def test_open_fee_keeps_its_fee_and_is_not_a_trade(self):
        out = self._bills([
            {"id": 1, "time": 1700000000, "type": "pnl", "change": "2", "balance": "50", "text": "ETH_USDT:111"},
            {"id": 2, "time": 1700000000, "type": "fee", "change": "-0.1", "balance": "49.9", "text": "ETH_USDT:999"},
        ])
        open_fee = next(r for r in out if r["notes"].endswith(":999"))
        self.assertEqual(open_fee["fee"], "-0.1")
        self.assertEqual(open_fee["subType"], "", "开仓费不得计入平仓笔数")

    def test_funding_and_deposit_mapping(self):
        out = self._bills([
            {"id": 1, "time": 1700000000, "type": "fund", "change": "0.02", "balance": "50", "text": "ETH_USDT:1"},
            {"id": 2, "time": 1700000010, "type": "fund", "change": "-0.03", "balance": "49.97", "text": "ETH_USDT:2"},
            {"id": 3, "time": 1700000020, "type": "dnw", "change": "100", "balance": "149.97", "text": "deposit"},
        ])
        funds = [r for r in out if r["rawType"] == "fund"]
        self.assertEqual([r["type"] for r in funds], ["8", "8"])
        self.assertEqual([r["subType"] for r in funds], ["174", "173"], "收/付资金费按符号区分")
        self.assertEqual(next(r for r in out if r["rawType"] == "dnw")["type"], "", "充提不参与统计")

    def test_aggregate_bills_counts_the_trade(self):
        from astra_backend.dashboard_payload.bills import aggregate_bills
        import datetime as _dt

        rows = self._bills([
            {"id": 1, "time": 1700000000, "type": "pnl", "change": "-1.9", "balance": "50", "text": "ETH_USDT:111"},
            {"id": 2, "time": 1700000000, "type": "fee", "change": "-0.12", "balance": "49.88", "text": "ETH_USDT:111"},
        ])
        agg = aggregate_bills(
            rows, reset_time_str="2023-01-01 00:00:00", today_bj_str="2023-11-15",
            tz_beijing=_dt.timezone(_dt.timedelta(hours=8)), datetime=_dt)
        orders = agg["orders_by_key"]
        self.assertEqual(len(orders), 1)
        only = next(iter(orders.values()))
        self.assertEqual((only["inst"], only["gross_pnl"], only["fee"]), ("ETH", -1.9, -0.12))
        self.assertAlmostEqual(agg["cum_total_fees"], -0.12, places=6)


class PositionsHistoryOpenTimeTest(unittest.TestCase):
    def test_first_open_time_is_used_as_open_time(self):
        class _Adapter:
            def fetch_position_close(self, *, symbol=None, limit=100, to_ts=None, env=None):
                return [{"id": "10", "contract": "BTC_USDT", "side": "long",
                         "long_price": "100", "short_price": "110", "pnl": "5",
                         "time": 1700003600, "first_open_time": 1700000000}]

        with mock.patch.object(gate_rest, "_resolve_env", lambda env=None: object()), \
                mock.patch.object(gate_rest, "_adapter_for", lambda selected: _Adapter()):
            out = gate_rest.positions_history(limit=1)
        self.assertEqual(out[0]["cTime"], "1700000000000", "开仓时间取 first_open_time")
        self.assertEqual(out[0]["uTime"], "1700003600000", "平仓时间取 time")

    def test_missing_first_open_time_falls_back_to_close_time(self):
        class _Adapter:
            def fetch_position_close(self, *, symbol=None, limit=100, to_ts=None, env=None):
                return [{"id": "11", "contract": "BTC_USDT", "side": "long",
                         "long_price": "100", "short_price": "110", "pnl": "1",
                         "time": 1700003600}]

        with mock.patch.object(gate_rest, "_resolve_env", lambda env=None: object()), \
                mock.patch.object(gate_rest, "_adapter_for", lambda selected: _Adapter()):
            out = gate_rest.positions_history(limit=1)
        self.assertEqual(out[0]["cTime"], out[0]["uTime"])


if __name__ == "__main__":
    unittest.main()
