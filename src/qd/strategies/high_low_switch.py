"""高低切：高位锚断板/分歧时，低位新题材 1–2 板龙头。"""

from __future__ import annotations

from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num
from qd.strategies.scoring import describe_reasons, ret_over, stage_weights, theme_heat_score, weighted

WEIGHTS = {
    "theme_heat": 0.20,
    "low_position": 0.20,
    "early_seal": 0.15,
    "stage_fit": 0.15,
    "anchor_break": 0.10,
    "risk": 0.20,
}


class HighLowSwitch(Strategy):
    name = "high_low_switch"
    # 只在分歧阶段做高低切；高潮阶段新题材多为跟风，回测期望为负
    stages = ("分歧",)

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        if not self._high_risk(ctx):
            return []
        # 轮动行情里高低切最容易一日游，直接放弃
        if str(ctx.market.get("reason_regime") or ctx.market.get("theme_regime") or "") == "轮动":
            return []
        # v2 门控：旧主线必须已退潮 + 高位龙头断板，才做真切换
        if ctx.v2_active:
            anchor_code = str(ctx.market.get("anchor_code") or "")
            anchor_state = ctx.lifecycle_state(anchor_code) if anchor_code else ""
            if anchor_state and anchor_state not in ("分歧/首阴", "分歧", "退潮"):
                return []
            anchor_theme = str(ctx.lifecycle_row(anchor_code).get("theme_name") or "") if anchor_code else ""
            if anchor_theme and ctx.theme_tier(anchor_theme) not in ("退潮",):
                return []
        out: list[Candidate] = []
        themes = ctx.themes
        if themes is None or themes.empty:
            return out
        # 新题材：今日涨停≥3、已出现 ≥3 板高标与 20cm，且环比不收缩
        live = themes[
            (themes["zt_count"].astype(float) >= 3)
            & (themes["max_board"].astype(float) >= 3)
            & (themes["zt_count"].astype(float) >= themes["prev_zt_count"].astype(float))
        ]
        if "zt_20cm" in live.columns:
            live = live[live["zt_20cm"].astype(float) >= 1]
        if "theme_state" in live.columns:
            live = live[live["theme_state"].astype(str).isin(
                ["首板潮", "小主线", "大主线", "主线", "启动", "观察"]
            )]
        live = live.sort_values(["heat", "zt_count", "theme"], ascending=[False, False, True])
        for _, tr in live.head(8).iterrows():
            theme = str(tr.get("theme") or "")
            if ctx.is_exit_only(theme):
                continue
            # v2 门控：新题材必须是启动/主线；退潮/一日游/轮动不接
            if ctx.v2_active:
                tier = ctx.theme_tier(theme)
                if tier not in ("启动", "主线"):
                    continue
                leader_state = ctx.lifecycle_state(str(tr.get("leader_code") or ""), theme)
                if leader_state in ("分歧/首阴", "分歧", "退潮"):
                    continue
            code = str(tr.get("leader_code") or "")
            row = ctx.row(code)
            if row is None or not _flag(row, "is_zt"):
                continue
            boards = int(_num(row, "boards"))
            if boards < 2 or boards > 4:
                continue
            if _num(row, "seal_quality") < 0.40:
                continue
            if _flag(row, "is_one_word"):
                continue
            out.append(self._score(ctx, row, tr.to_dict(), boards, ctx.hist(code)))
        return sorted(out, key=lambda c: (-c.score, c.code))[: int(self.params.get("top_n", 5))]

    @staticmethod
    def _high_risk(ctx: StrategyContext) -> bool:
        if _flag(ctx.market, "anchor_broken"):
            return True
        if str(ctx.market.get("anchor_state") or "") in ("断板", "核按钮", "分歧"):
            return True
        if _num(ctx.market, "theme_leader_break_count") >= 1:
            return True
        return str(ctx.market.get("prev_anchor_state") or "") == "补跌"

    def _score(self, ctx: StrategyContext, row, theme_row: dict, boards: int, hist) -> Candidate:
        theme = str(row.get("theme") or "")
        theme_heat = theme_heat_score(ctx, theme)
        ret5 = ret_over(hist, 5)
        low_position = max(0.0, 100.0 - min(100.0, max(0.0, ret5) * 300.0) - (boards - 1) * 15.0)
        early_seal = _num(row, "seal_quality") * 100.0
        stage_fit = 100.0 if ctx.stage == "高潮" else 90.0
        anchor_break = 100.0 if _flag(ctx.market, "anchor_broken") else 70.0
        anchor_boards = int(_num(ctx.market, "anchor_boards"))
        target_boards = max(1, int(round(anchor_boards * 0.65))) if anchor_boards else 0

        score = weighted(
            {
                "theme_heat": theme_heat,
                "low_position": low_position,
                "early_seal": early_seal,
                "stage_fit": stage_fit,
                "anchor_break": anchor_break,
                "risk": self.risk_adj(row),
            },
            stage_weights(ctx, self.name, WEIGHTS),
        )
        reasons = describe_reasons(
            ctx,
            theme,
            [
                f"低位新题材 {int(theme_row.get('zt_count') or 0)} 家涨停，最高 {int(theme_row.get('max_board') or 0)} 板",
                f"候选 {row['code']} {boards} 板，近 5 日涨幅 {ret5 * 100:.1f}%",
                f"高位锚 {anchor_boards} 板已断板，目标高度 {target_boards} 板（旧龙 0.6-0.7 倍）",
            ],
        )
        risks = [
            "高低切失败率高，若新题材次日不能延续需快速退出",
            "高潮/分歧阶段仓位上限较低",
            "次日核心股平均高开 <5% 时取消切换",
        ]
        if _num(row, "anchor_risk") >= 0.4:
            risks.append("锚定风险偏高")
        labels = ctx.identity_labels(str(row["code"]), theme)
        return self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("stop", -0.05)),
            target_pct=float(self.params.get("target", 0.08)),
            max_hold=int(self.params.get("max_hold", 3)),
            position_hint=0.10,
            identity_labels=labels,
            meta={
                "ret5": round(ret5, 4),
                "theme_heat": round(theme_heat, 2),
                "anchor_boards": anchor_boards,
                "target_boards": target_boards,
                "require_gap_up": 0.05,
            },
        )
