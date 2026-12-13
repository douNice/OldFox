"""Edition-scoped Exchange Adapter & Diagnostics Registry (Gate V4)."""
from __future__ import annotations

from .base import BaseExchangeAdapter, ExchangeCapabilities, ExchangeCapabilityError, InstrumentSpec, canonical_base
from .gate import GateAdapter
from .registry import (
    ADAPTER_EXECUTION_ENABLED,
    adapter_environment,
    clear_instances,
    execution_open,
    get_adapter,
    is_registered,
    registered_venues,
    require_execution,
    resolve_symbol,
    venue_credentials,
    venue_passphrase,
    venue_testnet_enabled,
)

__all__ = [
    "BaseExchangeAdapter",
    "InstrumentSpec",
    "ExchangeCapabilities",
    "ExchangeCapabilityError",
    "GateAdapter",
    "canonical_base",
    "ADAPTER_EXECUTION_ENABLED",
    "registered_venues",
    "is_registered",
    "get_adapter",
    "clear_instances",
    "adapter_environment",
    "venue_testnet_enabled",
    "venue_credentials",
    "venue_passphrase",
    "execution_open",
    "require_execution",
    "resolve_symbol",
]
