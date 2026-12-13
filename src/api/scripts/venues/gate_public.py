"""Gate V4 公共合约统计（免鉴权）最小取数封装。

只服务「多空账户比 / taker 净买量 / 持仓量」这类**舆情与因子侧只读**取数。
私有交易面请走 `scripts/venues/gate_rest.py`；本模块**不发任何签名请求、不读密钥**。

**失败语义**：传输层（`gate_public_json`）**如实抛异常**，由调用方按各处原有的
降级语义处理（`note_failure` / 重试 / 落 "不可用"，绝不编造中性值）。
上层 `fetch_contract_stats` 只做形状归一（非列表 ⇒ 空列表），
`latest_contract_stats_metrics` 无数据 ⇒ `None`。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

GATE_FUTURES_HOST = "https://api.gateio.ws/api/v4"

try:                      # 仓库根在 sys.path 上（常规运行 / 测试）
    from astra_backend.exchanges.base import canonical_base
except ImportError:       # pragma: no cover - 仅 scripts/ 在 sys.path 上的脚本直跑
    def canonical_base(symbol: str) -> str:
        text = str(symbol or "").strip().upper()
        if ":" in text:
            text = text.rsplit(":", 1)[1]
        for sep in ("-", "_", "/"):
            if sep in text:
                return text.split(sep)[0]
        for quote in ("USDT", "USDC", "USD"):
            if text.endswith(quote) and len(text) > len(quote):
                return text[: -len(quote)]
        return text


def gate_contract(symbol: str) -> str:
    """任意写法（BTC / BTC-USDT-SWAP / BTC_USDT / BTCUSDT）→ Gate 合约名 `BTC_USDT`。"""
    return f"{canonical_base(symbol)}_USDT"


def gate_public_json(path: str, params: Dict[str, Any], timeout: float = 4.0) -> Any:
    """GET 一个 Gate 公共接口并返回解析后的 JSON（网络/HTTP/解析错误向上抛）。"""
    qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{GATE_FUTURES_HOST}{path}?{qs}" if qs else f"{GATE_FUTURES_HOST}{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_contract_stats(
    symbol: str,
    *,
    interval: str = "5m",
    limit: int = 2,
    start: Optional[int] = None,
    end: Optional[int] = None,
    timeout: float = 4.0,
) -> List[Dict[str, Any]]:
    """拉取 `/futures/usdt/contract_stats`（时间**正序**返回，末条为最新）。"""
    params = {
        "contract": gate_contract(symbol),
        "interval": interval,
        "limit": limit,
        "from": start,
        "to": end,
    }
    payload = gate_public_json("/futures/usdt/contract_stats", params, timeout=timeout)
    if not isinstance(payload, list):
        return []
    return [row for row in payload if isinstance(row, dict)]


def _num(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def contract_stats_metrics(row: Dict[str, Any]) -> Dict[str, Any]:
    """把一条 contract_stats 原始行归一成上游要用的指标（字段名见 docstring）。

    - `lsr_account`     —— 账户多空比（等价 OKX `long-short-account-ratio`）
    - `taker_net_usd`   —— taker 净买额(USD) = (long_taker_size - short_taker_size)
                            × 每张合约的 USD 面值。面值由同一行
                           `open_interest_usd / open_interest` 反推（Gate 未直接给
                           `quanto_multiplier`），两者缺一即视为**不可用**（`None`）。
    - `open_interest_usd` —— 持仓名义价值(USD)
    """
    oi_usd = _num(row.get("open_interest_usd"))
    oi_qty = _num(row.get("open_interest"))
    long_taker = _num(row.get("long_taker_size"))
    short_taker = _num(row.get("short_taker_size"))
    usd_per_contract = (
        oi_usd / oi_qty if oi_usd and oi_qty and oi_qty > 0 else None
    )
    taker_net_usd = None
    if usd_per_contract and long_taker is not None and short_taker is not None:
        taker_net_usd = (long_taker - short_taker) * usd_per_contract
    try:
        ts_sec = int(row.get("time") or 0)
    except (TypeError, ValueError):
        ts_sec = 0
    return {
        "time": ts_sec,
        "ts_ms": ts_sec * 1000,
        "lsr_account": _num(row.get("lsr_account")),
        "lsr_taker": _num(row.get("lsr_taker")),
        "open_interest": oi_qty,
        "open_interest_usd": oi_usd,
        "mark_price": _num(row.get("mark_price")),
        "long_taker_size": long_taker,
        "short_taker_size": short_taker,
        "usd_per_contract": usd_per_contract,
        "taker_net_usd": taker_net_usd,
    }


def latest_contract_stats_metrics(
    symbol: str,
    *,
    interval: str = "5m",
    timeout: float = 4.0,
) -> Optional[Dict[str, Any]]:
    """取最新一条 contract_stats 的归一指标；无数据/失败返回 `None`。"""
    rows = fetch_contract_stats(symbol, interval=interval, limit=2, timeout=timeout)
    if not rows:
        return None
    try:
        newest = max(rows, key=lambda r: int(r.get("time") or 0))
    except (TypeError, ValueError):
        newest = rows[-1]
    return contract_stats_metrics(newest)
