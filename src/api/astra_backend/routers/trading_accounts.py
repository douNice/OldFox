"""多交易账户管理接口：账户 CRUD、凭证测试与启停。

凭证只写不回显（返回 has_credentials / fingerprint），
交易进程由 standalone scheduler 按启用账户各自拉起。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from astra_backend.audit import record as audit_record
from astra_backend.dependencies import require_admin_header, require_superadmin
from astra_backend.trading_accounts import (
    TradingAccountError,
    account_data_dir,
    create_account,
    delete_account,
    get_account,
    list_accounts,
    load_credentials,
    runtime_overrides,
    update_account,
)
from astra_backend.trading_snapshot import account_snapshot

router = APIRouter(tags=["trading-accounts"])


class TradingAccountCreate(BaseModel):
    name: str
    venue: str
    environment: Literal["demo", "live"] = "demo"
    enabled: bool = True
    api_key: str
    secret_key: str
    passphrase: str = ""


class TradingAccountUpdate(BaseModel):
    name: str | None = None
    venue: str | None = None
    environment: Literal["demo", "live"] | None = None
    enabled: bool | None = None
    api_key: str = ""
    secret_key: str = ""
    passphrase: str = ""


class TradingAccountTest(BaseModel):
    api_key: str = ""
    secret_key: str = ""
    passphrase: str = ""
    timeout: float = 8.0


def _raise(exc: TradingAccountError) -> None:
    raise HTTPException(status_code=400, detail=str(exc))


@router.get("/api/v1/admin/trading-accounts")
def admin_list_trading_accounts(x_astra_session: str | None = Header(default=None, alias="X-Astra-Session")) -> dict[str, Any]:
    require_admin_header(x_astra_session=x_astra_session)
    return {"accounts": list_accounts()}


@router.post("/api/v1/admin/trading-accounts")
def admin_create_trading_account(
    payload: TradingAccountCreate,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    require_superadmin(x_astra_session)
    try:
        account = create_account(
            name=payload.name, venue=payload.venue, environment=payload.environment,
            enabled=payload.enabled, api_key=payload.api_key, secret_key=payload.secret_key,
            passphrase=payload.passphrase,
        )
    except TradingAccountError as exc:
        _raise(exc)
    audit_record("trading_account.create", "success", {
        "account_id": account["id"], "venue": account["venue"], "environment": account["environment"],
    })
    return {"account": account}


@router.put("/api/v1/admin/trading-accounts/{account_id}")
def admin_update_trading_account(
    account_id: str,
    payload: TradingAccountUpdate,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    require_superadmin(x_astra_session)
    try:
        account = update_account(
            account_id, name=payload.name, venue=payload.venue, environment=payload.environment,
            enabled=payload.enabled, api_key=payload.api_key, secret_key=payload.secret_key,
            passphrase=payload.passphrase,
        )
    except TradingAccountError as exc:
        _raise(exc)
    audit_record("trading_account.update", "success", {
        "account_id": account_id, "enabled": account["enabled"], "environment": account["environment"],
    })
    return {"account": account}


@router.delete("/api/v1/admin/trading-accounts/{account_id}")
def admin_delete_trading_account(
    account_id: str,
    remove_data: bool = False,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    require_superadmin(x_astra_session)
    try:
        deleted = delete_account(account_id, remove_data=remove_data)
    except TradingAccountError as exc:
        _raise(exc)
    if not deleted:
        raise HTTPException(status_code=404, detail="账户不存在")
    audit_record("trading_account.delete", "success", {"account_id": account_id, "remove_data": remove_data})
    return {"deleted": True, "account_id": account_id}


@router.post("/api/v1/admin/trading-accounts/{account_id}/test-connection")
def admin_test_trading_account(
    account_id: str,
    payload: TradingAccountTest,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    require_admin_header(x_astra_session=x_astra_session)
    account = get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    from astra_backend.exchanges.diagnostics import diagnose_venue_connection

    saved = load_credentials(account_id)
    result = diagnose_venue_connection(
        venue=str(account["venue"]),
        environment=str(account["environment"]),
        api_key=payload.api_key or saved["api_key"],
        secret_key=payload.secret_key or saved["secret_key"],
        passphrase=payload.passphrase or saved["passphrase"],
        timeout=payload.timeout,
    )
    audit_record("trading_account.test_connection", "success" if result.get("ok") else "failed", {
        "account_id": account_id, "ok": result.get("ok"), "authenticated": result.get("authenticated"),
    })
    return result


@router.get("/api/v1/admin/trading-accounts/{account_id}/runtime")
def admin_trading_account_runtime(
    account_id: str,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    require_admin_header(x_astra_session=x_astra_session)
    account = get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    overrides = runtime_overrides(account_id)
    return {
        "account": account,
        "data_dir": str(account_data_dir(account_id)),
        "ready": overrides is not None,
        "identity": f"{overrides['venue']}:{overrides['mode']}:{overrides['account_id']}" if overrides else "",
    }


@router.get("/api/v1/admin/trading-accounts/{account_id}/snapshot")
def admin_trading_account_snapshot(
    account_id: str,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    """按账户读取余额、持仓与挂单（只读，直连交易所）。"""
    require_admin_header(x_astra_session=x_astra_session)
    account = get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    return account_snapshot(account)
