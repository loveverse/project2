"""策略版本：保存策略 + 参数 + 绩效快照，支持启用、锁定与回滚。

版本状态：candidate（候选）、active（生效）、archived（历史）。
pinned 版本由用户锁定，自动校准不得覆盖或停用。
"""

from __future__ import annotations

import datetime as dt
import json
from copy import deepcopy
from typing import Any

import pandas as pd

from qd.learn.params import params_from_config
from qd.strategies.profiles import DEFAULT_PROFILE, resolve_strategy_profile

VERSION_COLS = [
    "version", "profile", "label", "params_json", "metrics_json",
    "source", "status", "pinned", "note", "created_at",
]
CALIB_COLS = [
    "calib_id", "version", "created_at", "old_json", "new_json",
    "basis", "samples", "shadow_json", "mode", "rollback_version",
]


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, (dict, list)) else default


def _record(row: dict) -> dict:
    """清理 NaN，避免 JSON 序列化失败。"""
    out: dict[str, Any] = {}
    for key, value in (row or {}).items():
        if isinstance(value, float) and value != value:
            value = None
        out[key] = value
    return out


def _version_row(row: dict) -> dict:
    out = _record(row)
    out["params"] = _loads(out.pop("params_json", None), {})
    out["metrics"] = _loads(out.pop("metrics_json", None), {})
    out["pinned"] = bool(out.get("pinned"))
    return out


def next_version(db, as_of: str) -> str:
    """生成 sv_YYYYMMDD 版本号；同日重复时追加 _1/_2。"""
    base = "sv_" + str(as_of or "")[:10].replace("-", "")
    existing = db.query("SELECT version FROM strategy_versions WHERE version LIKE ?", (base + "%",))
    names = set() if existing.empty else set(existing["version"].astype(str))
    if base not in names:
        return base
    n = 1
    while f"{base}_{n}" in names:
        n += 1
    return f"{base}_{n}"


def save_version(
    db,
    version: str,
    profile: str,
    label: str,
    params: dict[str, Any],
    metrics: dict[str, Any],
    source: str = "manual",
    note: str = "",
    status: str = "candidate",
    pinned: bool = False,
) -> int:
    """写入策略版本；已锁定（pinned）的同名版本不会被覆盖，返回 0。"""
    version = str(version or "").strip()
    if not version:
        return 0
    current = db.query("SELECT pinned FROM strategy_versions WHERE version = ?", (version,))
    if not current.empty and bool(current.iloc[0]["pinned"]):
        return 0
    now = _now()
    row = {
        "version": version,
        "profile": str(profile or DEFAULT_PROFILE),
        "label": str(label or profile or version),
        "params_json": json.dumps(params or {}, ensure_ascii=False, default=str),
        "metrics_json": json.dumps(metrics or {}, ensure_ascii=False, default=str),
        "source": str(source or "manual"),
        "status": str(status or "candidate"),
        "pinned": bool(pinned),
        "note": str(note or ""),
        "created_at": now,
    }
    # 生效版本切换时把旧 active 归档；用户锁定的旧 active 保持生效，pinned 标记不变
    if row["status"] == "active":
        db.execute(
            "UPDATE strategy_versions SET status = 'archived' "
            "WHERE status = 'active' AND version <> ? AND COALESCE(pinned, FALSE) = FALSE",
            (version,),
        )
    db.upsert("strategy_versions", pd.DataFrame([row]), VERSION_COLS)
    if row["status"] == "active":
        db.set_state("active_strategy_version", version, now)
    return 1


def list_versions(db, limit: int = 50) -> list[dict]:
    df = db.query(
        "SELECT * FROM strategy_versions ORDER BY created_at DESC, version DESC LIMIT ?",
        (int(limit),),
    )
    if df.empty:
        return []
    return [_version_row(row) for row in df.to_dict("records")]


def get_version(db, version: str) -> dict:
    if not version:
        return {}
    df = db.query("SELECT * FROM strategy_versions WHERE version = ?", (str(version),))
    if df.empty:
        return {}
    return _version_row(df.to_dict("records")[0])


def load_version_params(db, version: str) -> dict[str, Any] | None:
    """读取版本完整参数；不存在时返回 None。"""
    row = get_version(db, version)
    params = row.get("params")
    return params if isinstance(params, dict) and params else None


def active_strategy_version(db) -> str:
    """优先 sync_state，其次 status=active 的最新版本。"""
    state = db.get_state("active_strategy_version")
    if state:
        return str(state)
    df = db.query(
        "SELECT version FROM strategy_versions WHERE status = 'active' "
        "ORDER BY created_at DESC, version DESC LIMIT 1"
    )
    return "" if df.empty else str(df.iloc[0]["version"])


def _write_activate_log(
    db,
    version: str,
    old_params: dict,
    new_params: dict,
    basis: str,
    previous: str,
) -> None:
    now = _now()
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    row = {
        "calib_id": f"cal_{version}_version_activate_{stamp}",
        "version": version,
        "created_at": now,
        "old_json": json.dumps(old_params or {}, ensure_ascii=False, default=str),
        "new_json": json.dumps(new_params or {}, ensure_ascii=False, default=str),
        "basis": basis,
        "samples": 0,
        "shadow_json": json.dumps({"passed": True, "reason": "version_activate"}, ensure_ascii=False),
        "mode": "version_activate",
        "rollback_version": previous,
    }
    db.upsert("calibration_log", pd.DataFrame([row]), CALIB_COLS)


def activate_version(db, version: str, action: str = "启用") -> dict:
    """把目标版本置为 active，其余原 active 归档，并写入校准/变更记录。"""
    version = str(version or "").strip()
    target = get_version(db, version)
    if not target:
        return {"activated": False, "version": version, "reason": "版本不存在"}
    previous = active_strategy_version(db)
    now = _now()
    if previous and previous != version:
        db.execute(
            "UPDATE strategy_versions SET status = 'archived' WHERE version = ? AND status = 'active'",
            (previous,),
        )
    # 直接更新状态，避免覆盖参数快照；pinned 标记原样保留
    db.execute("UPDATE strategy_versions SET status = 'active' WHERE version = ?", (version,))
    db.set_state("active_strategy_version", version, now)
    old_params = load_version_params(db, previous) or {}
    basis = f"{action}策略版本 {version}（{target.get('label') or target.get('profile') or version}）"
    if previous:
        basis += f"；原版本 {previous}"
    _write_activate_log(db, version, old_params, target.get("params") or {}, basis, previous)
    return {
        "activated": True,
        "version": version,
        "previous": previous,
        "profile": str(target.get("profile") or ""),
        "label": str(target.get("label") or ""),
    }


def set_pinned(db, version: str, pinned: bool = True) -> dict:
    version = str(version or "").strip()
    df = db.query("SELECT version FROM strategy_versions WHERE version = ?", (version,))
    if df.empty:
        return {"version": version, "pinned": False, "updated": False}
    db.execute(
        "UPDATE strategy_versions SET pinned = ? WHERE version = ?", (bool(pinned), version)
    )
    return {"version": version, "pinned": bool(pinned), "updated": True}


def save_from_run(db, run_id: str, cfg: dict[str, Any], note: str = "", version: str | None = None) -> dict:
    """从已完成回测保存版本：以配置基线合并运行时的 strategies 参数。"""
    df = db.query("SELECT * FROM backtest_runs WHERE run_id = ?", (str(run_id),))
    if df.empty:
        raise ValueError(f"回测 {run_id} 不存在")
    run = _record(df.to_dict("records")[0])
    requested = str(run.get("strategy_profile") or (cfg or {}).get("strategy_profile") or DEFAULT_PROFILE)
    profile_name, profile = resolve_strategy_profile(cfg, requested)
    label = str(profile.get("label") or profile_name)

    base = params_from_config(cfg)
    run_params = _loads(run.get("params_json"), {})
    if isinstance(run_params, dict):
        strategies = base.setdefault("strategies", {})
        for name, values in run_params.items():
            if isinstance(values, dict):
                strategies.setdefault(str(name), {}).update(deepcopy(values))
            else:
                strategies[str(name)] = deepcopy(values)
    metrics = _loads(run.get("metrics_json"), {})
    as_of = str(run.get("created_at") or "")[:10] or dt.date.today().isoformat()
    name = str(version or "").strip() or next_version(db, as_of)
    saved = save_version(
        db, name, profile_name, label, base, metrics,
        source="manual", note=note, status="candidate",
    )
    return {"saved": bool(saved), "version": name, "profile": profile_name, "label": label}
