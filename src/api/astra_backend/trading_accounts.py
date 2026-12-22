"""多交易账户注册表。

一个进程只服务一个交易账户；账户注册表负责持久化账户元数据与加密凭证，
调度器为每个启用账户拉起独立进程（独立数据目录 + 独立凭证），从而并行交易。

存储：
- ``data/trading_accounts.json``：账户元数据（不含任何密钥）。
- ``data/trading_accounts.enc``：加密凭证库（Fernet，复用 ``astra_gateway.secrets`` 的密钥文件）。

路径在调用期解析 ``ASTRA_DATA_DIR``，便于测试沙箱与部署时重定向。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "data"
REGISTRY_FILENAME = "trading_accounts.json"
SECRETS_FILENAME = "trading_accounts.enc"

ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")
ALLOWED_ENVIRONMENTS = {"demo", "live"}

#: 新账户数据目录从主数据目录继承的配置文件（账户创建时一次性拷贝）。
SEED_FILES = (
    "instrument_pool.json",
    "trading_settings.json",
    "strategy_versions.json",
    "trading_session.json",
)


class TradingAccountError(ValueError):
    """账户注册表输入无效。"""


def _data_dir() -> Path:
    override = os.environ.get("ASTRA_DATA_DIR", "").strip()
    return Path(override) if override else DEFAULT_DATA_DIR


def registry_path() -> Path:
    return _data_dir() / REGISTRY_FILENAME


def secrets_path() -> Path:
    return _data_dir() / SECRETS_FILENAME


def account_data_dir(account_id: str) -> Path:
    """账户独立数据目录：持仓、挂单意图、策略版本、标的池与风控参数各自隔离。"""
    return _data_dir() / "accounts" / account_id


# ---- 文件读写 ---------------------------------------------------------------

def _atomic_write(path: Path, content: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"))


# ---- 加密凭证 ---------------------------------------------------------------

def _fernet(create: bool = False):
    from cryptography.fernet import Fernet
    from astra_gateway.secrets import KEY_FILE

    if not KEY_FILE.exists():
        if not create:
            return None
        _atomic_write(KEY_FILE, Fernet.generate_key())
    return Fernet(KEY_FILE.read_bytes().strip())


def _load_secrets(strict: bool = False) -> dict[str, dict[str, str]]:
    path = secrets_path()
    if not path.exists():
        return {}
    fernet = _fernet(create=False)
    if fernet is None:
        if strict:
            raise TradingAccountError("凭证库存在但密钥文件缺失，拒绝以空库覆盖")
        return {}
    try:
        payload = json.loads(fernet.decrypt(path.read_bytes()).decode("utf-8"))
    except Exception as exc:  # InvalidToken / 损坏
        if strict:
            raise TradingAccountError(f"账户凭证库无法解密：{exc.__class__.__name__}") from exc
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(k): {str(f): str(v) for f, v in (rec or {}).items()} for k, rec in payload.items() if isinstance(rec, dict)}


def _save_secrets(payload: Mapping[str, Mapping[str, str]]) -> None:
    fernet = _fernet(create=True)
    assert fernet is not None
    data = {str(k): dict(v) for k, v in payload.items() if v}
    cipher = fernet.encrypt(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    _atomic_write(secrets_path(), cipher)


def load_credentials(account_id: str) -> dict[str, str]:
    record = _load_secrets().get(account_id) or {}
    return {
        "api_key": str(record.get("api_key") or ""),
        "secret_key": str(record.get("secret_key") or ""),
        "passphrase": str(record.get("passphrase") or ""),
    }


def set_credentials(account_id: str, *, api_key: str = "", secret_key: str = "", passphrase: str = "") -> None:
    """写凭证；空字段表示保留原值（与后台“留空不修改”的交互一致）。"""
    secrets = _load_secrets(strict=True)
    current = dict(secrets.get(account_id) or {})
    for field, value in (("api_key", api_key), ("secret_key", secret_key), ("passphrase", passphrase)):
        if str(value or "").strip():
            current[field] = str(value).strip()
    if current:
        secrets[account_id] = current
    else:
        secrets.pop(account_id, None)
    _save_secrets(secrets)


def _clear_credentials(account_id: str) -> None:
    secrets = _load_secrets(strict=True)
    if secrets.pop(account_id, None) is not None:
        _save_secrets(secrets)


def fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()[:12] if api_key else ""


# ---- 注册表 -----------------------------------------------------------------

def _load_registry() -> dict[str, Any]:
    payload = _read_json(registry_path(), {})
    if not isinstance(payload, dict):
        payload = {}
    accounts = payload.get("accounts")
    if not isinstance(accounts, list):
        accounts = []
    return {"version": 1, "accounts": [a for a in accounts if isinstance(a, dict) and a.get("id")]}


def _save_registry(registry: Mapping[str, Any]) -> None:
    _write_json(registry_path(), {"version": 1, "accounts": list(registry.get("accounts") or [])})


def _require_id(account_id: str) -> str:
    account_id = str(account_id or "").strip()
    if not ACCOUNT_ID_RE.match(account_id):
        raise TradingAccountError("账户 ID 仅允许字母、数字、下划线和短横线（3-40 位）")
    return account_id


def _find(registry: Mapping[str, Any], account_id: str) -> dict[str, Any] | None:
    for account in registry.get("accounts") or []:
        if account.get("id") == account_id:
            return account
    return None


def _public(account: Mapping[str, Any]) -> dict[str, Any]:
    account_id = str(account.get("id") or "")
    creds = load_credentials(account_id)
    view = dict(account)
    view.pop("secret_key", None)
    # owner 是内部归属标识，不回显给前端（用户与管理员都不需要）。
    view.pop("owner", None)
    view["has_credentials"] = bool(creds["api_key"] and creds["secret_key"])
    view["fingerprint"] = fingerprint(creds["api_key"])
    view["data_dir"] = str(account_data_dir(account_id))
    return view


def _owned_by(account: Mapping[str, Any], owner: str | int | None) -> bool:
    """归属判定：``owner=None`` 表示不过滤（管理员视角）；否则必须精确匹配。

    无 ``owner`` 字段的历史账户归属系统，普通用户看不到也改不了。
    """
    if owner is None:
        return True
    return str(account.get("owner") or "") == str(owner)


def list_accounts(owner: str | int | None = None) -> list[dict[str, Any]]:
    return [_public(a) for a in _load_registry()["accounts"] if _owned_by(a, owner)]


def get_account(account_id: str, owner: str | int | None = None) -> dict[str, Any] | None:
    account = _find(_load_registry(), str(account_id or "").strip())
    if account is None or not _owned_by(account, owner):
        return None
    return _public(account)


def count_accounts(owner: str | int) -> int:
    return sum(1 for a in _load_registry()["accounts"] if _owned_by(a, owner))


def create_account(*, name: str, venue: str, environment: str = "demo", enabled: bool = True,
                   api_key: str = "", secret_key: str = "", passphrase: str = "",
                   seed_data: bool = True, owner: str | int | None = None) -> dict[str, Any]:
    name = str(name or "").strip()
    if not name:
        raise TradingAccountError("账户名称不能为空")
    venue = str(venue or "").strip().lower()
    if not venue:
        raise TradingAccountError("交易所不能为空")
    environment = str(environment or "demo").strip().lower()
    if environment not in ALLOWED_ENVIRONMENTS:
        raise TradingAccountError(f"环境必须是 {sorted(ALLOWED_ENVIRONMENTS)} 之一")
    if not api_key or not secret_key:
        raise TradingAccountError("API Key 与 Secret 不能为空")

    registry = _load_registry()
    account_id = f"acc_{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    record = {
        "id": account_id,
        "name": name,
        "venue": venue,
        "environment": environment,
        "enabled": bool(enabled),
        "created_at": now,
        "updated_at": now,
    }
    if owner is not None:
        record["owner"] = str(owner)
    registry["accounts"].append(record)
    _save_registry(registry)
    try:
        set_credentials(account_id, api_key=api_key, secret_key=secret_key, passphrase=passphrase)
        if seed_data:
            seed_account_data_dir(account_id)
    except Exception:
        registry["accounts"] = [a for a in registry["accounts"] if a.get("id") != account_id]
        _save_registry(registry)
        raise
    return _public(record)


def update_account(account_id: str, *, name: str | None = None, venue: str | None = None,
                   environment: str | None = None, enabled: bool | None = None,
                   api_key: str = "", secret_key: str = "", passphrase: str = "",
                   owner: str | int | None = None) -> dict[str, Any]:
    account_id = _require_id(account_id)
    registry = _load_registry()
    record = _find(registry, account_id)
    if record is None or not _owned_by(record, owner):
        raise TradingAccountError("账户不存在")
    if name is not None:
        name = str(name).strip()
        if not name:
            raise TradingAccountError("账户名称不能为空")
        record["name"] = name
    if venue is not None:
        venue = str(venue).strip().lower()
        if not venue:
            raise TradingAccountError("交易所不能为空")
        record["venue"] = venue
    if environment is not None:
        environment = str(environment).strip().lower()
        if environment not in ALLOWED_ENVIRONMENTS:
            raise TradingAccountError(f"环境必须是 {sorted(ALLOWED_ENVIRONMENTS)} 之一")
        record["environment"] = environment
    if enabled is not None:
        record["enabled"] = bool(enabled)
    record["updated_at"] = int(time.time())
    _save_registry(registry)
    if api_key or secret_key or passphrase:
        set_credentials(account_id, api_key=api_key, secret_key=secret_key, passphrase=passphrase)
    return _public(record)


def delete_account(account_id: str, *, remove_data: bool = False, owner: str | int | None = None) -> bool:
    account_id = _require_id(account_id)
    registry = _load_registry()
    record = _find(registry, account_id)
    if record is None or not _owned_by(record, owner):
        return False
    before = len(registry["accounts"])
    registry["accounts"] = [a for a in registry["accounts"] if a.get("id") != account_id]
    if len(registry["accounts"]) == before:
        return False
    _save_registry(registry)
    _clear_credentials(account_id)
    if remove_data:
        shutil.rmtree(account_data_dir(account_id), ignore_errors=True)
    return True


# ---- 运行期接入 -------------------------------------------------------------

def runtime_overrides(account_id: str, owner: str | int | None = None) -> dict[str, str] | None:
    """返回该账户的交易身份（交易所/环境/凭证）；未配置凭证时返回 None。"""
    account = _find(_load_registry(), str(account_id or "").strip())
    if account is None or not _owned_by(account, owner):
        return None
    creds = load_credentials(account["id"])
    if not creds["api_key"] or not creds["secret_key"]:
        return None
    return {
        "account_id": account["id"],
        "name": str(account.get("name") or account["id"]),
        "venue": str(account.get("venue") or "").strip().lower(),
        "mode": str(account.get("environment") or "demo").strip().lower(),
        "api_key": creds["api_key"],
        "secret_key": creds["secret_key"],
        "passphrase": creds["passphrase"],
    }


def seed_account_data_dir(account_id: str) -> None:
    """把主数据目录的账户级配置拷入新账户数据目录（一次性初值，之后各自独立）。"""
    source = _data_dir()
    target = account_data_dir(account_id)
    target.mkdir(parents=True, exist_ok=True)
    for filename in SEED_FILES:
        src = source / filename
        dst = target / filename
        if src.exists() and src.is_file() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass
