"""补涨：题材龙头强势扩散时，低位滞涨同题材股。"""

from __future__ import annotations

from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num
from qd.strategies.scoring import describe_reasons, ret_over, stage_weights, theme_heat_score, weighted

WEIGHTS = {
    "theme_heat": 0.25,
    "leader_strength": 0.25,
    "lag": 0.20,
    "low_position": 0.15,
    "stage_fit": 0.15,
}
MIN_LAG = 0.15


class CatchUp(Strategy):
    name = "catch_up"
    stages = ("发酵", "高潮")

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        out: list[Candidate] = []
        themes = ctx.themes
        if themes is None or themes.empty or ctx.features.empty:
            return out
        live = themes[
            (themes["leader_boards"].astype(float) >= 5)
            & (themes["zt_count"].astype(float) >= 3)
            & (themes["zt_count"].astype(float) >= themes["prev_zt_count"].astype(float))
        ]
        # 补涨只做有持续性的主线；首板潮/轮动里补涨容易一日游
        if "theme_state" in live.columns:
            live = live[live["theme_state"].astype(str).isin(["小主线", "大主线"])]
        live = live.sort_values(["heat", "zt_count", "theme"], ascending=[False, False, True])
        for _, tr in live.head(5).iterrows():
            theme = str(tr.get("theme") or "")
            leader_code = str(tr.get("leader_code") or "")
            leader = ctx.row(leader_code)
            if leader is None or not _flag(leader, "is_zt"):
                continue
            leader_ret5 = ret_over(ctx.hist(leader_code), 5)
            members = ctx.features[
                (ctx.features["theme"].astype(str) == theme)
                & (ctx.features["boards"].astype(float) <= 2)
                & (ctx.features["pct_chg"].astype(float) >= 3.0)
                & (ctx.features["code"].astype(str) != leader_code)
            ]
            for _, row in members.iterrows():
                code = str(row["code"])
                hist = ctx.hist(code)
                if len(hist) >= 11 and hist["boards"].astype(int).iloc[:-1].max() >= 3:
                    continue
                if _flag(row, "is_one_word"):
                    continue
                ret5 = ret_over(hist, 5)
                gap = leader_ret5 - ret5
                if gap < MIN_LAG:
                    continue
                out.append(self._score(ctx, row, tr.to_dict(), gap, ret5))
        return sorted(out, key=lambda c: (-c.score, c.code))[: int(self.params.get("top_n", 5))]

    def _score(self, ctx: StrategyContext, row, theme_row: dict, gap: float, ret5: float) -> Candidate:
        theme = str(row.get("theme") or "")
        theme_heat = theme_heat_score(ctx, theme)
        leader_boards = float(theme_row.get("leader_boards") or 0)
        leader_strength = 100.0 * 0.6 * min(1.0, leader_boards / 8.0)
        leader_row = ctx.row(str(theme_row.get("leader_code") or ""))
        if leader_row is not None:
            leader_strength += 40.0 * _num(leader_row, "seal_quality")
        lag_score = min(1.0, gap / 0.35) * 100.0
        boards = int(_num(row, "boards"))
        theme_state = str(theme_row.get("theme_state") or "")
        low_position = max(0.0, 100.0 - max(0.0, ret5) * 200.0 - (boards - 1) * 10.0)
        stage_fit = 100.0 if ctx.stage == "发酵" else 80.0

        score = weighted(
            {
                "theme_heat": theme_heat,
                "leader_strength": leader_strength,
                "lag": lag_score,
                "low_position": low_position,
                "stage_fit": stage_fit,
            },
            stage_weights(ctx, self.name, WEIGHTS),
        )
        reasons = describe_reasons(
            ctx,
            theme,
            [
                f"题材结构「{theme_state or '普通'}」，龙头 {theme_row.get('leader_code')} "
                f"{int(leader_boards)} 板且涨停，题材扩散中",
                f"候选 {row['code']} 近 5 日落后龙头 {gap * 100:.1f} 个百分点",
                f"候选 {boards} 板、今日涨幅 {_num(row, 'pct_chg'):.1f}%",
            ],
        )
        risks = [
            "补涨行情高度依赖龙头，龙头断板或题材涨停数下降时应放弃",
            "补涨股通常是最后一波，止盈要快",
        ]
        if boards >= 2:
            risks.append(
                "补涨二板次日容易高开/一字板，买不到不追；改看同题材低位首板备选，"
                "竞价超过触发上限或接近涨停则放弃"
            )
        position_hint = 0.12 if boards >= 2 else 0.18
        return self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("stop", -0.04)),
            target_pct=float(self.params.get("target", 0.08)),
            max_hold=int(self.params.get("max_hold", 4)),
            position_hint=position_hint,
            meta={
                "lag": round(gap, 4),
                "ret5": round(ret5, 4),
                "boards": boards,
                "theme_state": theme_state,
                "fill_risk": "high" if boards >= 2 else "normal",
            },
        )
