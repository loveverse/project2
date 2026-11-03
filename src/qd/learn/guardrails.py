"""学习护栏：样本门槛、变动上限、影子通过、自动停用与回滚判定、参数锁。"""

from __future__ import annotations

from typing import Any

import pandas as pd

_STRUCTURED_KEYS = ("stage_weights", "meta")


def locked(db) -> bool:
    return (db.get_state("params_locked") or "0") == "1"


def set_lock(db, value: bool) -> None:
    import datetime as dt

    db.set_state("params_locked", "1" if value else "0", dt.datetime.now().isoformat(timespec="seconds"))


def enough_samples(trades: list[dict], days: int, cfg: dict, min_trades: int | None = None, min_days: int | None = None) -> tuple[bool, str]:
    g = (cfg.get("learn", {}) or {}).get("guardrails", {}) or {}
    need_trades = int(min_trades if min_trades is not None else g.get("min_trades", 10))
    need_days = int(min_days if min_days is not None else g.get("min_days", 20))
    if days < need_days:
        return False, f"交易日样本不足：{days} < {need_days}"
    if len(trades) < need_trades:
        return False, f"成交样本不足：{len(trades)} < {need_trades}"
    return True, ""


def _flatten(params: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (params or {}).items():
        if not prefix and key in _STRUCTURED_KEYS:
            continue
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            out.update(_flatten(value, path))
        elif isinstance(value, bool) or isinstance(value, str):
            out[path] = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            out[path] = float(value)
    return out


def param_changes(old: dict, new: dict) -> list[dict[str, Any]]:
    """比较两个参数版本，返回可读变更列表（结构化画像不参与幅度校验）。"""
    a, b = _flatten(old), _flatten(new)
    changes: list[dict[str, Any]] = []
    for key in sorted(set(a) | set(b)):
        before, after = a.get(key), b.get(key)
        if before == after:
            continue
        rel = None
        if isinstance(before, (int, float)) and isinstance(after, (int, float)) and not isinstance(before, bool):
            rel = round((float(after) - float(before)) / abs(float(before)), 4) if float(before) != 0 else None
        changes.append({"path": key, "old": before, "new": after, "rel_change": rel})
    return changes


def clamp_value(old: float, new: float, max_change: float = 0.10) -> float:
    """数值参数单次变动不超过 old×max_change。"""
    old = float(old)
    new = float(new)
    if old == 0:
        return new
    allowed = abs(old) * max_change
    return old + max(-allowed, min(allowed, new - old))


def clamp_params(old: dict, new: dict, max_change: float = 0.10) -> dict:
    """对数值叶子逐项限幅；返回新的参数字典。"""
    from copy import deepcopy

    out = deepcopy(new)
    flat_old = _flatten(old)
    for path, value in _flatten(out).items():
        base = flat_old.get(path)
        if base is None or isinstance(base, bool) or isinstance(value, bool):
            continue
        lowered = _set_path(out, path, clamp_value(base, value, max_change))
        if lowered:
            continue
    return out


def _set_path(params: dict, path: str, value: Any) -> bool:
    parts = path.split(".")
    node = params
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            return False
        node = node[part]
    node[parts[-1]] = value
    return True


def shadow_passed(old_metrics: dict, new_metrics: dict, cfg: dict) -> tuple[bool, list[str], dict]:
    """新参数不劣于旧参数：收益不回撤超过容忍、回撤不扩大超过容忍。"""
    learn = (cfg.get("learn", {}) or {}).get("guardrails", {}) or {}
    return_tol = float(learn.get("shadow_return_tolerance", 0.01))
    dd_tol = float(learn.get("shadow_drawdown_tolerance", 0.02))
    old = old_metrics or {}
    new = new_metrics or {}
    need_trades = int(learn.get("shadow_min_trades", 5))
    checks = {
        "return_ok": float(new.get("total_return", 0.0)) >= float(old.get("total_return", 0.0)) - return_tol,
        "drawdown_ok": float(new.get("max_drawdown", 0.0)) <= float(old.get("max_drawdown", 0.0)) + dd_tol,
        "trades_ok": int(new.get("trades", 0)) >= need_trades
        and not (int(old.get("trades", 0)) > 0 and int(new.get("trades", 0)) == 0),
    }
    reasons = []
    if not checks["return_ok"]:
        reasons.append("新参数收益低于旧参数容忍下限")
    if not checks["drawdown_ok"]:
        reasons.append("新参数最大回撤明显扩大")
    if not checks["trades_ok"]:
        reasons.append(f"影子窗口成交不足 {need_trades} 笔或无成交")
    return all(checks.values()), reasons, checks


def should_disable(perf: dict[str, Any] | None, cfg: dict) -> bool:
    g = (cfg.get("learn", {}) or {}).get("guardrails", {}) or {}
    if not perf:
        return False
    n = int(perf.get("last20_trades") or perf.get("trades") or 0)
    if n < 10:
        return False
    exp = float(perf.get("expectancy_last20", perf.get("expectancy")) or 0.0)
    mdd = float(perf.get("max_drawdown") or 0.0)
    return exp < float(g.get("auto_disable_expectancy", -0.02)) or mdd > float(g.get("auto_disable_strategy_drawdown", 0.08))


def should_rollback(returns_10d: float, drawdown: float, cfg: dict) -> tuple[bool, str]:
    g = (cfg.get("learn", {}) or {}).get("guardrails", {}) or {}
    if float(drawdown or 0.0) > float(g.get("rollback_drawdown", 0.15)):
        return True, f"组合回撤 {float(drawdown) * 100:.1f}% 超过回滚阈值"
    if float(returns_10d or 0.0) < float(g.get("rollback_10d_return", -0.08)):
        return True, f"近 10 日收益 {float(returns_10d) * 100:.1f}% 低于回滚阈值"
    return False, ""


def regime_cap_multiplier(regime: dict[str, Any] | None) -> float:
    """高度下移或赚钱效应走弱时，主动收缩进攻阶段仓位（最多 20%）。"""
    if not regime:
        return 1.0
    weak_height = str(regime.get("height_state") or "中") == "低"
    weak_premium = str(regime.get("premium_state") or "中") == "弱"
    if weak_height and weak_premium:
        return 0.80
    if weak_height or weak_premium:
        return 0.90
    return 1.0


def equity_returns(equity: pd.DataFrame, days: int = 10) -> tuple[float, float]:
    """从净值曲线取近 N 日累计收益与当前回撤。"""
    if equity is None or equity.empty:
        return 0.0, 0.0
    df = equity.sort_values("date")
    eq = df["equity"].astype(float)
    if len(eq) > days:
        ret = float(eq.iloc[-1] / eq.iloc[-days - 1] - 1)
    elif len(eq) > 1:
        ret = float(eq.iloc[-1] / eq.iloc[0] - 1)
    else:
        ret = 0.0
    peak = float(eq.cummax().iloc[-1])
    dd = 1 - float(eq.iloc[-1]) / peak if peak > 0 else 0.0
    return ret, max(0.0, dd)
