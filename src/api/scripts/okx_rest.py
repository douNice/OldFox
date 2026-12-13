"""Gate Edition facade forwarding normalized REST calls to scripts.venues.gate_rest."""
from __future__ import annotations

try:
    from scripts.venues.gate_rest import (
        _LAST_BALANCE_EQUITY,
        _record_balance_equity,
        amend_algo_sl,
        amend_order,
        balances,
        bills,
        cancel_algo_orders,
        cancel_order,
        close_position,
        funding_rate,
        last_balance_equity,
        orders_history,
        pending_algo_orders,
        pending_entry_price_orders,
        pending_orders,
        place_algo_oco,
        place_order,
        position,
        positions,
        positions_history,
        request,
        set_leverage,
        ticker,
        fills,
    )
except ImportError:
    from venues.gate_rest import (
        _LAST_BALANCE_EQUITY,
        _record_balance_equity,
        amend_algo_sl,
        amend_order,
        balances,
        bills,
        cancel_algo_orders,
        cancel_order,
        close_position,
        funding_rate,
        last_balance_equity,
        orders_history,
        pending_algo_orders,
        pending_entry_price_orders,
        pending_orders,
        place_algo_oco,
        place_order,
        position,
        positions,
        positions_history,
        request,
        set_leverage,
        ticker,
        fills,
    )  # type: ignore


class OKXNotConfigured(RuntimeError):
    """Gate API credentials missing for the active environment."""


__all__ = [
    "OKXNotConfigured",
    "request",
    "place_order", "cancel_order", "amend_order", "set_leverage", "close_position",
    "pending_orders", "pending_entry_price_orders", "orders_history", "fills",
    "position", "positions", "balances", "bills", "positions_history", "ticker", "funding_rate",
    "place_algo_oco", "cancel_algo_orders", "amend_algo_sl", "pending_algo_orders",
    "last_balance_equity", "_record_balance_equity", "_LAST_BALANCE_EQUITY",
]
