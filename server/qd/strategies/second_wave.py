"""龙头二波：首波见顶 → 缩量回调 2–6 日 → 首次涨停/放量启动。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num
from qd.strategies.dragon_reflux import detect_dragon_reflux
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
        # 买在分歧：回调期（非涨停、低板）且题材仍有批量涨停的股票进入分歧二波扫描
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
            theme = str(row.get("theme") or "")
            strength = theme_strength.get(theme) or {}
            if _num(strength, "zt_count") < 5 or _num(strength, "max_board") < 2:
                continue
            if ctx.is_exit_only(theme):
                continue
            setup = detect_dragon_reflux(ctx, row, str(row["code"]), theme)
            if setup is None:
                continue
            out.append(self._score(ctx, row, setup))

        # 原有口径：今日涨停/大涨并且放量确认二波启动
        live = ctx.features[
            ctx.features["is_zt"].astype(bool) | (ctx.features["pct_chg"].astype(float) >= 5.0)
        ]
        for _, row in live.iterrows():
            code = str(row["code"])
            theme = str(row.get("theme") or "")
            if ctx.is_exit_only(theme):
                continue
            hist = ctx.hist(code)
            if len(hist) < 14:
                continue
            setup = self._setup(hist, code, ctx)
            if setup is None:
                setup = self._first_yin_setup(hist, code, ctx)
            if setup is None:
                continue
            # v2 门控：退潮题材不做；无「二波启动」时必须有异动空间且资金认可达标
            if ctx.v2_active:
                if ctx.theme_tier(theme) == "退潮":
                    continue
                state = ctx.lifecycle_state(code, theme)
                life = ctx.lifecycle_row(code, theme)
                headroom = ctx.anomaly_headroom(code, theme)
                money = _num(life, "money_score")
                support = ctx.support_score(code, theme)
                if not (
                    state == "二波启动"
                    or ((headroom or 0.0) > 0 and (money >= 60.0 or support >= 60.0))
                ):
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
            "mode": "回调二波",
        }

    def _first_yin_setup(self, hist, code: str, ctx: StrategyContext) -> dict | None:
        """首阴 → 次日放量阳包阴反包，或首阴后 3–5 日平台/MA10 企稳二波。"""
        if len(hist) < 16:
            return None
        data = hist.reset_index(drop=True)
        closes = data["close"].astype(float)
        amounts = data["amount"].astype(float)
        is_zt = data["is_zt"].astype(bool)
        pct = data["pct_chg"].astype(float)
        prev_closes = closes.iloc[:-1]
        prev_pct = pct.iloc[:-1]
        yin_indexes = [index for index in range(len(prev_pct)) if prev_pct.iloc[index] < 0]
        if not yin_indexes:
            return None
        yin_idx = yin_indexes[-1]
        run_start = yin_idx
        while run_start > 0 and (
            prev_pct.iloc[run_start - 1] > 0 or is_zt.iloc[run_start - 1]
        ):
            run_start -= 1
        if yin_idx - run_start < 4:
            return None
        yin_close = float(prev_closes.iloc[yin_idx])
        if float(prev_pct.iloc[yin_idx]) < -5.0:
            return None
        ma5 = float(prev_closes.iloc[max(0, yin_idx - 4): yin_idx + 1].mean())
        ma10 = float(prev_closes.iloc[max(0, yin_idx - 9): yin_idx + 1].mean())
        if yin_close < ma5:
            return None
        base_amount = float(amounts.iloc[max(0, yin_idx - 5): yin_idx].mean())
        yin_amount = float(amounts.iloc[yin_idx])
        if base_amount > 0 and yin_amount > base_amount * 0.8:
            return None

        offset = len(data) - 1 - yin_idx
        if offset < 1 or offset > 5:
            return None
        today = data.iloc[-1]
        today_close = float(today["close"])
        today_pct = float(today["pct_chg"])
        today_amount = float(today["amount"])
        today_zt = bool(today["is_zt"])
        prior_high = float(closes.iloc[max(0, yin_idx - 9): yin_idx + 1].max())
        drawdown = 1 - today_close / prior_high if prior_high > 0 else 0
        mode = ""
        if offset == 1:
            # 反包：放量阳包阴
            if (
                today_pct > 0
                and today_close >= yin_close
                and today_amount >= yin_amount * 1.3
                and (today_zt or today_pct >= 5.0)
            ):
                mode = "首阴反包"
        else:
            boards_today = int(today["boards"])
            if (
                3 <= offset <= 5
                and today_close >= ma10
                and today_close >= prior_high * 0.9
                and boards_today <= 2
                and (today_zt or (today_pct >= 5.0 and today_amount >= base_amount * 1.3))
            ):
                mode = "首阴调整二波"
        if not mode:
            return None
        if mode == "首阴反包":
            if not (-0.05 <= drawdown <= 0.40):
                return None
        elif not (-0.03 <= drawdown <= 0.40):
            return None
        peak_board = int(data["boards"].astype(int).iloc[max(0, yin_idx - 9): yin_idx + 1].max())
        pullback = data.iloc[yin_idx + 1:]
        return {
            "peak_board": peak_board,
            "peak_idx": yin_idx,
            "drawdown": drawdown,
            "shrink": yin_amount / base_amount if base_amount > 0 else 1.0,
            "pullback_low": float(pullback["low"].astype(float).min()) if not pullback.empty else yin_close,
            "pullback_days": offset,
            "trigger_zt": today_zt,
            "prior_anchor": code in ctx.anchor_codes,
            "mode": mode,
            "first_yin_date": str(data.iloc[yin_idx].get("date") or ""),
        }

    @staticmethod
    def _holds_ma10(ctx: StrategyContext, code: str) -> bool:
        hist = ctx.hist(code)
        if hist is None or hist.empty or "close" not in hist.columns:
            return False
        closes = pd.to_numeric(hist["close"], errors="coerce")
        ma10 = closes.rolling(10, min_periods=10).mean()
        if closes.empty or pd.isna(ma10.iloc[-1]):
            return False
        # 决策日收盘不破 MA10 即视为回调未破位
        return bool(closes.iloc[-1] >= ma10.iloc[-1])

    def _score(self, ctx: StrategyContext, row, setup: dict) -> Candidate:
        theme = str(row.get("theme") or "")
        code = str(row["code"])
        mode = str(setup.get("mode") or "")
        prior_anchor = bool(setup.get("prior_anchor", code in ctx.anchor_codes))
        is_divergence = mode in {
            "分歧低吸", "龙头二波·分歧回流", "龙头让位二波", "二波真龙", "高低切",
        } or ("回流" in mode or "分歧" in mode)
        first_wave = 100.0 * (0.6 * min(1.0, setup["peak_board"] / 7.0) + 0.4 * (1.0 if prior_anchor else 0.5))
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
                f"形态「{setup.get('mode', '二波')}」：首波最高 {setup['peak_board']} 板，"
                f"回调 {setup['pullback_days']} 日，回撤 {setup['drawdown'] * 100:.0f}%",
                f"回调量能缩至峰值的 {setup['shrink'] * 100:.0f}%",
                "今日涨停确认二波启动" if setup["trigger_zt"]
                else "分歧日缩量回调，次日低吸" if is_divergence
                else "今日涨幅≥5%且放量 1.3 倍，二波启动迹象",
            ],
        )
        risks = []
        if ctx.v2_active:
            life = ctx.lifecycle_row(str(row["code"]), theme)
            headroom = _num(life, "anomaly_headroom")
            state = str(life.get("state") or "")
            if headroom > 0:
                reasons.append(f"异动安全垫：距 10 日异动阈值仍有 {headroom:.1f}% 空间")
            if state == "二波启动":
                reasons.append("龙头生命周期「二波启动」：分歧后重新涨停且保留异动空间")
        if _flag(row, "is_one_word"):
            risks.append("一字板次日可能无法买入")
        if setup["shrink"] > 0.6:
            risks.append("回调缩量不够充分，抛压可能未释放")
        if _num(row, "anchor_risk") >= 0.5:
            risks.append("锚定风险偏高，情绪转弱时二波易失败")

        headroom = ctx.anomaly_headroom(code, theme) or 0.0
        setup_name = mode if is_divergence else "波段二波"
        if (
            int(setup.get("peak_board") or 0) in (5, 6, 7)
            and headroom >= 10
            and self._holds_ma10(ctx, code)
        ):
            setup_name = (
                f"绕异动二波·{setup_name}" if is_divergence else "绕异动二波"
            )
            reasons.append(
                f"选强镜头「{setup_name}」：{int(setup['peak_board'])} 板后回调，"
                f"异动剩余 {headroom:.1f}pp"
            )
        support = ctx.support_score(code, theme)
        take_profit_mode = str(setup.get("take_profit_mode") or "")
        if not take_profit_mode and support >= 60 and setup_name in (
            "绕异动二波", "绕异动二波·分歧低吸", "先于", "启动最强", "分歧低吸"
        ):
            take_profit_mode = "trailing"
        if take_profit_mode:
            reasons.append(f"承接分 {support:.0f}≥60，强势票移动止损不设固定止盈")
        labels = ctx.identity_labels(code, theme)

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
            setup=setup_name,
            take_profit_mode=take_profit_mode,
            identity_labels=labels,
            meta={
                **setup,
                "setup": setup_name,
                "take_profit_mode": take_profit_mode,
                "anomaly_headroom": round(headroom, 2),
                "support_score": round(support, 2),
            },
        )
