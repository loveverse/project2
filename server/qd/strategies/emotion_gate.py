"""绕异动二波的全场情绪闸门。

同时评估「前一只绕异动突破票的反馈」与「全场情绪周期」，任一走弱即禁用
``绕异动二波`` 镜头；普通龙头二波不受该闸门影响。

口径（对齐 ``restrict-selection-to-mainline-three-setups`` spec
「绕异动二波反馈与情绪闸门」）：

- 高度突破：T 日 ``max_board`` 高于前 ``height_window`` 个交易日最高板的最高值；
- 晋级率抬升：T 日 ``promotion_rate_all`` 高于前 ``promotion_window`` 日中位数；
- 赚钱效应：T 日 ``prev_zt_avg_ret > 0``；
- 首板溢价：T 日 ``first_board_premium > 0``；
- 异动反馈：T-1 日 ``dev30>=200`` 且涨停的票，其 T 日平均收益低于阈值或出现跌停。

所有数据只取 ``date<=T``，模块内不查库，回测与选强共用同一份上下文。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "anomaly_feedback_min": -0.02,
    "height_window": 20,
    "promotion_window": 5,
    "weak_stages": ["冰点", "退潮"],
    "strong_min_conditions": 2,
}

ANOMALY_DEV30 = 200.0
LIMIT_DOWN_PCT = -9.5


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _num(value: Any, default: float | None = 0.0) -> float | None:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _gate_config(ctx: Any, cfg: dict[str, Any] | None) -> dict[str, Any]:
    """配置默认值 ← ``strategies.emotion_gate`` ← 顶层 ``emotion_gate``。"""
    base = cfg if isinstance(cfg, dict) else (getattr(ctx, "config", None) or {})
    strategies = base.get("strategies") if isinstance(base.get("strategies"), dict) else None
    gate = (strategies or {}).get("emotion_gate")
    if not isinstance(gate, dict):
        gate = base.get("emotion_gate")
    if not isinstance(gate, dict):
        gate = {}
    merged = dict(DEFAULTS)
    merged.update({key: value for key, value in gate.items() if value is not None})
    return merged


def _market_frame(ctx: Any) -> pd.DataFrame:
    """取 ``date<=T`` 的 market_history，按日期升序；缺表返回空表。"""
    frame = getattr(ctx, "market_history", None)
    if frame is None or frame.empty or "date" not in frame.columns:
        return pd.DataFrame()
    target = _text(getattr(ctx, "date", ""))[:10]
    dates = frame["date"].astype(str).str[:10]
    subset = frame[dates <= target].copy()
    if subset.empty:
        return pd.DataFrame()
    subset["date"] = subset["date"].astype(str).str[:10]
    return subset.sort_values("date", kind="stable").reset_index(drop=True)


def _anomaly_feedback(ctx: Any, threshold: float) -> dict[str, Any]:
    """T-1 日绕异动突破票的 T 日反馈；无样本时视为通过。"""
    empty = {
        "ok": True,
        "samples": 0,
        "avg_return": 0.0,
        "limit_down": [],
        "prev_date": "",
        "reason": "T-1 无绕异动突破样本",
    }
    reg = getattr(ctx, "regulation_history", None)
    if reg is None or reg.empty or "date" not in reg.columns or "code" not in reg.columns:
        return empty
    target = _text(getattr(ctx, "date", ""))[:10]
    dates = reg["date"].astype(str).str[:10]
    prior = reg[dates < target]
    if prior.empty:
        return empty
    prior = prior.assign(_date=dates[dates < target])
    prev_date = str(prior["_date"].max())[:10]
    day = prior[prior["_date"] == prev_date]
    if "dev30" in day.columns:
        dev30 = pd.to_numeric(day["dev30"], errors="coerce").fillna(0.0)
        day = day[dev30 >= ANOMALY_DEV30]
    else:
        return empty
    codes = [code for code in day["code"].astype(str).tolist() if code]
    codes = list(dict.fromkeys(codes))
    if not codes:
        return empty

    returns: list[float] = []
    hits: list[tuple[str, float]] = []
    for code in codes:
        hist = ctx.hist(code)
        if hist is None or hist.empty or "date" not in hist.columns:
            continue
        hist_dates = hist["date"].astype(str).str[:10]
        prev_rows = hist[hist_dates == prev_date]
        if prev_rows.empty or "is_zt" not in prev_rows.columns:
            continue
        prev_row = prev_rows.iloc[-1]
        is_zt = bool(prev_row.get("is_zt")) if pd.notna(prev_row.get("is_zt")) else False
        if not is_zt:
            continue
        if "pct_chg" not in hist.columns:
            continue
        t_rows = hist[hist_dates == target]
        if t_rows.empty:
            continue
        ret = _num(t_rows.iloc[-1].get("pct_chg"), None)
        if ret is None:
            continue
        returns.append(ret)
        hits.append((code, ret))

    if not returns:
        return empty

    avg_pct = float(pd.Series(returns, dtype="float64").mean())
    limit_down = [code for code, ret in hits if ret <= LIMIT_DOWN_PCT]
    ok = not (avg_pct < float(threshold) * 100.0 or bool(limit_down))
    return {
        "ok": ok,
        "samples": len(returns),
        "avg_return": round(avg_pct / 100.0, 4),
        "limit_down": limit_down,
        "prev_date": prev_date,
        "reason": (
            f"T-1 绕异动突破 {len(returns)} 只，T 日平均 {avg_pct:.1f}%"
            + (f"，跌停 {len(limit_down)} 只" if limit_down else "")
        ),
    }


def evaluate_emotion(ctx: Any, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """评估绕异动二波的全场情绪闸门。

    返回字段：``allowed``、``level``（strong/neutral/weak）、``score``（0–100）、
    ``signals``（height_break/promotion_break/money_effect/first_board_premium/
    anomaly_feedback）、``reasons``（中文）、``evidence``。只读取 ``date<=T`` 数据。
    """
    settings = _gate_config(ctx, cfg)
    if not bool(settings.get("enabled", True)):
        return {
            "allowed": True,
            "level": "neutral",
            "score": 0.0,
            "signals": {
                "height_break": False,
                "promotion_break": False,
                "money_effect": False,
                "first_board_premium": False,
                "anomaly_feedback": True,
            },
            "reasons": ["情绪闸门已关闭（enabled=false），不做限制"],
            "evidence": {"enabled": False},
        }

    stage = _text(getattr(ctx, "stage", ""))
    market = _market_frame(ctx)
    current: dict[str, Any] = {}
    prev_rows = pd.DataFrame()
    if not market.empty:
        current = market.iloc[-1].to_dict()
        prev_rows = market.iloc[:-1]

    height_window = int(settings.get("height_window", 20) or 20)
    promotion_window = int(settings.get("promotion_window", 5) or 5)

    # 高度突破：今日最高板高于前 height_window 个交易日最高板
    ceiling = 0.0
    if not prev_rows.empty and "max_board" in prev_rows.columns:
        heights = pd.to_numeric(
            prev_rows.tail(height_window)["max_board"], errors="coerce"
        ).dropna()
        ceiling = float(heights.max()) if not heights.empty else 0.0
    max_board = _num(current.get("max_board"), 0.0) or 0.0
    height_break = bool(ceiling > 0 and max_board > ceiling)

    # 晋级率：T 日晋级率高于前 promotion_window 日中位数
    promotion_rate = _num(current.get("promotion_rate_all"), None)
    promotion_median: float | None = None
    if not prev_rows.empty and "promotion_rate_all" in prev_rows.columns:
        values = pd.to_numeric(
            prev_rows.tail(promotion_window)["promotion_rate_all"], errors="coerce"
        ).dropna()
        promotion_median = float(values.median()) if not values.empty else None
    promotion_break = bool(
        promotion_rate is not None
        and promotion_median is not None
        and promotion_rate > 0
        and promotion_rate > promotion_median
    )

    prev_zt_avg_ret = _num(current.get("prev_zt_avg_ret"), None)
    first_board_premium = _num(current.get("first_board_premium"), None)
    money_effect = bool(prev_zt_avg_ret is not None and prev_zt_avg_ret > 0)
    board_premium = bool(first_board_premium is not None and first_board_premium > 0)

    threshold = float(settings.get("anomaly_feedback_min", -0.02))
    feedback = _anomaly_feedback(ctx, threshold)
    feedback_ok = bool(feedback.get("ok", True))

    weak_stages = set(settings.get("weak_stages") or [])
    weak_reasons: list[str] = []
    if stage in weak_stages:
        weak_reasons.append(f"市场阶段「{stage}」属于冰点/退潮")
    if (
        prev_zt_avg_ret is not None
        and prev_zt_avg_ret < 0
        and promotion_rate is not None
        and promotion_median is not None
        and promotion_rate < promotion_median
    ):
        weak_reasons.append(
            f"昨日涨停平均收益 {prev_zt_avg_ret:.1%} 为负，且晋级率 "
            f"{promotion_rate:.1%} 低于 5 日中位 {promotion_median:.1%}"
        )
    if first_board_premium is not None and first_board_premium < 0 and not height_break:
        weak_reasons.append(
            f"首板溢价 {first_board_premium:.1%} 为负且最高板未突破前 "
            f"{height_window} 日高度"
        )
    weak = bool(weak_reasons)

    strong_count = int(height_break) + int(promotion_break) + int(
        money_effect and board_premium
    )

    if weak or not feedback_ok:
        level = "weak"
    elif strong_count >= int(settings.get("strong_min_conditions", 2) or 2):
        level = "strong"
    else:
        level = "neutral"
    allowed = level != "weak"

    base_score = min(100.0, max(0.0, strong_count / 3.0 * 100.0))
    score = base_score * 0.3 if level == "weak" else base_score

    reasons: list[str] = []
    reasons.extend(weak_reasons)
    if not feedback_ok:
        reasons.append(
            f"前一只绕异动突破票反馈走弱：{feedback.get('reason', '')}"
            f"（阈值 {threshold:.0%}）"
        )
    if height_break:
        reasons.append(f"最高板 {max_board:.0f} 突破前 {height_window} 日高度 {ceiling:.0f}")
    if promotion_break and promotion_rate is not None:
        median_text = "-" if promotion_median is None else f"{promotion_median:.1%}"
        reasons.append(f"晋级率 {promotion_rate:.1%} 高于 5 日中位 {median_text}")
    if money_effect and prev_zt_avg_ret is not None:
        reasons.append(f"昨日涨停平均收益 {prev_zt_avg_ret:.1%}，赚钱效应为正")
    if board_premium and first_board_premium is not None:
        reasons.append(f"首板溢价 {first_board_premium:.1%} 为正")
    if feedback_ok and feedback.get("samples"):
        reasons.append(str(feedback.get("reason")))
    if not reasons:
        reasons.append("情绪信号不足，维持中性观察")

    evidence = {
        "stage": stage,
        "max_board": max_board,
        "height_ceiling": ceiling,
        "promotion_rate": promotion_rate,
        "promotion_median": promotion_median,
        "prev_zt_avg_ret": prev_zt_avg_ret,
        "first_board_premium": first_board_premium,
        "strong_count": strong_count,
        "weak_stages": sorted(weak_stages),
        "anomaly_feedback": feedback,
    }

    return {
        "allowed": allowed,
        "level": level,
        "score": round(float(score), 2),
        "signals": {
            "height_break": height_break,
            "promotion_break": promotion_break,
            "money_effect": money_effect,
            "first_board_premium": board_premium,
            "anomaly_feedback": feedback_ok,
        },
        "reasons": reasons,
        "evidence": evidence,
    }
