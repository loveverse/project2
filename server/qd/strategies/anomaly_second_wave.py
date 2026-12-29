"""绕异动二波：5/6/7 板断板调整后再启动，异动空间仍充足的二波首板。

口径（对齐 ``align-taoguba-dragon-identity`` spec「选强五镜头 / 绕异动二波」）：
- 历史最近涨停段最高板 5/6/7 板，断板后调整 2–6 个交易日且期间无涨停；
- 收盘不破 MA10，回撤 ≤25%，调整期均额 ≤ 峰值日成交额 60%；
- ``anomaly_headroom >= 10``（无数据不产出）；
- 今日涨停或涨幅 ≥5% 且放量 1.3 倍，封单/流通 ≥0.3%，日线承接分 ≥60。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.features.theme_view import parse_json
from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num
from qd.strategies.dragon_reflux import detect_dragon_reflux
from qd.strategies.emotion_gate import evaluate_emotion

_PEAK_BOARDS = (5, 6, 7)
_MIN_HEADROOM = 10.0
_MAX_DRAWDOWN = 0.25
_MAX_SHRINK = 0.60
_MIN_SEAL_RATIO = 0.003
_TIER_WEIGHT = {"主线": 10.0, "确认": 8.0, "启动": 6.0}


class AnomalySecondWave(Strategy):
    name = "anomaly_second_wave"
    stages = ()

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        out: list[Candidate] = []
        # 绕异动二波双闸门：前一只绕异动票反馈 + 全场情绪；任一走弱直接禁用
        emotion = evaluate_emotion(ctx, ctx.config)
        if not emotion.get("allowed", True):
            return out
        if ctx.features is None or ctx.features.empty:
            return out
        # 买在分歧：5/6/7 板首波后回调 2–6 日的分歧日，次日低吸
        theme_strength: dict[str, dict] = {}
        if ctx.themes is not None and not ctx.themes.empty and "theme" in ctx.themes.columns:
            for item in ctx.themes.to_dict("records"):
                theme_strength[str(item.get("theme") or "")] = item
        pullback = ctx.features[
            (~ctx.features["is_zt"].astype(bool))
            & (pd.to_numeric(ctx.features["boards"], errors="coerce").fillna(0) <= 1)
            & (pd.to_numeric(ctx.features["pct_chg"], errors="coerce").fillna(0) >= -6.0)
        ]
        for _, row in pullback.iterrows():
            code = str(row["code"])
            theme = str(row.get("theme") or "")
            tier = ctx.theme_tier(theme)
            if tier == "退潮" or ctx.is_exit_only(theme):
                continue
            strength = theme_strength.get(theme) or {}
            if _num(strength, "zt_count") < 5 or _num(strength, "max_board") < 2:
                continue
            setup = detect_dragon_reflux(
                ctx, row, code, theme,
                params={
                    "min_peak_boards": min(_PEAK_BOARDS),
                    "max_drawdown": _MAX_DRAWDOWN,
                    "max_shrink": _MAX_SHRINK,
                    "min_support": 60.0,
                },
            )
            if setup is None or int(setup.get("peak_board") or 0) not in _PEAK_BOARDS:
                continue
            headroom = ctx.anomaly_headroom(code, theme)
            if headroom is None or headroom < _MIN_HEADROOM:
                continue
            support = ctx.support_score(code, theme)
            out.append(self._score(ctx, row, setup, headroom, support, tier, emotion))

        live = ctx.features[
            ctx.features["is_zt"].astype(bool) | (ctx.features["pct_chg"].astype(float) >= 5.0)
        ]
        for _, row in live.iterrows():
            code = str(row["code"])
            theme = str(row.get("theme") or "")
            tier = ctx.theme_tier(theme)
            # 切换期过滤：退潮与终结后禁买窗口都不做二波
            if tier == "退潮" or ctx.is_exit_only(theme):
                continue
            hist = ctx.hist(code)
            setup = self._setup(hist, row)
            if setup is None:
                continue
            headroom = ctx.anomaly_headroom(code, theme)
            if headroom is None or headroom < _MIN_HEADROOM:
                continue
            metrics = parse_json(ctx.theme_role(code, theme).get("metrics_json"))
            seal = _num(row, "official_seal_amount") or _num(metrics, "seal_amount")
            cap = _num(metrics, "float_market_cap")
            if seal > 0 and cap > 0 and seal / cap < _MIN_SEAL_RATIO:
                continue
            support = ctx.support_score(code, theme)
            if support < 60:
                continue
            out.append(self._score(ctx, row, setup, headroom, support, tier, emotion))
        top_n = int(self.params.get("top_n", 5))
        return sorted(out, key=lambda c: (-c.score, c.code))[:top_n]

    def _setup(self, hist, row) -> dict | None:
        if hist is None or hist.empty or len(hist) < 14:
            return None
        prev = hist.iloc[:-1]
        if len(prev) < 12:
            return None
        boards = prev["boards"].astype(int).to_numpy()
        zt = prev["is_zt"].astype(bool).to_numpy()
        zt_idx = np.flatnonzero(zt)
        if zt_idx.size == 0:
            return None
        peak_idx = int(zt_idx[-1])
        peak_board = int(boards[peak_idx])
        if peak_board not in _PEAK_BOARDS:
            return None
        pullback_days = len(prev) - peak_idx - 1
        if pullback_days < 2 or pullback_days > 6:
            return None
        if any(zt[peak_idx + 1:]):
            return None

        peak_close = float(prev.iloc[peak_idx]["close"])
        close = _num(row, "close")
        if peak_close <= 0 or close <= 0:
            return None
        drawdown = 1 - close / peak_close
        if drawdown > _MAX_DRAWDOWN:
            return None

        closes = hist["close"].astype(float).reset_index(drop=True)
        ma10 = closes.rolling(10, min_periods=10).mean()
        # 决策日收盘不破 MA10 视为回调未破位
        if pd.isna(ma10.iloc[-1]) or close < float(ma10.iloc[-1]):
            return None

        peak_amount = float(prev.iloc[peak_idx]["amount"])
        pullback = prev.iloc[peak_idx + 1:]
        pullback_avg = float(pullback["amount"].astype(float).mean())
        if peak_amount <= 0:
            return None
        shrink = pullback_avg / peak_amount
        if shrink > _MAX_SHRINK:
            return None

        prior_amount = float(prev.iloc[-1]["amount"])
        today_amount = _num(row, "amount")
        today_zt = _flag(row, "is_zt")
        triggered = today_zt or (
            _num(row, "pct_chg") >= 5.0
            and prior_amount > 0
            and today_amount >= prior_amount * 1.3
        )
        if not triggered:
            return None

        return {
            "peak_board": peak_board,
            "peak_idx": peak_idx,
            "pullback_days": pullback_days,
            "drawdown": round(drawdown, 4),
            "shrink": round(shrink, 4),
            "pullback_low": float(pullback["low"].astype(float).min()),
            "trigger_zt": today_zt,
        }

    def _score(
        self,
        ctx: StrategyContext,
        row,
        setup: dict,
        headroom: float,
        support: float,
        tier: str,
        emotion: dict | None = None,
    ) -> Candidate:
        theme = str(row.get("theme") or "")
        code = str(row["code"])
        mode = str(setup.get("mode") or "")
        is_divergence = mode in {
            "分歧低吸", "龙头二波·分歧回流", "龙头让位二波", "二波真龙", "高低切",
        } or ("回流" in mode or "分歧" in mode)
        setup_name = mode if is_divergence else "绕异动二波"
        # 承接 30 + 异动空间 25 + 板高 20 + 缩量 15 + 题材强度 10
        support_part = min(100.0, max(0.0, support)) / 100.0 * 30.0
        headroom_part = min(1.0, max(0.0, headroom) / 20.0) * 25.0
        board_part = (setup["peak_board"] - 4) / 3.0 * 20.0
        shrink_part = max(0.0, min(1.0, (_MAX_SHRINK - setup["shrink"]) / _MAX_SHRINK)) * 15.0
        theme_part = _TIER_WEIGHT.get(tier, 4.0)
        score = round(support_part + headroom_part + board_part + shrink_part + theme_part, 2)
        if is_divergence:
            score = round(min(100.0, score + 5.0), 2)

        reasons = [
            f"绕异动二波：{setup['peak_board']} 板后断板调整 {setup['pullback_days']} 日，"
            f"回撤 {setup['drawdown'] * 100:.0f}%，量能缩至峰值 {setup['shrink'] * 100:.0f}%",
            f"异动剩余空间 {headroom:.1f}pp（≥10），日线承接分 {support:.0f}（≥60）",
            f"题材层级「{tier or '未评级'}」，今日"
            + ("分歧日缩量回调，次日低吸" if is_divergence
               else "涨停" if setup["trigger_zt"] else "涨幅≥5% 且放量 1.3 倍"),
        ]
        if is_divergence:
            reasons.insert(0, "买在分歧：分歧日收盘选入，T+1 低吸，不在涨停一致日追买")
        risks = [
            "绕异动二波失败多因异动受限或封板不硬，涨停打开即按止损处理",
            "强势票不设固定止盈，爆量/断板分批减仓",
        ]
        if _num(row, "anchor_risk") >= 0.5:
            risks.append("锚定风险偏高，情绪转弱时二波易失败")
        labels = ctx.identity_labels(code, theme)

        return self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("stop", -0.06)),
            target_pct=float(self.params.get("target", 0.15)),
            max_hold=int(self.params.get("max_hold", 10)),
            position_hint=0.20,
            extra_stop=setup["pullback_low"] * 0.99,
            setup=setup_name,
            take_profit_mode="trailing",
            identity_labels=labels,
            meta={
                **setup,
                "setup": setup_name,
                "anomaly_headroom": round(headroom, 2),
                "support_score": round(support, 2),
                "theme_tier": tier,
                "emotion_gate": (
                    {
                        "level": emotion.get("level"),
                        "signals": dict(emotion.get("signals") or {}),
                        "reasons": list(emotion.get("reasons") or []),
                    }
                    if isinstance(emotion, dict)
                    else {}
                ),
            },
        )
