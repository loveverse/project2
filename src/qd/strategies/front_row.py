"""前排打板：T 日收盘锁定主线上已涨停的前排，T+1 封板时按涨停价买入。

与其它策略的差别在成交口径（``entry_mode='limit_seal'``）：
- 选股只用 ≤T 的数据，T+1 才执行，绝不提前使用次日行情选股；
- T+1 开盘即涨停（一字板）视为排队买不到，直接放弃；
- T+1 盘中触及涨停按涨停价成交（日线近似）；
- 收盘仍封住且全天未炸板视为打板成功，炸板则按失败由止损/次日卖出处理。
"""

from __future__ import annotations

import math

from qd.features.ladder import first_seal_minutes
from qd.features.theme_view import parse_json
from qd.strategies.base import (
    FORBIDDEN_STAGES,
    Candidate,
    Strategy,
    StrategyContext,
    _flag,
    _num,
    _text,
    shot_setup,
)
from qd.strategies.scoring import describe_reasons
from qd.utils.symbols import is_st_name

_MAINLINE_TIERS = ("主线", "启动", "确认")
_TIER_WEIGHT = {"主线": 25.0, "确认": 20.0, "启动": 18.0, "轮动": 8.0}
_MIN_SEAL_RATIO = 0.003
_STAGE_HINT = {"修复": 0.15, "启动": 0.25, "发酵": 0.25, "高潮": 0.20, "分歧": 0.10}


class FrontRowLimitUp(Strategy):
    """前排打板：只做已确认主线上、T 日封板质量尚可的前排个股。"""

    name = "front_row_limit_up"
    # 只在情绪向上或高位延续阶段做打板；分歧/混沌阶段炸板率过高
    stages = ("修复", "启动", "发酵", "高潮")

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        if ctx.stage in FORBIDDEN_STAGES or ctx.stage not in self.stages:
            return []
        features = ctx.features
        if features is None or features.empty:
            return []

        params = self.params
        require_mainline = bool(params.get("require_mainline", True))
        require_front = bool(params.get("require_front", True))
        min_front_boards = int(params.get("min_front_boards", 2))
        latest_seal = str(params.get("latest_seal", "10:30"))
        latest_seal_min = self._seal_minutes(latest_seal)
        min_amount = float(params.get("min_amount", 1e8))
        min_avg_amount = float(params.get("min_amount_20d", 5_000_0000.0))
        max_boards = int(params.get("max_boards", 0))
        top_n = int(params.get("top_n", 6))
        stop_pct = float(params.get("stop", -0.06))
        target_pct = float(params.get("target", 0.10))
        max_hold = int(params.get("max_hold", 3))

        out: list[Candidate] = []
        for _, row in features.iterrows():
            code = _text(row.get("code"))
            if not code or not _flag(row, "is_zt"):
                continue
            name = _text(row.get("name"))
            if _flag(row, "is_st") or is_st_name(name):
                continue
            if _flag(row, "is_dt") or _flag(row, "is_broken"):
                continue
            boards = int(_num(row, "boards"))
            if boards < 1 or (max_boards and boards > max_boards):
                continue
            # T 日就炸板多次的票次日封板质量差，不属于前排
            if _num(row, "official_broken_times") >= 2:
                continue
            amount = _num(row, "amount")
            if amount < min_amount:
                continue
            theme = _text(row.get("theme"))
            # 已终结题材禁止买入
            if ctx.is_exit_only(theme):
                continue
            # 选强镜头排除项：一字板、封单/流通 <0.3%
            if _flag(row, "is_one_word"):
                continue
            metrics = parse_json(ctx.theme_role(code, theme).get("metrics_json"))
            seal = _num(row, "official_seal_amount") or _num(metrics, "seal_amount")
            cap = _num(metrics, "float_market_cap")
            if seal > 0 and cap > 0 and seal / cap < _MIN_SEAL_RATIO:
                continue
            if require_mainline:
                tier = ctx.theme_tier(theme)
                if tier and tier not in _MAINLINE_TIERS:
                    continue
            else:
                tier = ctx.theme_tier(theme)
            # 前排：题材龙头，或至少 2 板；1 板跟风不做接力
            if require_front and not (
                self._is_leader(ctx, row) or boards >= min_front_boards
            ):
                continue
            # 尾盘弱封不属于前排，次日炸板概率高
            minutes = first_seal_minutes(row.get("official_first_seal"))
            if (
                latest_seal_min is not None
                and minutes is not None
                and minutes > latest_seal_min
            ):
                continue
            avg_amount = self._avg_amount(ctx, code, amount)
            if avg_amount < min_avg_amount:
                continue

            score = self._score(ctx, row, boards, tier, amount)
            hint = self._position_hint(ctx)
            cand = self._candidate(
                ctx, row, score, hint, stop_pct, target_pct, max_hold, boards, tier
            )
            out.append(cand)

        out.sort(key=lambda c: (-c.score, c.code))
        return out[:top_n]

    def _candidate(
        self,
        ctx: StrategyContext,
        row,
        score: float,
        hint: float,
        stop_pct: float,
        target_pct: float,
        max_hold: int,
        boards: int,
        tier: str,
    ) -> Candidate:
        theme = _text(row.get("theme"))
        code = _text(row.get("code"))
        minutes = first_seal_minutes(row.get("official_first_seal"))
        seal_amount = _num(row, "official_seal_amount")
        setup = shot_setup(ctx, row, tier)
        labels = ctx.identity_labels(code, theme)
        first_text = self._fmt_first_seal(minutes)
        reasons = describe_reasons(
            ctx,
            theme,
            [
                f"前排打板：{boards} 板，题材层级「{tier or '未评级'}」",
                f"封单额 {self._fmt_amount(seal_amount)}，首封 {first_text}",
                f"成交额 {_num(row, 'amount') / 1e8:.2f} 亿",
            ],
        )
        risks = [
            "T+1 一字板排队买不到，不追",
            "日线近似：盘中触及涨停按涨停价成交，收盘炸板按失败处理",
            "打板失败次日按止损/冲高卖出，不做补仓",
        ]
        if tier == "启动":
            risks.append("启动层级持续性未确认，仓位按启动上限执行")
        cand = self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=stop_pct,
            target_pct=target_pct,
            max_hold=max_hold,
            position_hint=hint,
            meta={
                "entry_mode": "limit_seal",
                "stop_pct": stop_pct,
                "target_pct": target_pct,
                "boards": boards,
                "theme_tier": tier,
                "official_seal_amount": round(seal_amount, 2),
                "official_first_seal": first_text,
                "setup": setup,
                "identity_labels": labels,
            },
            setup=setup,
            identity_labels=labels,
        )
        cand.entry_mode = "limit_seal"
        cand.buy_condition = "T+1 封板时按涨停价买入；一字板不买；收盘炸板次日止损"
        return cand

    def _position_hint(self, ctx: StrategyContext) -> float:
        hint = _STAGE_HINT.get(ctx.stage, 0.10)
        cap = float(
            ((ctx.config.get("risk", {}) or {}).get("stage_position_cap", {}) or {}).get(
                ctx.stage, hint
            )
        )
        return max(0.0, min(hint, cap))

    @staticmethod
    def _avg_amount(ctx: StrategyContext, code: str, fallback: float) -> float:
        hist = ctx.hist(code)
        if hist is None or hist.empty or "amount" not in hist.columns:
            return fallback
        values = hist["amount"].astype(float).tail(20)
        return float(values.mean()) if not values.empty else fallback

    @staticmethod
    def _is_leader(ctx: StrategyContext, row) -> bool:
        theme = _text(row.get("theme"))
        code = _text(row.get("code"))
        if not theme or not code:
            return False
        tr = ctx.theme_row(theme)
        return _text(tr.get("leader_code")) == code

    def _score(self, ctx: StrategyContext, row, boards: int, tier: str, amount: float) -> float:
        pct = max(0.0, _num(row, "pct_chg"))
        score = 40.0 + min(boards, 6) * 8.0 + _TIER_WEIGHT.get(tier, 0.0)
        score += min(pct, 20.0) * 0.5
        score += min(amount / 1e8, 5.0)
        minutes = first_seal_minutes(row.get("official_first_seal"))
        if minutes is not None:
            if minutes <= 600:
                score += 8.0
            elif minutes <= 660:
                score += 5.0
            elif minutes <= 780:
                score += 2.0
        seal = _num(row, "official_seal_amount")
        if seal > 0:
            score += min(5.0, math.log1p(seal) / math.log1p(1_000_000_000.0) * 5.0)
        if self._is_leader(ctx, row):
            score += 5.0
        return min(100.0, score)

    @staticmethod
    def _seal_minutes(text: str) -> float | None:
        """把 ``HH:MM`` 转换成分级分钟；空值/非法值返回 None（不做封板时间过滤）。"""
        raw = str(text or "").strip()
        if not raw or ":" not in raw:
            return None
        try:
            hour, minute = raw.split(":")[:2]
            return float(int(hour) * 60 + int(minute))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _fmt_amount(amount: float) -> str:
        if amount <= 0:
            return "缺失"
        if amount >= 1e8:
            return f"{amount / 1e8:.2f} 亿"
        return f"{amount / 1e4:.0f} 万"

    @staticmethod
    def _fmt_first_seal(minutes: float | None) -> str:
        if minutes is None:
            return "缺失"
        return f"{int(minutes // 60):02d}:{int(minutes % 60):02d}"
