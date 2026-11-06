"""低位 1 进 2：题材启动/确认日的首个低位首板，次日高开 2%–7% 接力。

口径（对齐 ``align-taoguba-dragon-identity`` spec「选强五镜头 / 低位1进2」）：
- 今日首板（``boards==1``）、非一字、非 ST、非北交所；
- 流通市值 ≤100 亿（20cm ≤150 亿），缺失时允许但注明；
- 首封 ≤10:30，封单/流通 ≥0.5%（有数据时），炸板 ≤1 次；
- 题材层级为启动/确认/主线，或个股带「先于」定位。
"""

from __future__ import annotations

from qd.features.ladder import first_seal_minutes
from qd.features.theme_view import parse_json
from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num, _text
from qd.utils.symbols import is_st_name, limit_percent

_ALLOWED_TIERS = ("主线", "确认", "启动")
_MIN_SEAL_RATIO = 0.005
_EARLY_SEAL = 10 * 60 + 30
_TIER_BONUS = {"主线": 10.0, "确认": 8.0, "启动": 5.0}


class FirstBoardToSecond(Strategy):
    name = "first_board_to_second"
    stages = ()

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        out: list[Candidate] = []
        if ctx.features is None or ctx.features.empty:
            return out
        for _, row in ctx.features.iterrows():
            code = _text(row.get("code"))
            name = _text(row.get("name"))
            if not code or not _flag(row, "is_zt"):
                continue
            if int(_num(row, "boards")) != 1:
                continue
            if _flag(row, "is_one_word"):
                continue
            if _flag(row, "is_st") or is_st_name(name):
                continue
            if limit_percent(code) >= 0.30 or code.startswith(("4", "8", "92")):
                # 北交所 30cm 波动与流动性口径不同，不做 1 进 2
                continue
            theme = _text(row.get("theme"))
            if ctx.is_exit_only(theme):
                continue

            metrics = parse_json(ctx.theme_role(code, theme).get("metrics_json"))
            minutes = first_seal_minutes(row.get("official_first_seal")) or first_seal_minutes(
                metrics.get("first_seal_time")
            )
            if minutes is None or minutes > _EARLY_SEAL:
                continue
            if _num(row, "official_broken_times") > 1:
                continue

            labels = ctx.identity_labels(code, theme)
            tier = ctx.theme_tier(theme)
            if tier not in _ALLOWED_TIERS and "先于" not in labels:
                continue

            cap = _num(metrics, "float_market_cap")
            cap_limit = 150e8 if limit_percent(code) >= 0.20 else 100e8
            if cap > 0 and cap > cap_limit:
                continue
            seal = _num(row, "official_seal_amount") or _num(metrics, "seal_amount")
            ratio = seal / cap if seal > 0 and cap > 0 else 0.0
            if ratio > 0 and ratio < _MIN_SEAL_RATIO:
                continue

            support = ctx.support_score(code, theme)
            out.append(
                self._score(
                    ctx, row, tier, minutes, ratio, cap, cap_limit, support, labels
                )
            )
        top_n = int(self.params.get("top_n", 5))
        return sorted(out, key=lambda c: (-c.score, c.code))[:top_n]

    def _score(
        self,
        ctx: StrategyContext,
        row,
        tier: str,
        minutes: float,
        ratio: float,
        cap: float,
        cap_limit: float,
        support: float,
        labels: list[str],
    ) -> Candidate:
        code = _text(row.get("code"))
        theme = _text(row.get("theme"))
        amount = _num(row, "amount")
        score = 60.0
        if minutes <= 9 * 60 + 35:
            score += 10.0
        elif minutes <= 10 * 60:
            score += 7.0
        else:
            score += 4.0
        if ratio >= 0.01:
            score += 10.0
        elif ratio >= _MIN_SEAL_RATIO:
            score += 6.0
        score += _TIER_BONUS.get(tier, 0.0)
        score += min(5.0, amount / 1e8)
        if "先于" in labels:
            score += 5.0
        score = min(100.0, round(score, 2))

        first_text = f"{int(minutes // 60):02d}:{int(minutes % 60):02d}"
        reasons = [
            f"低位 1 进 2：首板，首封 {first_text}，题材层级「{tier or '未评级'}」",
            f"封单/流通 {ratio * 100:.2f}%，成交额 {amount / 1e8:.2f} 亿",
            "T+1 高开 2%~7% 且不破昨收买入；一字板/低开≤-2% 放弃",
        ]
        if "先于" in labels:
            reasons.append("个股定位含「先于」，优先于普通首板")
        risks = [
            "1 进 2 失败率高，次日高开超过 7%或一字板不追",
            "断板即走，不做补仓",
        ]
        if cap <= 0:
            risks.append("流通市值数据缺失，未做 ≤100 亿校验")
        if ratio <= 0:
            risks.append("封单/流通数据缺失，未做封单强度校验")
        if cap > cap_limit * 0.9:
            risks.append(f"流通市值接近 {cap_limit / 1e8:.0f} 亿上限，弹性有限")

        take_profit_mode = "trailing" if support >= 60 else ""
        if take_profit_mode:
            reasons.append(f"日线承接分 {support:.0f}≥60，按强势票移动止损")

        cand = self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("stop", -0.06)),
            target_pct=float(self.params.get("target", 0.10)),
            max_hold=int(self.params.get("max_hold", 3)),
            position_hint=0.15,
            extra_stop=_num(row, "low") or None,
            setup="低位1进2",
            take_profit_mode=take_profit_mode,
            identity_labels=labels,
            meta={
                "gap_low": 0.02,
                "gap_high": 0.07,
                "boards": 1,
                "first_seal": first_text,
                "seal_ratio": round(ratio, 4),
                "float_market_cap": round(cap, 2),
                "theme_tier": tier,
                "support_score": round(support, 2),
            },
        )
        cand.buy_condition = "T+1 高开 2%~7% 且不破昨收买入；一字板/低开≤-2% 放弃"
        return cand
