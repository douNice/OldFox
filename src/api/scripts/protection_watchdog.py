"""30-second cloud protection watchdog daemon (Phase 2B).

Independently repairs uncovered open positions (for example between 15-minute
trader cycles when an entry limit order fills or an OKX leg partially fills)
and renews expiring cloud protection orders (such as Gate 7-day price orders)
strictly replace-then-cancel while remapping ``tracker["leg_algo_ids"]``.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from astra_backend.file_locks import NonBlockingFileLock
from astra_backend.math_utils import safe_float
from astra_backend.time_utils import to_seconds
from scripts.trader.cloud_protection import (
    _extract_new_algo_id,
    _live_exit_legs,
    _live_oco_coverage,
    _remap_leg_algo_ids,
    ensure_cloud_position_protection,
)
from scripts.trader.venue_protection import DEFAULT_RENEW_WITHIN_S, _expiry

DATA_DIR = ROOT / "data"
WATCHDOG_LOCK_FILE = DATA_DIR / ".protection_watchdog.lock"
WATCHDOG_STATE_FILE = DATA_DIR / "protection_watchdog_state.json"
POSITION_TRACKER_FILE = DATA_DIR / "position_trackers.json"

__all__ = [
    "WATCHDOG_LOCK_FILE",
    "WATCHDOG_STATE_FILE",
    "POSITION_TRACKER_FILE",
    "run_protection_watchdog",
    "main",
]


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_json_dict(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _find_tracker(
    trackers: Dict[str, Any],
    inst_id: str,
    pos_side: str,
) -> Optional[Dict[str, Any]]:
    for key in (f"{inst_id}_{pos_side}", f"{inst_id}:{pos_side}", inst_id):
        row = trackers.get(key)
        if isinstance(row, dict):
            r_side = str(row.get("posSide") or pos_side).lower()
            if r_side in (pos_side, "net", ""):
                return row
    return None


def _row_expiry_seconds(row: Dict[str, Any]) -> Optional[float]:
    for key in ("expireTime", "expire_time"):
        raw_val = row.get(key)
        if raw_val not in (None, "", 0, "0"):
            num = safe_float(raw_val, 0.0)
            if num > 0:
                sec = to_seconds(num)
                if sec is not None and sec > 1e9:
                    return float(sec)
    expires_at, _ = _expiry(row)
    return float(expires_at) if expires_at is not None else None


def _resolve_tp_sl_targets(
    tracker: Optional[Dict[str, Any]],
    algos: Iterable[Dict[str, Any]],
    pos_side: str,
) -> Tuple[float, float, Optional[float]]:
    t = tracker or {}
    # tracker 里止盈/止损字段随写入路径不同而不同（takeProfitPx / tpPx / tp2Px；
    # initialStopPx / trailingStopPx）。只认一种名字会让看护程序"能看见缺口却补不上腿"。
    tp_px = 0.0
    for key in ("takeProfitPx", "tp2Px", "tpPx"):
        tp_px = safe_float(t.get(key), 0.0)
        if tp_px > 0:
            break
    sl_px = 0.0
    for key in ("stopLossPx", "trailingStopPx", "initialStopPx", "slPx"):
        sl_px = safe_float(t.get(key), 0.0)
        if sl_px > 0:
            break
    tp1_raw = t.get("scale_out_tp")
    tp1_px = safe_float(tp1_raw, 0.0) if tp1_raw not in (None, "", 0) else 0.0
    if tp_px <= 0 or sl_px <= 0:
        for row in algos:
            if str(row.get("posSide") or pos_side).lower() not in (pos_side, "net"):
                continue
            if tp_px <= 0:
                tp_px = safe_float(row.get("tpTriggerPx"), 0.0)
            if sl_px <= 0:
                sl_px = safe_float(row.get("slTriggerPx"), 0.0)
    return tp_px, sl_px, (tp1_px if tp1_px > 0 else None)


def _call_ensure_protection(
    ensure_fn: Callable[..., Tuple[bool, str]],
    inst_id: str,
    pos_side: str,
    pos_sz: float,
    tp_px: float,
    sl_px: float,
    *,
    tp1_px: Optional[float],
    tracker: Optional[Dict[str, Any]],
    simulated: bool,
) -> Tuple[bool, str]:
    candidates: Dict[str, Any] = {
        "tp1_px": tp1_px,
        "legs_state": tracker,
        "simulated": simulated,
        "split_enabled": bool(tp1_px and tracker and tracker.get("scale_out_phase", 0) == 0),
        "reconcile_stop": True,
    }
    try:
        sig = inspect.signature(ensure_fn)
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        kwargs = (
            candidates
            if has_var_kw
            else {k: v for k, v in candidates.items() if k in sig.parameters}
        )
    except (TypeError, ValueError):
        kwargs = {}
    return ensure_fn(inst_id, pos_side, pos_sz, tp_px, sl_px, **kwargs)


def _remap_after_renewal(
    tracker: Optional[Dict[str, Any]],
    row: Dict[str, Any],
    resp_item: Dict[str, Any],
    old_id: str,
    new_id: str,
) -> None:
    if not isinstance(tracker, dict):
        return
    leg_map = tracker.get("leg_algo_ids")
    if not isinstance(leg_map, dict):
        return
    # Remap specific sub-legs BEFORE the composite old_id ("sl|tp") so a combined
    # match cannot overwrite sub-leg entries before role-specific remapping runs.
    old_sl_id = str(row.get("slAlgoId") or "")
    new_sl_id = str(resp_item.get("slAlgoId") or "")
    if old_sl_id and new_sl_id:
        _remap_leg_algo_ids(leg_map, old_sl_id, new_sl_id, role="sl")
    old_tp_id = str(row.get("tpAlgoId") or "")
    new_tp_id = str(resp_item.get("tpAlgoId") or "")
    if old_tp_id and new_tp_id:
        _remap_leg_algo_ids(leg_map, old_tp_id, new_tp_id, role="tp")
    if "|" in old_id and "|" in new_id:
        old_sl, old_tp = old_id.split("|", 1)
        new_sl, new_tp = new_id.split("|", 1)
        _remap_leg_algo_ids(leg_map, old_sl, new_sl, role="sl")
        _remap_leg_algo_ids(leg_map, old_tp, new_tp, role="tp")
    _remap_leg_algo_ids(leg_map, old_id, new_id)


def _renew_expiring_leg(
    okx_rest_mod: Any,
    inst_id: str,
    pos_side: str,
    pos_sz: float,
    row: Dict[str, Any],
    tracker: Optional[Dict[str, Any]],
) -> Tuple[bool, str]:
    old_id = str(row.get("algoId") or row.get("slAlgoId") or row.get("tpAlgoId") or "").strip()
    if not old_id:
        return False, "missing_algo_id"

    sl_px = safe_float(row.get("slTriggerPx"), 0.0)
    tp_px = safe_float(row.get("tpTriggerPx"), 0.0)
    ord_type = str(row.get("ordType") or "").lower()
    if ord_type == "oco":
        if tp_px <= 0:
            tp_px = safe_float((tracker or {}).get("takeProfitPx"), 0.0)
        if sl_px <= 0:
            sl_px = safe_float((tracker or {}).get("stopLossPx"), 0.0)
    if sl_px <= 0 and tp_px <= 0:
        return False, f"missing_trigger_px:{old_id}"

    close_side = "sell" if pos_side == "long" else "buy"
    leg_sz = safe_float(row.get("sz") or row.get("actualSz"), 0.0) or pos_sz

    # Replace first; never cancel the live leg if placing the replacement fails.
    try:
        resp = okx_rest_mod.place_algo_oco(
            inst_id,
            close_side,
            leg_sz,
            pos_side=pos_side,
            tp_trigger_px=tp_px if tp_px > 0 else "",
            sl_trigger_px=sl_px if sl_px > 0 else "",
        )
    except Exception as exc:
        return False, f"replace_error:{old_id}:{type(exc).__name__}"

    if not isinstance(resp, list) or not resp or not isinstance(resp[0], dict):
        return False, f"replace_empty:{old_id}"
    s_code = resp[0].get("sCode")
    if s_code not in (None, "", "0", 0):
        return False, f"replace_rejected:{old_id}:sCode={s_code}"

    new_id = _extract_new_algo_id(resp, old_id) or str(resp[0].get("algoId") or "").strip()
    if not new_id or new_id == old_id:
        return False, f"replace_missing_new_id:{old_id}"

    try:
        okx_rest_mod.cancel_algo_orders([{"instId": inst_id, "algoId": old_id}], inst_id=inst_id)
    except Exception as exc:
        _remap_after_renewal(tracker, row, resp[0], old_id, new_id)
        return False, f"cancel_old_error:{old_id}->{new_id}:{type(exc).__name__}"

    _remap_after_renewal(tracker, row, resp[0], old_id, new_id)
    return True, f"renewed:{old_id}->{new_id}"


def _collect_exit_legs(
    rows: Iterable[Dict[str, Any]],
    pos_side: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """把 OCO/单腿行拆成 (SL 腿列表, TP 腿列表)，每项 {id, px, sz, cTime}。"""
    sl_legs: List[Dict[str, Any]] = []
    tp_legs: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("posSide") or "net").lower() not in (pos_side, "net"):
            continue
        if str(row.get("state") or "live").lower() not in ("live", "effective", "open", "active"):
            continue
        is_oco = str(row.get("ordType") or "").lower() == "oco"
        for kind, bucket in (("sl", sl_legs), ("tp", tp_legs)):
            leg_id = str(row.get(kind + "AlgoId") or "")
            if not leg_id and not is_oco:
                leg_id = str(row.get("algoId") or "")
            px = safe_float(row.get(kind + "TriggerPx"), 0.0)
            sz = safe_float(row.get("sz") or row.get("actualSz"), 0.0)
            if leg_id and px > 0 and sz > 0:
                bucket.append({
                    "id": leg_id,
                    "px": px,
                    "sz": sz,
                    "cTime": safe_float(row.get("cTime"), 0.0),
                })
    return sl_legs, tp_legs


def _dedupe_excess_legs(
    okx_rest_mod: Any,
    all_algos: Iterable[Dict[str, Any]],
    positions: Iterable[Dict[str, Any]],
) -> Tuple[List[str], List[str]]:
    """回收"超额覆盖"的重复保护腿（只保留最新、恰好覆盖持仓的那几条）。

    历史成因：读取层漏判部分张数腿 → 每轮都以为裸奔 → 反复补全仓 OCO，
    再被分腿逻辑"先挂后撤"撤掉，Gate 侧价格委托条数被无谓消耗直至触顶。
    这里按"最新优先累加到持仓量"保留，其余全部撤销，避免继续占额度。
    """
    live: Dict[Tuple[str, str], float] = {}
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        inst = str(pos.get("instId") or "").strip()
        side = str(pos.get("posSide") or "").strip().lower()
        sz = abs(safe_float(pos.get("pos"), 0.0))
        if inst and side in ("long", "short") and sz > 0:
            live[(inst, side)] = sz

    surplus: List[str] = []
    errors: List[str] = []
    for (inst, side), pos_sz in live.items():
        rows = [r for r in all_algos if str(r.get("instId") or "") == inst]
        sl_legs, tp_legs = _collect_exit_legs(rows, side)
        for legs in (sl_legs, tp_legs):
            total = sum(leg["sz"] for leg in legs)
            if total <= pos_sz * 1.2 - 1e-9:
                continue                      # 没有明显重复，保持原样
            legs.sort(key=lambda leg: (leg["cTime"], leg["id"]), reverse=True)
            covered = 0.0
            for leg in legs:
                if covered >= pos_sz - 1e-9:
                    surplus.append(leg["id"])
                else:
                    covered += leg["sz"]
    if surplus:
        try:
            okx_rest_mod.cancel_algo_orders(surplus[:20])
        except Exception as exc:
            return [], [f"dedupe_failed:{type(exc).__name__}:{exc}"]
    return surplus, errors


def run_protection_watchdog(
    *,
    okx_rest_mod: Any = None,
    load_trackers_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    save_trackers_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
    ensure_protection_fn: Optional[Callable[..., Tuple[bool, str]]] = None,
    now_s: Optional[float] = None,
    renew_within_s: float = DEFAULT_RENEW_WITHIN_S,
    state_path: Optional[str | Path] = None,
    tracker_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Check open SWAP positions for coverage gaps and expiring protection legs."""
    now_ts = float(now_s if now_s is not None else time.time())
    st_path = Path(state_path) if state_path else WATCHDOG_STATE_FILE
    tr_path = Path(tracker_path) if tracker_path else POSITION_TRACKER_FILE

    if okx_rest_mod is None:
        from scripts import okx_rest as okx_rest_mod  # type: ignore[assignment]

    trackers = (
        dict(load_trackers_fn())
        if load_trackers_fn is not None
        else _load_json_dict(tr_path)
    )
    if ensure_protection_fn is None:
        def _default_ensure(
            inst_id: str,
            pos_side: str,
            size: float,
            tp_px: float,
            sl_px: float,
            *,
            tp1_px: Any = None,
            legs_state: Any = None,
            simulated: bool = False,
            split_enabled: bool = True,
            reconcile_stop: bool = True,
        ) -> Tuple[bool, str]:
            return ensure_cloud_position_protection(
                inst_id,
                pos_side,
                size,
                tp_px,
                sl_px,
                okx_rest=okx_rest_mod,
                _live_oco_coverage=lambda rows, side: _live_oco_coverage(
                    rows, side, _float_or_zero=lambda v: safe_float(v, 0.0)
                ),
                tp1_px=tp1_px,
                legs_state=legs_state,
                simulated=simulated,
                split_enabled=split_enabled,
                reconcile_stop=reconcile_stop,
            )

        ensure_fn = _default_ensure
    else:
        ensure_fn = ensure_protection_fn

    try:
        from scripts.okx_runtime import current_environment
        simulated = current_environment().mode == "demo"
    except Exception:
        simulated = True

    positions = okx_rest_mod.positions(inst_type="SWAP") or []
    try:
        all_algos = okx_rest_mod.pending_algo_orders(inst_id=None, inst_type="SWAP") or []
    except TypeError:
        all_algos = okx_rest_mod.pending_algo_orders() or []
    except Exception:
        all_algos = []

    repaired: List[Dict[str, Any]] = []
    renewed: List[Dict[str, Any]] = []
    warnings: List[str] = []
    errors: List[str] = []
    checked = 0
    trackers_dirty = False
    renewed_ids: set[str] = set()

    # 先回收超额重复腿：读取层历史上漏判过部分张数腿，导致同标的堆积多套 OCO。
    # 不先清理会让覆盖率恒 >100%，且 Gateway 价格委托条数额度被白白占满。
    deduped, dedupe_errors = _dedupe_excess_legs(okx_rest_mod, all_algos, positions)
    errors.extend(dedupe_errors)
    if deduped:
        gone = set(deduped)
        all_algos = [
            r for r in all_algos
            if not any(str(r.get(k) or "") in gone
                       for k in ("algoId", "slAlgoId", "tpAlgoId"))
        ]

    for pos in positions:
        if not isinstance(pos, dict):
            continue
        inst_id = str(pos.get("instId") or "").strip()
        pos_sz = abs(safe_float(pos.get("pos"), 0.0))
        if not inst_id or pos_sz <= 0:
            continue
        checked += 1
        pos_side = str(pos.get("posSide") or "").strip().lower()
        if pos_side not in ("long", "short"):
            pos_side = "long" if safe_float(pos.get("pos"), 0.0) >= 0 else "short"

        if all_algos:
            pos_algos = [r for r in all_algos if str(r.get("instId") or inst_id) == inst_id]
        else:
            try:
                pos_algos = okx_rest_mod.pending_algo_orders(inst_id, inst_type="SWAP") or []
            except Exception:
                pos_algos = []

        tracker = _find_tracker(trackers, inst_id, pos_side)
        tp_legs = _live_exit_legs(pos_algos, pos_side, "tp")
        sl_legs = _live_exit_legs(pos_algos, pos_side, "sl")
        tp_cov = sum(sz for _, sz, _ in tp_legs.values())
        sl_cov = sum(sz for _, sz, _ in sl_legs.values())
        threshold = pos_sz * 0.999

        if sl_cov < threshold or tp_cov < threshold:
            tp_px, sl_px, tp1_px = _resolve_tp_sl_targets(tracker, pos_algos, pos_side)
            if tp_px > 0 and sl_px > 0:
                ok, detail = _call_ensure_protection(
                    ensure_fn,
                    inst_id,
                    pos_side,
                    pos_sz,
                    tp_px,
                    sl_px,
                    tp1_px=tp1_px,
                    tracker=tracker,
                    simulated=simulated,
                )
                if ok:
                    repaired.append({
                        "instId": inst_id,
                        "posSide": pos_side,
                        "pos": pos_sz,
                        "sl_cov": sl_cov,
                        "tp_cov": tp_cov,
                        "detail": detail,
                    })
                    trackers_dirty = True
                else:
                    errors.append(f"repair_failed:{inst_id}:{pos_side}:{detail}")
            else:
                warnings.append(f"uncovered_missing_targets:{inst_id}:{pos_side}")

        for row in pos_algos:
            if not isinstance(row, dict):
                continue
            if str(row.get("state") or "live").lower() not in ("live", "effective", "open", "active"):
                continue
            if str(row.get("posSide") or pos_side).lower() not in (pos_side, "net"):
                continue
            algo_id = str(row.get("algoId") or row.get("slAlgoId") or row.get("tpAlgoId") or "").strip()
            if not algo_id or algo_id in renewed_ids:
                continue
            exp_s = _row_expiry_seconds(row)
            if exp_s is None:
                continue
            remaining_s = exp_s - now_ts
            if remaining_s <= float(renew_within_s):
                ok, detail = _renew_expiring_leg(
                    okx_rest_mod, inst_id, pos_side, pos_sz, row, tracker,
                )
                if ok:
                    renewed_ids.add(algo_id)
                    renewed.append({
                        "instId": inst_id,
                        "posSide": pos_side,
                        "algoId": algo_id,
                        "remaining_s": round(remaining_s, 1),
                        "detail": detail,
                    })
                    trackers_dirty = True
                else:
                    errors.append(f"renew_failed:{inst_id}:{pos_side}:{detail}")

    # 清理幽灵保护单：标的已无持仓、价格委托还挂着 → 白占 Gate 的委托条数额度，
    # 挤掉后续新仓的保护腿（OrderOverLimit），因此每个看护周期强制回收。
    held = {
        str(p.get("instId") or "").strip()
        for p in positions
        if isinstance(p, dict) and abs(safe_float(p.get("pos"), 0.0)) > 0
    }
    orphan_ids: List[str] = []
    for row in all_algos or []:
        if not isinstance(row, dict):
            continue
        inst = str(row.get("instId") or "").strip()
        if not inst or inst in held:
            continue
        if str(row.get("state") or "live").lower() not in ("live", "effective", "open", "active"):
            continue
        for aid in str(row.get("algoId") or row.get("slAlgoId") or row.get("tpAlgoId") or "").split("|"):
            aid = aid.strip()
            if aid and aid not in orphan_ids:
                orphan_ids.append(aid)
    purged: List[str] = []
    if orphan_ids:
        try:
            okx_rest_mod.cancel_algo_orders(orphan_ids[:20])
            purged = orphan_ids
        except Exception as exc:
            errors.append(f"orphan_purge_failed:{exc}")

    if trackers_dirty:
        if save_trackers_fn is not None:
            save_trackers_fn(trackers)
        else:
            _atomic_write_json(tr_path, trackers)

    report = {
        "ts": int(now_ts),
        "checked_positions": checked,
        "repaired": repaired,
        "renewed": renewed,
        "deduped": deduped,
        "purged_orphans": purged,
        "warnings": warnings,
        "errors": errors,
    }
    _atomic_write_json(st_path, report)
    return report


def main() -> int:
    lock = NonBlockingFileLock(WATCHDOG_LOCK_FILE)
    if not lock.try_acquire():
        return 0
    try:
        report = run_protection_watchdog()
        if report["repaired"] or report["renewed"] or report["errors"]:
            print(
                f"[ProtectionWatchdog] checked={report['checked_positions']} "
                f"repaired={len(report['repaired'])} renewed={len(report['renewed'])} "
                f"errors={len(report['errors'])}"
            )
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
