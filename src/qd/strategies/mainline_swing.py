"""主线波段：主线题材中的中军/前排趋势股，不依赖当日涨停。

打板类策略在 v2 题材表上线后候选过少，本策略只要求题材处于主线状态、
日内温和上涨且短线未过热，允许买入主线中的容量核心或前排趋势股。
"""

from __future__ import annotations

import pandas as pd

from qd.features.theme_view import parse_json
from qd.strategies.base import (
    Candidate,
    Strategy,
    StrategyContext,
    _flag,
    _num,
    shot_setup,
)
from qd.strategies.scoring import ret_over
from qd.utils.symbols import is_st_name

ROLE_MID = "中军/容量核心"
ROLE_FRONT = "前排/空间龙"
ROLE_PIONEER = "情绪先锋"
ROLE_ORDER = (ROLE_MID, ROLE_FRONT, ROLE_PIONEER)
ROLE_WEIGHT = {ROLE_MID: 1.0, ROLE_FRONT: 0.85, ROLE_PIONEER: 0.7}

MAX_THEMES = 6
MAX_PER_THEME = 2
DEFAULT_MIN_AMOUNT_20D = 5_000_0000.0  # 5000 万
MAX_PCT_CHG = 9.5
MAX_RET5 = 0.35


class MainlineSwing(Strategy):
    name = "mainline_swing"
    # 除冰点/退潮外的阶段都允许；阶段门控由 Strategy.eligible 统一处理
    stages = ()

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        themes = ctx.themes
        if (
            themes is None
            or themes.empty
            or not {"theme_state", "zt_count", "rs_5d", "heat"}.issubset(themes.columns)
        ):
            return []

        live = themes[
            themes["theme_state"].astype(str).isin(("主线", "启动"))
            & (pd.to_numeric(themes["zt_count"], errors="coerce").fillna(0.0) >= 3)
            & (pd.to_numeric(themes["rs_5d"], errors="coerce").fillna(0.0) > 0)
        ].sort_values(["heat", "zt_count", "theme"], ascending=[False, False, True])
        if live.empty:
            return []

        out: list[Candidate] = []
        seen: set[str] = set()
        for _, tr in live.head(MAX_THEMES).iterrows():
            theme_row = tr.to_dict()
            theme = str(tr.get("theme") or tr.get("theme_name") or "")
            theme_code = str(tr.get("theme_code") or tr.get("theme_id") or "")
            if not theme:
                continue
            if ctx.theme_tier(theme) == "退潮" or ctx.is_exit_only(theme):
                continue

            picked = 0
            for role_row in self._role_rows(ctx, theme, theme_code):
                if picked >= MAX_PER_THEME:
                    break
                code = str(role_row.get("code") or "")
                if not code or code in seen:
                    continue
                prepared = self._prepare(ctx, code, theme, role_row.get("role"))
                if prepared is None:
                    continue
                row, avg_amount, ret5 = prepared
                role = str(role_row.get("role") or "")
                cand = self._score(ctx, row, theme_row, theme, role, role_row, ret5, avg_amount)
                seen.add(code)
                picked += 1
                out.append(cand)

        out.sort(key=lambda c: (-c.score, c.code))
        return out[: int(self.params.get("top_n", 5))]

    @staticmethod
    def _role_rows(
        ctx: StrategyContext, theme: str, theme_code: str
    ) -> list[dict[str, object]]:
        """按 中军 → 前排 → 情绪先锋 的优先级展开题材角色。"""
        roles = ctx.theme_roles
        if roles is None or roles.empty or "code" not in roles.columns:
            return []
        mask = pd.Series(False, index=roles.index)
        if "theme_id" in roles.columns and theme_code:
            mask |= roles["theme_id"].astype(str) == theme_code
        if "theme_name" in roles.columns and theme:
            mask |= roles["theme_name"].astype(str) == theme
        subset = roles[mask]
        if subset.empty:
            return []

        ordered: list[dict[str, object]] = []
        for role in ROLE_ORDER:
            part = subset[subset["role"].astype(str) == role]
            if part.empty:
                continue
            if "role_rank" in part.columns:
                part = part.assign(
                    _rank=pd.to_numeric(part["role_rank"], errors="coerce").fillna(1.0)
                ).sort_values(["_rank", "code"], kind="stable")
            else:
                part = part.sort_values("code", kind="stable")
            ordered.extend(part.to_dict("records"))
        return ordered

    def _prepare(
        self, ctx: StrategyContext, code: str, theme: str, role: str | None = None
    ) -> tuple[pd.Series, float, float] | None:
        """硬过滤：ST/一字板/流动性/日内涨幅/近 5 日过热/双轴放弃。"""
        row = ctx.row(code)
        if row is None:
            return None
        row = row.copy()
        # 候选必须归到选中的主线题材，而不是个股原始的行业/概念标签
        row["theme"] = theme
        name = str(row.get("name") or "")
        if _flag(row, "is_st") or is_st_name(name):
            return None
        if _flag(row, "is_one_word"):
            return None
        quad = ctx.quadrant(code, theme)
        if quad in ("放弃", "孤军独苗"):
            return None
        if quad == "跟风/补涨" and (_num(row, "pct_chg") > 3.5 or ret_over(ctx.hist(code), 5) >= 0.12):
            # 资金弱、只有板块强的品种只允许低位，不接高位
            return None

        avg_amount = self._avg_amount(ctx, code, row)
        min_amount = float(self.params.get("min_amount_20d", DEFAULT_MIN_AMOUNT_20D) or 0)
        if avg_amount < min_amount:
            return None

        role = str(role or "")
        tier = ctx.theme_tier(theme)
        pct = _num(row, "pct_chg")
        boards = int(_num(row, "boards"))
        ret5 = ret_over(ctx.hist(code), 5)
        theme_days = int(_num(ctx.theme_row(theme), "theme_days"))
        chase = tier == "主线" and 0 < theme_days <= 3 and 0 < boards <= 3
        if chase and role in (ROLE_PIONEER, ROLE_FRONT):
            # 启动/确认日允许追前排与打板，但只在低位启动段，不追高位加速
            if role == ROLE_FRONT and _flag(row, "is_zt") and boards >= 2:
                # 连板前排打板极易遭遇次日跳空闷杀，回测只保留首板
                return None
            if not (-2.5 < pct <= MAX_PCT_CHG) and not _flag(row, "is_zt"):
                return None
            if ret5 >= 0.60:
                return None
        else:
            # 其余角色与加速期仍以回踩档为主，不追当日大涨
            if not (-2.5 < pct <= 3.0):
                return None
            if ret5 >= MAX_RET5:
                return None
        return row, avg_amount, ret5

    @staticmethod
    def _avg_amount(ctx: StrategyContext, code: str, row: pd.Series) -> float:
        hist = ctx.hist(code)
        if hist is not None and not hist.empty and "amount" in hist.columns:
            values = pd.to_numeric(hist["amount"], errors="coerce").dropna().tail(20)
            if not values.empty:
                return float(values.mean())
        return _num(row, "amount")

    @staticmethod
    def _axis_value(frame: dict | pd.Series, key: str) -> float | None:
        if frame is None or key not in frame:
            return None
        value = frame.get(key)
        if value is None or pd.isna(value):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _dual_axis(cls, ctx: StrategyContext, code: str, theme: str) -> tuple[float, float]:
        """资金/板块双轴分数；角色 metrics 缺失时退回生命周期表，两处都没有给中性 50。"""
        metrics = parse_json(ctx.theme_role(code, theme).get("metrics_json"))
        money = cls._axis_value(metrics, "money_score")
        sector = cls._axis_value(metrics, "sector_score")
        if money is None or sector is None:
            life = ctx.lifecycle_row(code, theme)
            if money is None:
                money = cls._axis_value(life, "money_score")
            if sector is None:
                sector = cls._axis_value(life, "sector_score")
        return (50.0 if money is None else money, 50.0 if sector is None else sector)

    def _score(
        self,
        ctx: StrategyContext,
        row: pd.Series,
        theme_row: dict,
        theme: str,
        role: str,
        role_row: dict,
        ret5: float,
        avg_amount: float,
    ) -> Candidate:
        code = str(row["code"])
        rs_5d = _num(theme_row, "rs_5d")
        if rs_5d >= 10.0:
            strength = 1.0
        elif rs_5d >= 5.0:
            strength = 0.8
        elif rs_5d >= 2.0:
            strength = 0.6
        else:
            strength = 0.4
        role_score = ROLE_WEIGHT.get(role, 0.5)
        zt_count = int(_num(theme_row, "zt_count"))
        breadth = min(1.0, max(0.0, zt_count / 10.0))
        money, sector = self._dual_axis(ctx, code, theme)
        dual = min(1.0, max(0.0, (money + sector) / 200.0))
        quadrant = ctx.quadrant(code, theme)
        quad_score = (
            1.0 if quadrant == "真龙头/主升"
            else 0.6 if quadrant == "跟风/补涨"
            else 0.3
        )
        score = 100.0 * (
            0.35 * strength
            + 0.15 * role_score
            + 0.15 * breadth
            + 0.15 * dual
            + 0.20 * quad_score
        )

        reasons = [
            f"主线波段：题材「{theme}」{zt_count} 家涨停，RS5 {rs_5d:.1f}%，主线强度 {strength * 100:.0f}",
            f"主线波段：角色「{role}」（排名 {int(_num(role_row, 'role_rank', 1.0))}），"
            f"题材广度 {breadth * 100:.0f}",
            f"主线波段：资金 {money:.0f} / 板块 {sector:.0f}，双轴 {dual * 100:.0f}"
            + (f"，象限「{quadrant}」" if quadrant else ""),
            f"趋势股非涨停：今日涨幅 {_num(row, 'pct_chg'):.1f}%，近 5 日 {ret5 * 100:.1f}%",
        ]
        risks = [
            "主线波段依赖题材持续性；主线转轮动/退潮或涨停家数骤减时退出",
            "非涨停买入，次日低开跌破止损或冲高兑现需按计划执行",
        ]
        is_zt = _flag(row, "is_zt")
        if is_zt:
            risks.append("确认日打板追前排：仅限启动段，次日不能延续即刻离场")
        tier = ctx.theme_tier(theme)
        setup = shot_setup(ctx, row, tier)
        labels = ctx.identity_labels(code, theme)
        return self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("chase_stop", -0.04))
            if is_zt
            else float(self.params.get("stop", -0.06)),
            target_pct=0.08 if is_zt else float(self.params.get("target", 0.12)),
            max_hold=5 if is_zt else int(self.params.get("max_hold", 8)),
            position_hint=0.08 if is_zt else 0.10,
            setup=setup,
            identity_labels=labels,
            meta={
                "theme_code": str(theme_row.get("theme_code") or ""),
                "role": role,
                "rs_5d": round(rs_5d, 2),
                "zt_count": zt_count,
                "quadrant": quadrant,
                "money_score": round(money, 2),
                "sector_score": round(sector, 2),
                "ret5": round(ret5, 4),
                "avg_amount_20d": round(avg_amount, 2),
            },
        )
