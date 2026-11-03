"""参数版本：配置 → 参数字典、生效参数应用、model_params 读写。"""

from __future__ import annotations

import datetime as dt
import json
from copy import deepcopy
from typing import Any

import pandas as pd

DEFAULT_VERSION = "default"

PARAM_COLS = ["version", "params_json", "scope", "status", "created_at"]


def params_from_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """从配置生成完整参数字典（作为校准基线）。"""
    strategies: dict[str, dict[str, Any]] = {}
    for name, params in (cfg.get("strategies") or {}).items():
        strategies[name] = {
            "enabled": bool(params.get("enabled", True)),
            "score_min": float(params.get("score_min", 60.0)),
            "top_n": int(params.get("top_n", 5)),
            "stop": float(params.get("stop", -0.05)),
            "target": float(params.get("target", 0.10)),
            "max_hold": int(params.get("max_hold", 5)),
        }
    return {
        "strategies": strategies,
        "stage_position_cap": {
            str(k): float(v) for k, v in (cfg.get("risk", {}).get("stage_position_cap") or {}).items()
        },
        "stage_weights": {},
        "meta": {"source": "config", "created_at": dt.datetime.now().isoformat(timespec="seconds")},
    }


def apply_params(cfg: dict[str, Any], params: dict[str, Any] | None) -> dict[str, Any]:
    """把参数版本覆盖到配置副本；不修改原 cfg。"""
    out = deepcopy(cfg)
    if not params:
        return out
    out.setdefault("strategies", {})
    for name, values in (params.get("strategies") or {}).items():
        target = out["strategies"].setdefault(name, {})
        target.update(deepcopy(values))
    out.setdefault("risk", {})
    caps = out["risk"].setdefault("stage_position_cap", {})
    caps.update({str(k): float(v) for k, v in (params.get("stage_position_cap") or {}).items()})
    out["model"] = {"stage_weights": deepcopy(params.get("stage_weights") or {})}
    return out


def next_version(db, as_of: str) -> str:
    base = "v" + str(as_of)[:10].replace("-", "")
    existing = db.query("SELECT version FROM model_params WHERE version LIKE ?", (base + "%",))
    if existing.empty:
        return base
    n = 1
    while True:
        candidate = f"{base}_{n}"
        if candidate not in set(existing["version"].astype(str)):
            return candidate
        n += 1


def active_version(db) -> str:
    version = db.get_state("active_param_version")
    if version:
        return version
    df = db.query("SELECT version FROM model_params WHERE status = 'active' ORDER BY created_at DESC, version DESC LIMIT 1")
    return "" if df.empty else str(df.iloc[0]["version"])


def load_params(db, version: str | None = None) -> dict[str, Any] | None:
    version = version if version is not None else active_version(db)
    if not version or version == DEFAULT_VERSION:
        return None
    df = db.query("SELECT params_json FROM model_params WHERE version = ?", (version,))
    if df.empty:
        return None
    try:
        data = json.loads(str(df.iloc[0]["params_json"]))
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def active_params(db, cfg: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """返回 (版本, 参数)；无生效版本时使用配置基线。"""
    version = active_version(db)
    params = load_params(db, version) if version else None
    if params is None:
        return DEFAULT_VERSION, params_from_config(cfg)
    return version, params


def save_version(
    db,
    version: str,
    params: dict[str, Any],
    status: str = "active",
    scope: str = "global",
    created_at: str | None = None,
) -> None:
    """写入参数版本；status=active 时把旧 active 置为 superseded。"""
    now = created_at or dt.datetime.now().isoformat(timespec="seconds")
    if status == "active":
        db.execute("UPDATE model_params SET status = 'superseded' WHERE status = 'active' AND version <> ?", (version,))
    row = {
        "version": version,
        "params_json": json.dumps(params, ensure_ascii=False, default=str),
        "scope": scope,
        "status": status,
        "created_at": now,
    }
    db.upsert("model_params", pd.DataFrame([row]), PARAM_COLS)
    if status == "active":
        db.set_state("active_param_version", version, now)


def list_versions(db, limit: int = 20) -> pd.DataFrame:
    return db.query(
        "SELECT version, scope, status, created_at FROM model_params ORDER BY created_at DESC, version DESC LIMIT ?",
        (int(limit),),
    )
