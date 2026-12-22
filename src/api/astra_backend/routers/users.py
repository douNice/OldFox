"""用户端接口：注册登录、个人资料、自己的交易账户、站内通知，以及管理端用户管理。

身份隔离原则：
- 用户接口只认 ``X-Astra-User-Session``（普通用户会话），管理员会话不被接受；
- 管理端接口只认管理员会话，用于审核/停用普通用户；
- 交易账户一律按 ``owner`` 过滤，用户看不到也改不了别人的账户。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from astra_backend import login_guard
from astra_backend import dependencies as deps
from astra_backend.audit import record as audit_record
from astra_backend.client_ip import client_ip as resolve_client_ip, user_agent as resolve_user_agent
from astra_backend.notifications_store import NotificationStore
from astra_backend.trading_accounts import (
    TradingAccountError,
    create_account,
    delete_account,
    get_account,
    list_accounts,
    load_credentials,
    update_account,
)
from astra_backend.trading_snapshot import account_snapshot
from astra_backend.user_auth import RISK_DISCLOSURE_VERSION, UserAuthError

router = APIRouter(tags=["users"])

#: 站内通知库：调用期读模块路径，测试可用 ASTRA_NOTIFY_DB 重定向。
_notifications: NotificationStore | None = None
_notifications_path: str = ""


def _notification_store() -> NotificationStore:
    global _notifications, _notifications_path
    from astra_backend import notifications_store as store_module

    current = str(store_module.DB_PATH)
    if _notifications is None or _notifications_path != current:
        _notifications = NotificationStore()
        _notifications_path = current
    return _notifications


def _user_auth():
    return deps.user_auth

#: 单个普通用户最多绑定的交易所账户数（会员分层时可按套餐调整）。
MAX_ACCOUNTS_PER_USER = 20


class UserRegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)
    email: str = Field(default="", max_length=120)


class UserLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class UserPasswordRequest(BaseModel):
    current_password: str = Field(default="", max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class UserRiskAckRequest(BaseModel):
    accepted: bool
    version: str = Field(default=RISK_DISCLOSURE_VERSION, max_length=32)


class UserTradingAccountCreate(BaseModel):
    name: str
    venue: str
    environment: Literal["demo", "live"] = "demo"
    enabled: bool = True
    api_key: str
    secret_key: str
    passphrase: str = ""


class UserTradingAccountUpdate(BaseModel):
    name: str | None = None
    venue: str | None = None
    environment: Literal["demo", "live"] | None = None
    enabled: bool | None = None
    api_key: str = ""
    secret_key: str = ""
    passphrase: str = ""


class UserTradingAccountTest(BaseModel):
    api_key: str = ""
    secret_key: str = ""
    passphrase: str = ""
    timeout: float = Field(default=8.0, ge=1.0, le=30.0)


class UserNotificationsRead(BaseModel):
    ids: list[int] | None = None


class AdminUserEnabledRequest(BaseModel):
    enabled: bool


def _user_session(x_user_session: str | None) -> dict[str, Any]:
    return deps.require_user(x_user_session)


def _own_account(account_id: str, user: dict[str, Any]) -> dict[str, Any]:
    account = get_account(account_id, owner=user["id"])
    if account is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    return account


def _public_account(account: dict[str, Any]) -> dict[str, Any]:
    """用户视角的账户信息：不回显服务端数据目录路径。"""
    view = dict(account)
    view.pop("data_dir", None)
    return view


# ---------------------------------------------------------------- 注册 / 登录

@router.post("/api/v1/user/auth/register")
def user_register(request: Request, payload: UserRegisterRequest) -> dict[str, Any]:
    """开放注册（用户名 + 密码）。邮箱/短信验证码需外部服务商，当前不伪造。"""
    ip = resolve_client_ip(request)
    allowed, retry_after = login_guard.check(ip)
    if not allowed:
        raise HTTPException(status_code=429, detail=f"操作过于频繁，请 {retry_after} 秒后重试",
                            headers={"Retry-After": str(retry_after)})
    try:
        user = _user_auth().create_user(payload.username, payload.password, payload.email)
    except UserAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_record("user.register", "success", {"username": user["username"]}, ip=ip, user_agent=resolve_user_agent(request))
    return {"user": user}


@router.post("/api/v1/user/auth/login")
def user_login(request: Request, payload: UserLoginRequest) -> dict[str, Any]:
    ip = resolve_client_ip(request)
    ua = resolve_user_agent(request)
    allowed, retry_after = login_guard.check(ip)
    if not allowed:
        raise HTTPException(status_code=429, detail=f"该来源登录过于频繁，请 {retry_after} 秒后重试",
                            headers={"Retry-After": str(retry_after)})
    login_guard.note_attempt(ip)
    try:
        result = _user_auth().login(payload.username, payload.password, ip=ip, user_agent=ua)
    except PermissionError as exc:
        login_guard.note_failure(ip)
        audit_record("user.login", "failed", {"username": payload.username}, ip=ip, user_agent=ua)
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    audit_record("user.login", "success", {"username": result["user"]["username"]}, ip=ip, user_agent=ua)
    return result


@router.post("/api/v1/user/auth/logout")
def user_logout(request: Request, x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session")) -> dict[str, Any]:
    _user_auth().logout(x_astra_user_session or "")
    return {"logged_out": True}


@router.get("/api/v1/user/auth/me")
def user_me(x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session")) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    return {
        "user": user,
        "risk_disclosure_version": RISK_DISCLOSURE_VERSION,
        "risk_accepted": user.get("risk_accepted_version") == RISK_DISCLOSURE_VERSION,
    }


@router.post("/api/v1/user/auth/password")
def user_change_password(
    payload: UserPasswordRequest,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    if not _user_auth().verify_password(user["id"], payload.current_password):
        raise HTTPException(status_code=403, detail="当前密码不正确")
    try:
        _user_auth().change_password(user["id"], payload.new_password)
    except UserAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"changed": True, "reauthenticate": True}


@router.post("/api/v1/user/auth/risk-ack")
def user_risk_ack(
    payload: UserRiskAckRequest,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    if not payload.accepted:
        raise HTTPException(status_code=400, detail="必须确认风险提示后才能使用交易功能")
    updated = _user_auth().accept_risk(user["id"], payload.version)
    return {"user": updated, "risk_accepted": updated.get("risk_accepted_version") == RISK_DISCLOSURE_VERSION}


# ---------------------------------------------------------------- 会话管理

@router.get("/api/v1/user/sessions")
def user_sessions(x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session")) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    return {"sessions": _user_auth().list_sessions(user["id"])}


@router.delete("/api/v1/user/sessions/{session_id}")
def user_revoke_session(
    session_id: int,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    if not _user_auth().revoke_session(user["id"], session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"revoked": True, "session_id": session_id}


# ---------------------------------------------------------------- 我的交易账户

@router.get("/api/v1/user/trading-accounts")
def user_list_trading_accounts(x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session")) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    accounts = [_public_account(a) for a in list_accounts(owner=user["id"])]
    return {"accounts": accounts, "max_accounts": MAX_ACCOUNTS_PER_USER}


@router.post("/api/v1/user/trading-accounts")
def user_create_trading_account(
    payload: UserTradingAccountCreate,
    request: Request,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    if len(list_accounts(owner=user["id"])) >= MAX_ACCOUNTS_PER_USER:
        raise HTTPException(status_code=409, detail=f"最多绑定 {MAX_ACCOUNTS_PER_USER} 个交易账户")
    try:
        account = create_account(
            name=payload.name, venue=payload.venue, environment=payload.environment,
            enabled=payload.enabled, api_key=payload.api_key, secret_key=payload.secret_key,
            passphrase=payload.passphrase, owner=user["id"],
        )
    except TradingAccountError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_record("user.trading_account.create", "success", {
        "user": user["username"], "account_id": account["id"], "venue": account["venue"],
        "environment": account["environment"],
    }, ip=resolve_client_ip(request), user_agent=resolve_user_agent(request))
    _notification_store().add(
        user["id"], "已绑定交易账户", f"{account['name']}（{account['venue']} / {account['environment']}）",
        kind="account", level="success", meta={"account_id": account["id"]},
    )
    return {"account": _public_account(account)}


@router.put("/api/v1/user/trading-accounts/{account_id}")
def user_update_trading_account(
    account_id: str,
    payload: UserTradingAccountUpdate,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    _own_account(account_id, user)
    try:
        account = update_account(
            account_id, name=payload.name, venue=payload.venue, environment=payload.environment,
            enabled=payload.enabled, api_key=payload.api_key, secret_key=payload.secret_key,
            passphrase=payload.passphrase, owner=user["id"],
        )
    except TradingAccountError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"account": _public_account(account)}


@router.delete("/api/v1/user/trading-accounts/{account_id}")
def user_delete_trading_account(
    account_id: str,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    _own_account(account_id, user)
    if not delete_account(account_id, owner=user["id"]):
        raise HTTPException(status_code=404, detail="账户不存在")
    audit_record("user.trading_account.delete", "success", {"user": user["username"], "account_id": account_id})
    return {"deleted": True, "account_id": account_id}


@router.post("/api/v1/user/trading-accounts/{account_id}/test-connection")
def user_test_trading_account(
    account_id: str,
    payload: UserTradingAccountTest,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    account = _own_account(account_id, user)
    from astra_backend.exchanges.diagnostics import diagnose_venue_connection

    saved = load_credentials(account_id)
    return diagnose_venue_connection(
        venue=str(account["venue"]),
        environment=str(account["environment"]),
        api_key=payload.api_key or saved["api_key"],
        secret_key=payload.secret_key or saved["secret_key"],
        passphrase=payload.passphrase or saved["passphrase"],
        timeout=payload.timeout,
    )


@router.get("/api/v1/user/trading-accounts/{account_id}/snapshot")
def user_trading_account_snapshot(
    account_id: str,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    """余额、持仓、挂单与分段错误；只读，直连交易所。"""
    user = _user_session(x_astra_user_session)
    account = _own_account(account_id, user)
    snapshot = account_snapshot(account, owner=user["id"])
    snapshot["account"] = _public_account(snapshot["account"])
    return snapshot


# ---------------------------------------------------------------- 站内通知

@router.get("/api/v1/user/notifications")
def user_notifications(
    limit: int = 50,
    before_id: int = 0,
    unread_only: bool = False,
    kind: str = "",
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    return _notification_store().list(user["id"], limit=limit, before_id=before_id, unread_only=unread_only, kind=kind)


@router.post("/api/v1/user/notifications/read")
def user_notifications_read(
    payload: UserNotificationsRead,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    return {"updated": _notification_store().mark_read(user["id"], payload.ids)}


@router.delete("/api/v1/user/notifications/{notification_id}")
def user_notification_delete(
    notification_id: int,
    x_astra_user_session: str | None = Header(default=None, alias="X-Astra-User-Session"),
) -> dict[str, Any]:
    user = _user_session(x_astra_user_session)
    if not _notification_store().delete(user["id"], notification_id):
        raise HTTPException(status_code=404, detail="通知不存在")
    return {"deleted": True, "id": notification_id}


# ---------------------------------------------------------------- 管理端：普通用户管理

@router.get("/api/v1/admin/members")
def admin_list_members(
    query: str = "",
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    deps.require_admin_header(x_astra_session=x_astra_session)
    return {"members": _user_auth().list_users(query)}


@router.put("/api/v1/admin/members/{user_id}/enabled")
def admin_set_member_enabled(
    user_id: int,
    payload: AdminUserEnabledRequest,
    x_astra_session: str | None = Header(default=None, alias="X-Astra-Session"),
) -> dict[str, Any]:
    actor = deps.require_superadmin(x_astra_session)
    try:
        user = _user_auth().set_enabled(user_id, payload.enabled)
    except UserAuthError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit_record("admin.member.enabled", "success", {
        "actor": actor["username"], "user_id": user_id, "enabled": payload.enabled,
    })
    return {"member": user}
