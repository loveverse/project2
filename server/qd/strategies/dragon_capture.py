"""擒龙：修复/启动/发酵阶段，题材龙头或市场最高板。

官方涨停池可用时优先使用封单额、首封时间与炸板次数；
一字板只作为观察，不给可执行计划；ST/退市/流动性不足/开盘即涨停不进入候选。
"""

from __future__ import annotations

import math

import pandas as pd

from qd.features.ladder import first_seal_minutes
from qd.strategies.base import (
    FORBIDDEN_STAGES,
    Candidate,
    Strategy,
    StrategyContext,
    _flag,
    _num,
)
from qd.strategies.scoring import describe_reasons, ret_over, stage_weights, theme_heat_score, weighted
from qd.utils.symbols import is_st_name, limit_percent

WEIGHTS = {
    "theme_heat": 0.25,
    "ladder": 0.20,
    "leader_strength": 0.20,
    "assist": 0.15,
    "history": 0.10,
    "risk": 0.10,
}

DEFAULT_MIN_AMOUNT_20D = 5_000_0000.0  # 5000 万
_OPEN_LIMIT_TOL = 0.005
_LATE_SEAL_MINUTES = 840.0  # 14:00 后首封视为弱封
_MAX_RET5 = 0.50

# v2 主线状态：旧 theme_daily 用「小主线/大主线」，v2 统一为「主线」
_MAINLINE_STATES = ("小主线", "大主线", "主线")
_CONFIRMED_THEME_STATES = ("首板潮", "小主线", "大主线", "主线")
_V2_SKIP_LIFECYCLE = ("分歧", "分歧/首阴", "退潮")
_V2_LEADER_REASON_STATES = ("确认", "加速")


class DragonCapture(Strategy):
    name = "dragon_capture"
    # 混沌阶段只在题材结构明确（首板潮/小主线/大主线）时参与；轮动不追
    stages = ("修复", "启动", "发酵", "混沌")

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        # 冰点/退潮禁买；高潮/分歧不新增擒龙（交给高低切与观察）
        if ctx.stage in FORBIDDEN_STAGES or ctx.stage not in self.stages:
            return []
        if ctx.stage == "混沌" and self._theme_regime(ctx) not in _MAINLINE_STATES:
            return []

        out: list[Candidate] = []
        seen: set[str] = set()

        themes = ctx.themes
        if themes is not None and not themes.empty:
            live = themes[themes["zt_count"].astype(float) >= 2].sort_values(
                ["heat", "zt_count", "theme"], ascending=[False, False, True]
            ).head(8)
        else:
            live = themes

        if live is not None:
            for _, tr in live.iterrows():
                self._append(ctx, out, seen, str(tr.get("leader_code") or ""), tr.to_dict())

        # 市场总龙头即使题材一般也纳入；与题材龙头重复时只保留一次
        anchor_code = str(ctx.market.get("anchor_code") or "")
        if anchor_code and anchor_code not in seen:
            row = ctx.row(anchor_code)
            theme = str(row.get("theme") or "") if row is not None else ""
            self._append(ctx, out, seen, anchor_code, ctx.theme_row(theme))

        out.sort(key=lambda c: (-c.score, c.code))
        return out[: int(self.params.get("top_n", 5))]

    @staticmethod
    def _theme_regime(ctx: StrategyContext) -> str:
        # v2 主线引擎优先：reason_regime 为 主线/轮动/一日游/混沌；
        # 旧库没有该字段时回退 theme_regime。
        regime = str(ctx.market.get("reason_regime") or ctx.market.get("theme_regime") or "")
        if regime and regime != "混沌":
            return regime
        if regime == "混沌":
            return regime
        # 回测/单测上下文可能没有市场级字段，退回当日最强题材的结构
        if ctx.themes is None or ctx.themes.empty or "theme_state" not in ctx.themes.columns:
            return ""
        top = ctx.themes.sort_values(["heat", "zt_count", "theme"], ascending=[False, False, True]).iloc[0]
        return str(top.get("theme_state") or "")

    def _append(
        self,
        ctx: StrategyContext,
        out: list[Candidate],
        seen: set[str],
        code: str,
        theme_row: dict,
    ) -> None:
        if not code or code in seen:
            return
        row = ctx.row(code)
        if row is None or not _flag(row, "is_zt"):
            return
        boards = int(_num(row, "boards"))
        theme = str(row.get("theme") or theme_row.get("theme") or "")
        anchor_code = str(ctx.market.get("anchor_code") or "")
        # v2 门控：仅在 v2 题材强度存在时生效，v2 为空保持旧行为
        if ctx.v2_active:
            if ctx.theme_tier(theme) == "一日游":
                return
            quad = ctx.quadrant(code, theme)
            if quad == "放弃":
                return
            if quad == "孤军独苗" and boards > 1:
                return
            if ctx.lifecycle_state(code, theme) in _V2_SKIP_LIFECYCLE and code != anchor_code:
                return
        theme_state = str(theme_row.get("theme_state") or "")
        theme_days = int(_num(theme_row, "theme_days"))
        zt_count = int(_num(theme_row, "zt_count"))
        leader_code = str(theme_row.get("leader_code") or "")
        rotation = self._theme_regime(ctx) == "轮动"
        # 批量首板爆发或主线启动时允许 1 板卡位，但只做题材内封单/首封第一的那一只
        first_board_burst = bool(
            boards == 1
            and theme_state in ("首板潮", "主线")
            and zt_count >= 4
            and leader_code == code
        )
        if boards < 2 and not first_board_burst:
            return
        # 普通题材的连板不追；只做已确认结构（首板潮/小主线/大主线/主线），市场总龙头例外
        if boards >= 2 and theme_state not in _CONFIRMED_THEME_STATES and code != anchor_code:
            return
        # 轮动行情不追 2 板以上，只在首板潮里做低位卡位
        if rotation and boards >= 2:
            return
        # 混沌阶段只做已确认结构：不做首板潮卡位，连板需持续 2 日以上的主线
        if ctx.stage == "混沌":
            if first_board_burst:
                return
            if boards >= 2 and not (theme_state in _MAINLINE_STATES and theme_days >= 2):
                return
        gap_reason = self._gap_guard(ctx, row, boards)
        if gap_reason:
            return
        meta, risks = self._eligibility(ctx, row)
        if meta is None:  # ST/退市/流动性不足/开盘即涨停：不进入候选
            return
        meta["theme_state"] = theme_state
        meta["theme_days"] = theme_days
        meta["first_board_burst"] = first_board_burst
        meta["rebound_burst"] = bool(first_board_burst and theme_days >= 2)
        meta["rotation"] = rotation
        cand = self._score(ctx, row, theme_row, boards, meta, risks)
        if ctx.v2_active:
            if ctx.quadrant(code, theme) == "真龙头/主升":
                cand.reasons.append("双轴四象限「真龙头/主升」：资金认可与板块跟进同步走强")
            state = ctx.lifecycle_state(code, theme)
            if state in _V2_LEADER_REASON_STATES:
                cand.reasons.append(f"龙头生命周期「{state}」：龙头地位已获市场确认")
        seen.add(code)
        out.append(cand)

    def _eligibility(self, ctx: StrategyContext, row) -> tuple[dict | None, list[str]]:
        code = str(row["code"])
        name = str(row.get("name") or "")
        is_st = _flag(row, "is_st") or is_st_name(name)
        if is_st:
            return None, []

        one_word = _flag(row, "is_one_word")
        exclude_one_word = bool(self.params.get("exclude_one_word", True))
        open_gap = self._open_gap(row)
        limit = limit_percent(code, is_st)
        if not one_word and open_gap >= limit - _OPEN_LIMIT_TOL:
            return None, []

        liquidity_ok, avg_amount = self._liquidity(ctx, row)
        if not liquidity_ok:
            return None, []

        min_amount = float(self.params.get("min_amount_20d", DEFAULT_MIN_AMOUNT_20D) or 0)
        blocked_by_one_word = bool(one_word and exclude_one_word)
        meta = {
            "is_one_word": bool(one_word),
            "boards": int(_num(row, "boards")),
            "seal_quality": round(_num(row, "seal_quality"), 4),
            "open_gap": round(open_gap, 4),
            "liquidity_ok": bool(liquidity_ok),
            "avg_amount_20d": round(avg_amount, 2),
            "min_amount_20d": min_amount,
            "executable": not blocked_by_one_word,
        }
        risks: list[str] = []
        if blocked_by_one_word:
            risks.append("今日一字板，次日大概率高开或直接涨停，无法按计划买入，仅观察")
            risks.append("一字板不进入可执行计划，等开板换手后再评估")
        return meta, risks

    @staticmethod
    def _open_gap(row) -> float:
        open_ = _num(row, "open")
        preclose = _num(row, "preclose")
        if preclose <= 0 or open_ <= 0:
            return 0.0
        return open_ / preclose - 1

    @staticmethod
    def _gap_guard(ctx: StrategyContext, row, boards: int) -> str:
        """次日高开跳空/兑现风险过滤：炸板、短线过热、尾盘弱封。"""
        broken_times = _num(row, "official_broken_times")
        if broken_times >= 2:
            return f"T 日炸板 {int(broken_times)} 次，次日高开不确定性高"
        if boards >= 2 and ret_over(ctx.hist(str(row["code"])), 5) >= _MAX_RET5:
            return "近 5 日涨幅已超过 50%，次日高开兑现抛压大"
        seal = _num(row, "seal_quality")
        if boards >= 2 and seal <= 0.35:
            return "封板质量偏低，次日容易低开或冲高回落"
        raw = row["official_first_seal"] if "official_first_seal" in row.index else None
        minutes = first_seal_minutes(raw)
        if boards == 1 and minutes is not None and minutes >= _LATE_SEAL_MINUTES:
            return "首封晚于 14:00，尾盘弱封，次日高开概率低"
        return ""

    def _liquidity(self, ctx: StrategyContext, row) -> tuple[bool, float]:
        min_amount = float(self.params.get("min_amount_20d", DEFAULT_MIN_AMOUNT_20D) or 0)
        hist = ctx.hist(str(row["code"]))
        if hist is not None and not hist.empty and "amount" in hist.columns:
            avg = float(hist["amount"].astype(float).tail(20).mean())
        else:
            avg = _num(row, "amount")
        if avg <= 0:
            avg = _num(row, "amount")
        return bool(avg >= min_amount), avg

    @staticmethod
    def _seal_amount_score(ctx: StrategyContext, row, theme: str, fallback: float) -> float:
        amount = _num(row, "official_seal_amount")
        if amount <= 0:
            return min(1.0, max(0.0, fallback))
        if ctx.features is not None and not ctx.features.empty and "official_seal_amount" in ctx.features.columns:
            peers = ctx.features[
                (ctx.features["theme"].astype(str) == theme)
                & ctx.features["is_zt"].astype(bool)
            ]
            values = pd.to_numeric(peers["official_seal_amount"], errors="coerce").dropna()
            if not values.empty:
                return float((values <= amount).mean())
        # 题材内没有官方封单对比样本时用对数归一化（10 亿封单视为满分）
        return min(1.0, math.log1p(amount) / math.log1p(1_000_000_000.0))

    @staticmethod
    def _first_seal_score(row, fallback: float) -> float:
        raw = row["official_first_seal"] if "official_first_seal" in row.index else None
        minutes = first_seal_minutes(raw)
        if minutes is None:
            return min(1.0, max(0.0, fallback))
        return max(0.0, min(1.0, 1.0 - (minutes - 570.0) / 330.0))

    def _score(
        self,
        ctx: StrategyContext,
        row,
        theme_row: dict,
        boards: int,
        meta: dict,
        risks: list[str],
    ) -> Candidate:
        theme = str(row.get("theme") or "")
        tr = theme_row or ctx.theme_row(theme)
        theme_state = str(meta.get("theme_state") or tr.get("theme_state") or "")
        first_board_burst = bool(meta.get("first_board_burst"))
        theme_heat = theme_heat_score(ctx, theme)
        ladder = float(tr.get("ladder_score") or 0.0)
        if first_board_burst:
            # 首板潮本身没有连板梯队，用题材广度替代，避免梯队项直接归零
            ladder = max(ladder, float(tr.get("breadth_score") or 50.0))
        assist = float(tr.get("assist_score") or 0.0)
        assist_count = int(tr.get("assist_count") or 0)
        max_board = int(tr.get("max_board") or boards)
        seal = _num(row, "seal_quality")
        seal_score = self._seal_amount_score(ctx, row, theme, seal)
        first_score = self._first_seal_score(row, seal)

        board_term = 0.55 if first_board_burst else min(1.0, boards / 7.0)
        leader_strength = 100.0 * (
            0.35 * board_term
            + 0.25 * seal
            + 0.20 * seal_score
            + 0.10 * first_score
            + 0.10 * (1.0 if _flag(row, "is_zt") else 0.0)
        )
        if meta.get("is_one_word") and not meta.get("executable", False):
            leader_strength *= 0.85
        # 历史期望由 M8 学习模块提供；当前无成交样本时用中性 50
        history = 50.0

        score = weighted(
            {
                "theme_heat": theme_heat,
                "ladder": ladder,
                "leader_strength": leader_strength,
                "assist": assist,
                "history": history,
                "risk": self.risk_adj(row),
            },
            stage_weights(ctx, self.name, WEIGHTS),
        )

        structure_reason = f"题材结构「{theme_state or '普通'}」"
        if first_board_burst:
            if meta.get("rebound_burst"):
                structure_reason += (
                    f"：老题材回流再爆发（已持续 {int(meta.get('theme_days') or 0)} 日），"
                    "按封单/首封卡位，不做跟风首板"
                )
            else:
                structure_reason += "：批量首板爆发，按封单/首封卡位，不做跟风首板"
        elif meta.get("rotation"):
            structure_reason += "：轮动行情，无持续主线，只做最强首板卡位"

        reasons = describe_reasons(
            ctx,
            theme,
            [
                self._leader_reason(ctx, row, boards, tr, theme),
                f"{structure_reason}",
                f"助攻数 {assist_count} 家，助攻平均涨幅 {float(tr.get('assist_avg_ret') or 0):.1f}%，"
                f"梯队位置 {ladder:.0f} 分（题材最高 {max_board} 板）",
                f"封单额 {self._fmt_amount(row)}，首封时间 {self._fmt_first_seal(row)}",
            ],
        )
        if first_board_burst:
            risks.append("首板潮卡位只参与题材内封单/首封第一；次日高开超过触发上限或一字板买不到时不追")
        if meta.get("rotation"):
            risks.append("题材轮动，持续性弱，仓位减半且不追 2 板以上")
        if _num(row, "anchor_risk") >= 0.5:
            risks.append("锚定风险偏高，锚断板/炸板时需放弃")
        if ctx.stage == "修复":
            risks.append("修复阶段持续性未确认，仓位按修复上限执行")
        if ctx.stage == "混沌":
            risks.append("混沌阶段题材结构未确认，次日冲高兑现概率高，只做低仓位试错")

        cap = float(ctx.config.get("risk", {}).get("stage_position_cap", {}).get("修复", 0.30))
        if meta.get("is_one_word") and not meta.get("executable", False):
            hint = 0.0
        else:
            base_hint = {"修复": 0.15, "启动": 0.25, "发酵": 0.25, "混沌": 0.08}.get(ctx.stage, 0.15)
            hint = min(cap, base_hint)
            if first_board_burst:
                hint *= 0.50
            if meta.get("rotation"):
                hint *= 0.60
        return self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("stop", -0.05)),
            target_pct=float(self.params.get("target", 0.10)),
            max_hold=int(self.params.get("max_hold", 5)),
            position_hint=hint,
            meta={
                "theme_heat": round(theme_heat, 2),
                "theme_state": theme_state,
                "theme_days": int(meta.get("theme_days") or 0),
                "first_board_burst": first_board_burst,
                "rebound_burst": bool(meta.get("rebound_burst")),
                "rotation": bool(meta.get("rotation")),
                "ladder": ladder,
                "assist": assist,
                "is_one_word": meta["is_one_word"],
                "boards": meta["boards"],
                "seal_quality": meta["seal_quality"],
                "open_gap": meta["open_gap"],
                "liquidity_ok": meta["liquidity_ok"],
                "executable": meta["executable"],
                "avg_amount_20d": meta["avg_amount_20d"],
                "official_seal_amount": round(_num(row, "official_seal_amount"), 2),
                "official_first_seal": str(row.get("official_first_seal") or ""),
            },
        )

    @staticmethod
    def _leader_reason(ctx: StrategyContext, row, boards: int, tr: dict, theme: str) -> str:
        code = str(row["code"])
        roles = []
        anchor_code = str(ctx.market.get("anchor_code") or "")
        if anchor_code and code == anchor_code:
            roles.append("市场锚")
        if str(tr.get("leader_code") or "") == code:
            roles.append("题材锚")
        if boards == 1 and str(tr.get("theme_state") or "") == "首板潮":
            roles.append("首板卡位")
        role = "/".join(roles) if roles else "龙头"
        max_board = int(tr.get("max_board") or boards)
        return (
            f"{role} {code} {boards} 板（题材最高 {max_board} 板），"
            f"封单额 {DragonCapture._fmt_amount(row)}，首封时间 {DragonCapture._fmt_first_seal(row)}，"
            f"助攻数 {int(tr.get('assist_count') or 0)}，梯队位置 {float(tr.get('ladder_score') or 0):.0f} 分"
        )

    @staticmethod
    def _fmt_amount(row) -> str:
        amount = _num(row, "official_seal_amount")
        if amount <= 0:
            return "缺失"
        if amount >= 1e8:
            return f"{amount / 1e8:.2f} 亿"
        return f"{amount / 1e4:.0f} 万"

    @staticmethod
    def _fmt_first_seal(row) -> str:
        raw = row["official_first_seal"] if "official_first_seal" in row.index else None
        minutes = first_seal_minutes(raw)
        if minutes is None:
            return "缺失"
        hour = int(minutes // 60)
        minute = int(minutes % 60)
        return f"{hour:02d}:{minute:02d}"
