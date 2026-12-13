"""聪明钱与大户多空明细数据采集模块（Pillar 5，Gate 专版）。

取数源：Gate V4 公共合约统计 `GET /futures/usdt/contract_stats?contract=<CCY>_USDT`
（免鉴权、只读，封装见 `scripts/venues/gate_public.py`）。一次请求同时给出
账户多空比（`lsr_account`）、taker 主动买卖张数（`long/short_taker_size`）与
持仓量（`open_interest(_usd)`），故不再需要旧版对 Rubik 三个端点的串行调用。

**字段口径**：
- `longShortRatio.longShortRatio` / `lsRatio` ← `lsr_account`（账户多空比，交易所原值不推导）
- `longShortRatio.weightedLongRatio` ← `ratio / (1 + ratio)`
- `notional.netNotionalUsdt` / `takerNetUsd` ← taker 净买额(USD)，由 Gate 合约张数
  乘以「USD 面值」（= `open_interest_usd / open_interest`）折算
- `winRate` ← Gate 无等价维度 ⇒ 恒为空字典（顶级交易员胜率是 OKX 专属）

**缺失语义**：取不到数据、或该合约没有 `lsr_account` ⇒ 返回 `None`，由下游
`available=False` 表达「本项不构成任何方向的证据」。**绝不回切 OKX 取数，也绝不
拿 taker 比之类的其它口径冒充满意字段**。
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

try:                      # 仓库根在 sys.path 上（常规运行 / 测试）
    from scripts.venues import gate_public
except ImportError:       # pragma: no cover - 仅 scripts/ 在 sys.path 上的脚本直跑
    from venues import gate_public

#: 进程内短 TTL 缓存：因子池与本轮决策会在同一分钟里重复问同一合约，
#: 60s 内直接复用（只缓存**真取到**的数据，失败照旧下一轮重取）。
_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CACHE_TTL_SEC = 60.0


def _reset_cache_for_tests() -> None:
    """官方测试钩子：清空进程内统计缓存，避免用例间互相串数据。"""
    _CACHE.clear()


def _contract_stats_rows(ccy: str, *, timeout: float) -> List[Dict[str, Any]]:
    """取 Gate 合约统计（30 条 5m，时间正序）；网络失败按既有节奏重试 3 次。"""
    key = gate_public.gate_contract(ccy)
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < _CACHE_TTL_SEC:
        return cached[1]

    for attempt, backoff in enumerate((0.0, 0.5, 1.5)):
        if backoff:
            time.sleep(backoff)
        try:
            rows = gate_public.fetch_contract_stats(
                ccy, interval="5m", limit=30, timeout=timeout)
        except Exception:
            continue
        if rows:
            _CACHE[key] = (time.time(), rows)
            return rows
        return []
    return []


def fetch_smart_money_for_symbol(
    ccy: str,
    price: float = 0.0,
    *,
    timeout: float = 3.5,
) -> Optional[Dict[str, Any]]:
    """采集单标的账户多空比与主动资金流（Gate 公共合约统计）。"""
    base_ccy = str(ccy or "").upper().strip()
    if not base_ccy:
        return None

    res = _fetch_from_gate(base_ccy, price=price, timeout=timeout)
    if res and res.get("longShortRatio"):
        return res

    return None


def _fetch_from_gate(ccy: str, price: float = 0.0, timeout: float = 3.5) -> Optional[Dict[str, Any]]:
    rows = _contract_stats_rows(ccy, timeout=timeout)
    if not rows:
        return None
    metrics = sorted(
        (gate_public.contract_stats_metrics(row) for row in rows),
        key=lambda m: m.get("ts_ms") or 0,
    )

    # 账户多空比是「有没有源」的唯一判据：最近一条真有该列的快照（Gate 偶发缺列）
    ls_ratio = next(
        (m["lsr_account"] for m in reversed(metrics) if m["lsr_account"] is not None),
        None,
    )
    if ls_ratio is None:
        return None
    w_long = round(ls_ratio / (1.0 + ls_ratio), 4)

    # taker 净买额：最近一条能反推出 USD 面值的快照；反推不出来就显式留 "--"
    taker_net = next(
        (m["taker_net_usd"] for m in reversed(metrics) if m["taker_net_usd"] is not None),
        None,
    )
    net_notional_usd = float(taker_net or 0.0)
    taker_str = "--"
    if taker_net is not None:
        taker_str = (
            f"{round(taker_net / 1e4, 1)}万 U"
            if abs(taker_net) >= 1e4
            else f"{round(taker_net, 0)} U"
        )

    return {
        "longShortRatio": {
            "weightedLongRatio": w_long,
            "longShortRatio": ls_ratio,
        },
        "notional": {
            "netNotionalUsdt": net_notional_usd,
        },
        "winRate": {},
        "takerNetUsd": taker_str,
        "lsRatio": ls_ratio,
        "weighted_long_pct": round(w_long * 100, 1),
    }


def fetch_smart_money_pool(
    instruments: List[Dict[str, Any]],
    *,
    max_workers: int = 6,
    timeout: float = 3.5,
) -> Dict[str, Any]:
    """并发采集标的池内全部币种的聪明钱与大户数据，返回标准 pool 字典。"""
    pool: Dict[str, Any] = {}
    if not instruments:
        return pool

    def _fetch_one(item: Dict[str, Any]) -> tuple[str, Optional[Dict[str, Any]]]:
        ccy = item.get("ccy") or item.get("name") or (item.get("instId", "").split("-")[0] if "-" in item.get("instId", "") else "")
        price = float(item.get("price") or 0.0)
        res = fetch_smart_money_for_symbol(ccy, price=price, timeout=timeout)
        return ccy, res

    with ThreadPoolExecutor(max_workers=min(max_workers, len(instruments))) as executor:
        for ccy, sm in executor.map(_fetch_one, instruments):
            if ccy and sm:
                pool[ccy] = sm

    return pool
