"""自适应校准编排：阶段画像 + 策略表现 → 参数建议 → 影子验证 → 生效/回滚。

所有统计只读取 as_of 及以前的行情与已实现成交；参数版本在成交时固化。
"""

from __future__ import annotations

import datetime as dt
import json
from copy import deepcopy
from typing import Any

import numpy as np
import pandas as pd

from qd.learn.guardrails import (
    clamp_params,
    enough_samples,
    equity_returns,
    locked,
    param_changes,
    regime_cap_multiplier,
    should_disable,
    should_rollback,
)
from qd.learn.params import (
    active_params,
    active_version,
    next_version,
    params_from_config,
    save_version,
)
from qd.learn.profile import build_stage_profile, persist_profile
from qd.learn.weights import mix_expectancy, stage_weight_profile

CALIB_COLS = [
    "calib_id", "version", "created_at", "old_json", "new_json",
    "basis", "samples", "shadow_json", "mode", "rollback_version",
]

AGGRESSIVE_STAGES = ("修复", "启动", "发酵", "高潮", "分歧", "混沌")


# ---------------------------------------------------------------------------
# 绩效统计
# ---------------------------------------------------------------------------
def _drawdown(returns: list[float]) -> float:
    if not returns:
        return 0.0
    equity = np.cumprod([1 + float(r) for r in returns])
    peak = np.maximum.accumulate(equity)
    return float(np.max(1 - equity / peak)) if peak.size else 0.0


def _stats(rows: list[dict]) -> dict[str, Any]:
    rets = [float(r.get("ret") or 0.0) for r in rows]
    if not rets:
        return {
            "trades": 0, "win_rate": 0.0, "expectancy": 0.0,
            "last10_trades": 0, "expectancy_last10": 0.0,
            "last20_trades": 0, "expectancy_last20": 0.0,
            "max_drawdown": 0.0,
        }
    ordered = sorted(rows, key=lambda r: str(r.get("sell_date") or ""))
    ordered_rets = [float(r.get("ret") or 0.0) for r in ordered]
    last10 = ordered_rets[-10:]
    last20 = ordered_rets[-20:]
    return {
        "trades": len(ordered_rets),
        "win_rate": round(sum(1 for x in ordered_rets if x > 0) / len(ordered_rets), 4),
        "expectancy": round(float(np.mean(ordered_rets)), 4),
        "last10_trades": len(last10),
        "expectancy_last10": round(float(np.mean(last10)), 4) if last10 else 0.0,
        "last20_trades": len(last20),
        "expectancy_last20": round(float(np.mean(last20)), 4) if last20 else 0.0,
        "max_drawdown": round(_drawdown(ordered_rets), 4),
    }


def strategy_performance(trades: list[dict], as_of: str | None = None) -> dict[str, Any]:
    """按策略、阶段统计已实现成交；只保留 as_of 前卖出的交易。"""
    cutoff = str(as_of)[:10] if as_of else ""
    rows = [t for t in (trades or []) if not cutoff or str(t.get("sell_date") or "")[:10] <= cutoff]
    by_strategy: dict[str, list[dict]] = {}
    by_stage: dict[str, dict[str, list[dict]]] = {}
    for row in rows:
        name = str(row.get("strategy") or "unknown")
        stage = str(row.get("stage") or "混沌")
        by_strategy.setdefault(name, []).append(row)
        by_stage.setdefault(stage, {}).setdefault(name, []).append(row)
    return {
        "total": len(rows),
        "strategies": {name: _stats(items) for name, items in by_strategy.items()},
        "by_stage": {
            stage: {name: _stats(items) for name, items in groups.items()}
            for stage, groups in by_stage.items()
        },
    }


# ---------------------------------------------------------------------------
# 参数建议
# ---------------------------------------------------------------------------
def propose_params(
    base: dict[str, Any],
    perf: dict[str, Any],
    stage_weights: dict[str, Any],
    regime: dict[str, Any],
    cfg: dict[str, Any],
    max_change: float = 0.10,
) -> dict[str, Any]:
    """基于表现与 regime 生成候选参数，所有数值变动受 ±max_change 限制。"""
    out = deepcopy(base)
    strategies = out.setdefault("strategies", {})
    for name, stats in (perf.get("strategies") or {}).items():
        current = strategies.setdefault(name, {})
        enabled = bool(current.get("enabled", True))
        if enabled and should_disable(stats, cfg):
            current["enabled"] = False
            continue
        if not enabled and int(stats.get("last10_trades") or 0) >= 5 and float(stats.get("expectancy_last10") or 0.0) > 0:
            current["enabled"] = True
            continue
        exp = mix_expectancy(
            float(stats.get("expectancy") or 0.0),
            0.0,
            0.0,
            n_actual=int(stats.get("trades") or 0),
        )
        score_min = float(current.get("score_min", 60.0))
        if exp > 0.015:
            target = score_min * 0.95
        elif exp < -0.015:
            target = score_min * 1.05
        else:
            continue
        limits = (score_min * (1 - max_change), score_min * (1 + max_change))
        current["score_min"] = round(max(limits[0], min(limits[1], target)), 4)

    mult = regime_cap_multiplier(regime)
    if mult != 1.0:
        caps = out.setdefault("stage_position_cap", {})
        for stage in AGGRESSIVE_STAGES:
            if stage not in caps:
                continue
            old = float(caps[stage])
            target = old * mult
            limits = (old * (1 - max_change), old * (1 + max_change))
            caps[stage] = round(max(limits[0], min(limits[1], target)), 4)

    out["stage_weights"] = deepcopy(stage_weights or {})
    out["meta"] = {
        "source": "calibrate",
        "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "regime": {
            "height_state": (regime or {}).get("height_state"),
            "premium_state": (regime or {}).get("premium_state"),
            "amount_state": (regime or {}).get("amount_state"),
        },
    }
    return out


# ---------------------------------------------------------------------------
# 校准主流程
# ---------------------------------------------------------------------------
def _write_log(
    db,
    version: str,
    old: dict,
    new: dict,
    basis: str,
    samples: int,
    shadow: dict | None,
    mode: str,
    rollback_version: str = "",
    as_of: str = "",
) -> None:
    row = {
        "calib_id": f"cal_{version}_{mode}_{str(as_of)[:10].replace('-', '')}",
        "version": version,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "old_json": json.dumps(old, ensure_ascii=False, default=str),
        "new_json": json.dumps(new, ensure_ascii=False, default=str),
        "basis": basis,
        "samples": int(samples),
        "shadow_json": json.dumps(shadow or {}, ensure_ascii=False, default=str),
        "mode": mode,
        "rollback_version": rollback_version,
    }
    db.upsert("calibration_log", pd.DataFrame([row]), CALIB_COLS)


def calibrate(
    db,
    cfg: dict[str, Any],
    as_of: str,
    mode: str = "weekly",
    base_params: dict[str, Any] | None = None,
    trades: list[dict] | None = None,
    apply: bool = True,
    shadow_verify: bool = True,
    min_trades: int | None = None,
    min_days: int | None = None,
    force: bool = False,
    persist: bool = True,
    window: int = 20,
) -> dict[str, Any]:
    """执行一次校准。persist=False 用于自适应回测内模拟，不改变线上生效版本。"""
    as_of = str(as_of)[:10]
    if persist and locked(db):
        return {"applied": False, "reason": "参数已锁定", "version": active_version(db), "params": base_params or {}}

    market = db.query("SELECT * FROM market_daily WHERE date <= ? ORDER BY date", (as_of,))
    days = int(len(market))
    if trades is None:
        frame = db.query(
            "SELECT code, strategy, stage, ret, sell_date, buy_date FROM backtest_trades WHERE sell_date <= ?",
            (as_of,),
        )
        trades = [] if frame.empty else frame.to_dict("records")
    rows = [t for t in trades if str(t.get("sell_date") or "")[:10] <= as_of]

    ok, why = enough_samples(rows, days, cfg, min_trades, min_days)
    if not ok and not force:
        return {"applied": False, "reason": why, "version": active_version(db), "samples": len(rows)}

    base = deepcopy(base_params) if base_params is not None else None
    if base is None:
        _, base = active_params(db, cfg)

    profile = build_stage_profile(market, as_of)
    perf = strategy_performance(rows, as_of)
    weights = stage_weight_profile(perf.get("by_stage") or {}, max_change=0.10)
    regime = db.query("SELECT * FROM regime_daily WHERE date <= ? ORDER BY date DESC LIMIT 1", (as_of,))
    regime_row = {} if regime.empty else regime.iloc[0].to_dict()

    candidate = propose_params(base, perf, weights, regime_row, cfg)
    candidate = clamp_params(base, candidate, max_change=0.10)
    changes = param_changes(base, candidate)
    weights_changed = candidate.get("stage_weights") != base.get("stage_weights")
    if weights_changed:
        changes.append({"path": "stage_weights", "old": "旧画像", "new": "阶段权重画像", "rel_change": None})
    version = next_version(db, as_of) if persist else "v" + as_of.replace("-", "")
    basis = (
        f"{as_of} 校准：成交 {len(rows)} 笔，交易日 {days}；"
        f"regime 高度={regime_row.get('height_state', '中')} 溢价={regime_row.get('premium_state', '中')}；"
        f"参数变动 {len(changes)} 项"
    )

    if not changes:
        return {"applied": False, "reason": "参数无变化", "version": active_version(db), "samples": len(rows)}

    shadow: dict[str, Any] = {"passed": True, "comparison": {"reasons": ["未启用影子验证"], "checks": {}}}
    if shadow_verify:
        from qd.shadow.runner import run_shadow

        shadow = run_shadow(db, cfg, base, candidate, as_of, window=window, version=version, write=persist)
        if not shadow.get("passed"):
            if persist:
                _write_log(db, version, base, candidate, basis, len(rows), shadow, "shadow_rejected", as_of=as_of)
            return {
                "applied": False,
                "reason": "影子验证不通过：" + "；".join(shadow.get("comparison", {}).get("reasons") or []),
                "version": active_version(db),
                "samples": len(rows),
                "changes": changes,
                "shadow": shadow,
            }

    if not apply:
        return {
            "applied": False,
            "reason": "仅预演，未应用",
            "version": active_version(db),
            "samples": len(rows),
            "changes": changes,
            "shadow": shadow,
        }

    if persist:
        save_version(db, version, candidate, status="active")
        persist_profile(db, version, profile, weights, as_of)
        _write_log(db, version, base, candidate, basis, len(rows), shadow, mode, as_of=as_of)

    return {
        "applied": True,
        "reason": "影子验证通过，参数已生效" if persist else "自适应模拟应用",
        "version": version,
        "params": candidate,
        "samples": len(rows),
        "changes": changes,
        "shadow": shadow,
        "stage_weights": weights,
        "profile_date": profile.get("date"),
    }


# ---------------------------------------------------------------------------
# 回滚
# ---------------------------------------------------------------------------
def rollback(db, cfg: dict[str, Any], to_version: str | None = None, reason: str = "manual") -> dict[str, Any]:
    """回滚到上一版本（或指定版本），并写 calibration_log。"""
    current = active_version(db)
    params = db.query("SELECT version, params_json, status FROM model_params ORDER BY created_at DESC, version DESC")
    if params.empty:
        return {"applied": False, "reason": "没有可回滚的参数版本", "version": current}

    target = to_version
    if not target:
        for _, row in params.iterrows():
            candidate = str(row["version"])
            if candidate != current and str(row["status"]) in ("superseded", "active"):
                target = candidate
                break
    if not target or target == current:
        return {"applied": False, "reason": "没有更早的参数版本", "version": current}

    target_df = db.query("SELECT params_json FROM model_params WHERE version = ?", (target,))
    if target_df.empty:
        return {"applied": False, "reason": f"版本 {target} 不存在", "version": current}
    new_params = json.loads(str(target_df.iloc[0]["params_json"]))
    old_df = db.query("SELECT params_json FROM model_params WHERE version = ?", (current,)) if current else pd.DataFrame()
    old_params = {} if old_df.empty else json.loads(str(old_df.iloc[0]["params_json"]))

    save_version(db, target, new_params, status="active")
    if current:
        db.execute("UPDATE model_params SET status = 'rolled_back' WHERE version = ?", (current,))
    _write_log(
        db,
        target,
        old_params,
        new_params,
        f"回滚：{reason}",
        0,
        {"passed": True, "reason": "rollback"},
        "rollback",
        rollback_version=current,
    )
    return {"applied": True, "version": target, "rollback_version": current, "params": new_params, "reason": reason}


def auto_rollback(db, cfg: dict[str, Any], equity: pd.DataFrame, as_of: str = "") -> dict[str, Any]:
    """实际净值回撤/10 日收益触发时自动回滚。"""
    ret10, drawdown = equity_returns(equity, 10)
    hit, reason = should_rollback(ret10, drawdown, cfg)
    if not hit:
        return {"applied": False, "reason": "未触发回滚阈值", "returns_10d": ret10, "drawdown": drawdown}
    result = rollback(db, cfg, reason=reason)
    result.update({"returns_10d": ret10, "drawdown": drawdown, "as_of": as_of})
    return result
