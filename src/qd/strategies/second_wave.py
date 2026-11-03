"""龙头二波：首波见顶 → 缩量回调 2–6 日 → 首次涨停/放量启动。"""

from __future__ import annotations

import numpy as np

from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num
from qd.strategies.scoring import describe_reasons, stage_weights, weighted

WEIGHTS = {
    "first_wave": 0.20,
    "pullback": 0.20,
    "stage_fit": 0.20,
    "theme_alive": 0.15,
    "trigger": 0.15,
    "risk": 0.10,
}


class SecondWave(Strategy):
    name = "second_wave"
    stages = ("修复", "启动", "发酵")

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        out: list[Candidate] = []
        if ctx.features.empty:
            return out
        # 只有今日涨停或涨幅≥5%的股票才可能触发二波，先缩小候选集
        live = ctx.features[
            ctx.features["is_zt"].astype(bool) | (ctx.features["pct_chg"].astype(float) >= 5.0)
        ]
        for _, row in live.iterrows():
            code = str(row["code"])
            hist = ctx.hist(code)
            if len(hist) < 14:
                continue
            setup = self._setup(hist, code, ctx)
            if setup is None:
                continue
            out.append(self._score(ctx, row, setup))
        return sorted(out, key=lambda c: (-c.score, c.code))[: int(self.params.get("top_n", 5))]

    def _setup(self, hist, code: str, ctx: StrategyContext) -> dict | None:
        today = hist.iloc[-1]
        prev = hist.iloc[:-1]
        if len(prev) < 12:
            return None
        boards = prev["boards"].astype(int).to_numpy()
        zt = prev["is_zt"].astype(bool).to_numpy()
        # 首波顶点 = 回调前最后一个涨停日
        zt_idx = np.flatnonzero(zt)
        if zt_idx.size == 0:
            return None
        peak_idx = int(zt_idx[-1])
        peak_board = int(boards[peak_idx])
        pullback_days = len(prev) - peak_idx - 1
        if pullback_days < 2 or pullback_days > 6:
            return None
        if any(zt[peak_idx + 1:]):
            return None
        is_prior_anchor = code in ctx.anchor_codes
        if peak_board < 4 and not (peak_board >= 3 and is_prior_anchor):
            return None

        peak_close = float(prev.iloc[peak_idx]["close"])
        close = float(today["close"])
        drawdown = 1 - close / peak_close if peak_close > 0 else 0
        if not (0.15 <= drawdown <= 0.35):
            return None

        pullback = prev.iloc[peak_idx + 1:]
        base_avg = float(prev.iloc[max(0, peak_idx - 4): peak_idx + 1]["amount"].astype(float).mean())
        pullback_avg = float(pullback["amount"].astype(float).mean())
        shrink = pullback_avg / base_avg if base_avg > 0 else 1.0
        if shrink > 0.70:
            return None

        prior_avg = float(prev.iloc[-5:]["amount"].astype(float).mean())
        today_amt = float(today["amount"])
        today_zt = _flag(today, "is_zt")
        triggered = today_zt or (
            _num(today, "pct_chg") >= 5.0 and prior_avg > 0 and today_amt >= prior_avg * 1.3
        )
        if not triggered:
            return None
        return {
            "peak_board": peak_board,
            "peak_idx": peak_idx,
            "drawdown": drawdown,
            "shrink": shrink,
            "pullback_low": float(pullback["low"].astype(float).min()),
            "pullback_days": pullback_days,
            "trigger_zt": today_zt,
            "prior_anchor": is_prior_anchor,
        }

    def _score(self, ctx: StrategyContext, row, setup: dict) -> Candidate:
        theme = str(row.get("theme") or "")
        first_wave = 100.0 * (0.6 * min(1.0, setup["peak_board"] / 7.0) + 0.4 * (1.0 if setup["prior_anchor"] else 0.5))
        depth = setup["drawdown"]
        depth_score = 100.0 if 0.18 <= depth <= 0.30 else 80.0
        shrink_score = 100.0 if setup["shrink"] <= 0.5 else (80.0 if setup["shrink"] <= 0.7 else 40.0)
        pullback_quality = 0.5 * depth_score + 0.5 * shrink_score
        stage_fit = {"修复": 100.0, "启动": 100.0, "发酵": 80.0}.get(ctx.stage, 40.0)
        tr = ctx.theme_row(theme)
        theme_alive = min(100.0, float(tr.get("zt_count") or 0) * 25.0 + float(tr.get("assist_score") or 0) * 0.5)
        trigger = 100.0 if setup["trigger_zt"] else 75.0

        score = weighted(
            {
                "first_wave": first_wave,
                "pullback": pullback_quality,
                "stage_fit": stage_fit,
                "theme_alive": theme_alive,
                "trigger": trigger,
                "risk": self.risk_adj(row),
            },
            stage_weights(ctx, self.name, WEIGHTS),
        )
        reasons = describe_reasons(
            ctx,
            theme,
            [
                f"首波最高 {setup['peak_board']} 板，回调 {setup['pullback_days']} 日，回撤 {setup['drawdown'] * 100:.0f}%",
                f"回调量能缩至峰值的 {setup['shrink'] * 100:.0f}%",
                "今日涨停确认二波启动" if setup["trigger_zt"] else "今日涨幅≥5%且放量 1.3 倍，二波启动迹象",
            ],
        )
        risks = []
        if _flag(row, "is_one_word"):
            risks.append("一字板次日可能无法买入")
        if setup["shrink"] > 0.6:
            risks.append("回调缩量不够充分，抛压可能未释放")
        if _num(row, "anchor_risk") >= 0.5:
            risks.append("锚定风险偏高，情绪转弱时二波易失败")

        stop_pct = float(self.params.get("stop", -0.06))
        extra_stop = setup["pullback_low"] * 0.99
        return self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=stop_pct,
            target_pct=float(self.params.get("target", 0.12)),
            max_hold=int(self.params.get("max_hold", 8)),
            position_hint=0.20,
            extra_stop=extra_stop,
            meta=setup,
        )
