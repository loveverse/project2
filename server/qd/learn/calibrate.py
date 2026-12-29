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
    clamp_value,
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
from qd.learn import versions as strategy_versions
from qd.learn.weights import mix_expectancy, stage_weight_profile
from qd.strategies.profiles import DEFAULT_PROFILE, resolve_strategy_profile

CALIB_COLS = [
    "calib_id", "version", "created_at", "old_json", "new_json",
    "basis", "samples", "shadow_json", "mode", "rollback_version",
]

AGGRESSIVE_STAGES = ("修复", "启动", "发酵", "高潮", "分歧", "混沌")
# 情绪校准直接作用的进攻阶段仓位上限
ATTACK_STAGES = ("发酵", "高潮", "分歧")
# 非选股子策略的控制项，不参与 score_min 调整
NON_STRATEGY_KEYS = ("daily_selection", "resonance")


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
def _calibration_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    """读取策略级校准开关，兼容顶层 strategy_calibration 与 daily_selection.calibration。"""
    cal = (cfg or {}).get("strategy_calibration")
    if not isinstance(cal, dict):
        cal = ((cfg.get("strategies", {}) or {}).get("daily_selection", {}) or {}).get("calibration")
    return cal if isinstance(cal, dict) else {}


def sentiment_aggression(cfg: dict[str, Any], sentiment: dict[str, Any] | None) -> float:
    """按情绪信号计算进攻强度倍数；无信号或校准关闭时为 1.0。"""
    cal = _calibration_cfg(cfg)
    if not cal.get("enabled", True) or not sentiment:
        return 1.0
    aggression = 1.0
    if sentiment.get("height_break"):
        aggression *= float(cal.get("height_break_aggression", 1.10))
    if sentiment.get("promotion_break"):
        aggression *= float(cal.get("promotion_break_extra", 1.05))
    if sentiment.get("anomaly_30d_break"):
        aggression *= float(cal.get("anomaly_break_extra", 1.10))
    if sentiment.get("micro_weak"):
        rate = sentiment.get("promotion_rate")
        median = sentiment.get("promotion_median_5")
        if rate is not None and median is not None and float(rate) < float(median):
            aggression *= float(cal.get("weak_contraction", 0.90))
    return round(aggression, 4)


def sentiment_basis(sentiment: dict[str, Any] | None) -> str:
    """生成中文情绪触发说明，写进校准依据。"""
    if not sentiment:
        return ""
    parts: list[str] = []
    if sentiment.get("height_break"):
        parts.append(
            f"高度突破（{int(sentiment.get('max_board') or 0)} 板 > 前 20 日 "
            f"{int(sentiment.get('height_ceiling_20') or 0)} 板）"
        )
    if sentiment.get("promotion_break"):
        rate = sentiment.get("promotion_rate")
        median = sentiment.get("promotion_median_5")
        if rate is not None and median is not None:
            parts.append(f"晋级率抬升（{float(rate) * 100:.1f}% > 中位 {float(median) * 100:.1f}%）")
        else:
            parts.append("晋级率抬升")
    if sentiment.get("anomaly_30d_break"):
        parts.append("30 日绕异动后继续走强")
    if sentiment.get("micro_weak"):
        parts.append("微盘情绪转弱")
    return "情绪信号：" + "；".join(parts) if parts else ""


def propose_params(
    base: dict[str, Any],
    perf: dict[str, Any],
    stage_weights: dict[str, Any],
    regime: dict[str, Any],
    cfg: dict[str, Any],
    max_change: float = 0.10,
    sentiment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """基于表现、regime 与情绪快照生成候选参数，所有数值变动受 ±max_change 限制。"""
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
        current["score_min"] = round(clamp_value(score_min, target, max_change), 4)

    mult = regime_cap_multiplier(regime)
    if mult != 1.0:
        caps = out.setdefault("stage_position_cap", {})
        for stage in AGGRESSIVE_STAGES:
            if stage not in caps:
                continue
            old = float(caps[stage])
            caps[stage] = round(clamp_value(old, old * mult, max_change), 4)

    # 情绪校准：高度突破/晋级率/绕异动提高进攻，微盘走弱收缩，均受 ±10% 限幅
    sentiment = sentiment or {}
    aggression = sentiment_aggression(cfg, sentiment)
    if aggression > 1.0:
        for name, values in strategies.items():
            if name in NON_STRATEGY_KEYS or not isinstance(values, dict):
                continue
            if values.get("enabled") is False or "score_min" not in values:
                continue
            old = float(values["score_min"])
            values["score_min"] = round(clamp_value(old, old * 0.95, max_change), 4)
        caps = out.setdefault("stage_position_cap", {})
        for stage in ATTACK_STAGES:
            if stage not in caps:
                continue
            old = float(caps[stage])
            caps[stage] = round(clamp_value(old, old * aggression, max_change), 4)
    elif 0 < aggression < 1.0:
        for name, values in strategies.items():
            if name in NON_STRATEGY_KEYS or not isinstance(values, dict):
                continue
            if values.get("enabled") is False or "score_min" not in values:
                continue
            old = float(values["score_min"])
            values["score_min"] = round(clamp_value(old, old * 1.05, max_change), 4)
        caps = out.setdefault("stage_position_cap", {})
        for stage in ATTACK_STAGES:
            if stage not in caps:
                continue
            old = float(caps[stage])
            caps[stage] = round(clamp_value(old, old * aggression, max_change), 4)

    out["stage_weights"] = deepcopy(stage_weights or {})
    out["meta"] = {
        "source": "calibrate",
        "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "regime": {
            "height_state": (regime or {}).get("height_state"),
            "premium_state": (regime or {}).get("premium_state"),
            "amount_state": (regime or {}).get("amount_state"),
        },
        "sentiment": {
            "height_break": bool(sentiment.get("height_break")),
            "promotion_break": bool(sentiment.get("promotion_break")),
            "anomaly_30d_break": bool(sentiment.get("anomaly_30d_break")),
            "micro_weak": bool(sentiment.get("micro_weak")),
            "aggression": aggression,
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


def _load_sentiment(db, cfg: dict[str, Any], as_of: str, persist: bool) -> dict[str, Any]:
    """读取当日情绪快照；缺失时现场构建，persist=False 时不落库。"""
    try:
        from qd.learn.sentiment_calibration import (
            build_snapshot,
            latest_snapshot,
            persist_snapshot,
        )

        snapshot = latest_snapshot(db, as_of)
        if snapshot and str(snapshot.get("date") or "")[:10] == as_of:
            return snapshot
        built = build_snapshot(db, cfg, as_of)
        if persist:
            try:
                persist_snapshot(db, built)
            except Exception:  # noqa: BLE001 - 快照落库失败不影响校准
                pass
        return built
    except Exception:  # noqa: BLE001 - 快照模块异常时退化为空信号
        return {}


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

    # 用户锁定的生效策略版本不再参与自动校准（persist=False 的回测内模拟可继续）
    if persist:
        active_sv = strategy_versions.active_strategy_version(db)
        if active_sv and strategy_versions.get_version(db, active_sv).get("pinned"):
            return {
                "applied": False,
                "reason": "当前生效策略版本已锁定，自动校准跳过",
                "version": active_version(db),
                "strategy_version": active_sv,
                "params": base_params or {},
            }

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
    sentiment = _load_sentiment(db, cfg, as_of, persist=persist)

    candidate = propose_params(base, perf, weights, regime_row, cfg, sentiment=sentiment)
    candidate = clamp_params(base, candidate, max_change=0.10)
    changes = param_changes(base, candidate)
    weights_changed = candidate.get("stage_weights") != base.get("stage_weights")
    if weights_changed:
        changes.append({"path": "stage_weights", "old": "旧画像", "new": "阶段权重画像", "rel_change": None})
    version = next_version(db, as_of) if persist else "v" + as_of.replace("-", "")
    sentiment_note = sentiment_basis(sentiment)
    basis = (
        f"{as_of} 校准：成交 {len(rows)} 笔，交易日 {days}；"
        f"regime 高度={regime_row.get('height_state', '中')} 溢价={regime_row.get('premium_state', '中')}；"
        f"参数变动 {len(changes)} 项"
    )
    if sentiment_note:
        basis += "；" + sentiment_note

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
        # 策略版本：自动校准生成生效版本；pinned 同名版本不会被覆盖（save_version 返回 0）
        profile_name = str(cfg.get("strategy_profile") or DEFAULT_PROFILE)
        _, profile_dict = resolve_strategy_profile(cfg, profile_name)
        stats = _stats(rows)
        strategy_versions.save_version(
            db,
            version,
            profile_name,
            str(profile_dict.get("label") or profile_name),
            candidate,
            {
                "trades": int(stats.get("trades") or 0),
                "win_rate": float(stats.get("win_rate") or 0.0),
                "expectancy": float(stats.get("expectancy") or 0.0),
                "max_drawdown": float(stats.get("max_drawdown") or 0.0),
            },
            source="calibration",
            note=f"{as_of} 自动校准",
            status="active",
        )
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
        "sentiment": sentiment,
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
