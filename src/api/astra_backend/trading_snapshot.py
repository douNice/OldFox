"""交易账户只读快照（余额/持仓/挂单），用户端与管理端共用。

每次调用都现读账户注册表并构造独立执行环境，避免在线程里改全局交易身份。
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from astra_backend.trading_accounts import runtime_overrides

NOT_READY_TEXT = "交易所私有接口未配置凭证"


def account_environment(account_id: str, owner: str | int | None = None) -> Any:
    """按账户凭证构造只读查询环境；无凭证或不属于 owner 时返回 None。"""
    from scripts.okx_runtime import OKXEnvironment, _resolve_venue_base_url

    over = runtime_overrides(account_id, owner=owner)
    if not over:
        return None
    base_url = _resolve_venue_base_url(over["venue"], over["mode"], os.environ)
    return OKXEnvironment(
        over["mode"], over["api_key"], over["secret_key"], over["passphrase"],
        base_url, "multi-account", venue=over["venue"], account_id=over["account_id"])


def fetch_section(fn, env: Any) -> tuple[Any, str]:
    """单段取数：失败只记错误，不伪造 0 值。"""
    try:
        return fn(env=env), ""
    except Exception as exc:  # 交易所/网络错误各段独立
        return None, str(exc) or exc.__class__.__name__


def account_snapshot(account: dict[str, Any], owner: str | int | None = None) -> dict[str, Any]:
    """读取账户余额、持仓与挂单；各段独立失败并回传错误。"""
    from scripts import okx_rest

    env = account_environment(str(account["id"]), owner)
    if env is None:
        return {
            "account": account, "ready": False, "error": NOT_READY_TEXT,
            "balances": None, "positions": None, "pending_orders": None,
            "errors": {}, "fetched_at": "",
        }
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_bal = pool.submit(fetch_section, okx_rest.balances, env)
        f_pos = pool.submit(fetch_section, okx_rest.positions, env)
        f_ord = pool.submit(fetch_section, okx_rest.pending_orders, env)
        balances, balance_error = f_bal.result()
        positions, positions_error = f_pos.result()
        pending_orders, orders_error = f_ord.result()
    errors = {key: msg for key, msg in (
        ("balances", balance_error), ("positions", positions_error), ("pending_orders", orders_error)) if msg}
    return {
        "account": account,
        "ready": True,
        "identity": env.identity,
        "balances": balances,
        "positions": positions,
        "pending_orders": pending_orders,
        "errors": errors,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
