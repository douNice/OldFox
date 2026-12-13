"""台账合并去重：开仓时间口径修复后的新旧行认同一笔，避免双计。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts.ledger.merge import merge_lifecycle_trades  # noqa: E402


class MergeLifecycleTradesTest(unittest.TestCase):
    def test_new_row_with_real_open_time_replaces_legacy_zero_duration_row(self):
        old = [{
            "id": "pos_hist_ETH_USDT_1796641241000_ETH_1796641241",
            "venue": "gate", "inst": "ETH", "side": "多",
            "open_time": "2026-12-07 19:00:41", "close_time": "2026-12-07 19:00:41",
            "close_px": 1478.79,
        }]
        new = [{
            "id": "pos_hist_ETH_USDT_1796641241000_ETH_1796624180",
            "venue": "gate", "inst": "ETH", "side": "多",
            "open_time": "2026-12-07 14:16:20", "close_time": "2026-12-07 19:00:41",
            "close_px": 1478.79,
        }]
        merged = merge_lifecycle_trades(old_trades=old, trades_lifecycle=new)
        self.assertEqual(list(merged), [new[0]["id"]], "旧行必须被新行取代，不能并存双计")

    def test_unrelated_legacy_rows_are_kept(self):
        old = [{"id": "pos_hist_OLD", "venue": "gate", "inst": "BTC", "side": "多",
                "open_time": "2026-12-01 10:00:00", "close_time": "2026-12-01 11:00:00",
                "close_px": 90000.0}]
        new = [{"id": "pos_hist_NEW", "venue": "gate", "inst": "ETH", "side": "多",
                "open_time": "2026-12-07 14:16:20", "close_time": "2026-12-07 19:00:41",
                "close_px": 1478.79}]
        merged = merge_lifecycle_trades(old_trades=old, trades_lifecycle=new)
        self.assertEqual(set(merged), {"pos_hist_OLD", "pos_hist_NEW"})

    def test_local_rows_are_never_dropped_by_close_signature(self):
        old = [{"id": "local_1", "venue": "gate", "inst": "ETH", "side": "多",
                "open_time": "2026-12-07 19:00:41", "close_time": "2026-12-07 19:00:41",
                "close_px": 1478.79}]
        new = [{"id": "pos_hist_NEW", "venue": "gate", "inst": "ETH", "side": "多",
                "open_time": "2026-12-07 14:16:20", "close_time": "2026-12-07 19:00:41",
                "close_px": 1478.79}]
        merged = merge_lifecycle_trades(old_trades=old, trades_lifecycle=new)
        self.assertEqual(set(merged), {"local_1", "pos_hist_NEW"})


if __name__ == "__main__":
    unittest.main()
