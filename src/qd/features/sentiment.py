"""每日市场情绪指标（market_daily 基础字段，不含阶段判定）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.utils.numbers import safe_div


_IDX_CODE = "sh000001"


def _counts(g: pd.DataFrame) -> dict:
    zt = g[g["is_zt"].astype(bool)]
    levels = zt["boards"].clip(upper=4).value_counts()
    zt_count = int(len(zt))
    broken_count = int(g["is_broken"].fillna(False).astype(bool).sum())
    denom = zt_count + broken_count
    pct = g["pct_chg"].astype(float)
    return {
        "zt_count": zt_count,
        "dt_count": int(g["is_dt"].fillna(False).astype(bool).sum()),
        "broken_count": broken_count,
        "seal_rate": safe_div(zt_count, denom),
        "broken_rate": safe_div(broken_count, denom),
        "up_count": int((pct > 0).sum()),
        "down_count": int((pct < 0).sum()),
        "flat_count": int((pct == 0).sum()),
        "total_amount": float(g["amount"].fillna(0).sum()),
        "zt_1_count": int(levels.get(1, 0)),
        "zt_2_count": int(levels.get(2, 0)),
        "zt_3_count": int(levels.get(3, 0)),
        "zt_4plus_count": int(levels.get(4, 0)),
        "max_board": int(zt["boards"].max()) if zt_count else 0,
        "avg_board": float(zt["boards"].mean()) if zt_count else 0.0,
        "high_board_count": int((zt["boards"] >= 3).sum()),
        "limit_amount_ratio": safe_div(float(zt["amount"].fillna(0).sum()), float(g["amount"].fillna(0).sum())),
    }


def _prev_effects(prev: pd.DataFrame, cur: pd.DataFrame) -> dict:
    """T-1 涨停/炸板股在 T 的溢价与晋级率。"""
    out = {
        "prev_zt_avg_ret": 0.0,
        "prev_zt_median_ret": 0.0,
        "prev_zt_up_ratio": 0.0,
        "prev_zt_big_loss_ratio": 0.0,
        "promotion_rate_all": 0.0,
        "promotion_1to2": 0.0,
        "promotion_2to3": 0.0,
        "promotion_3to4plus": 0.0,
        "first_board_premium": 0.0,
        "high_board_promotion": 0.0,
        "prev_broken_repair_rate": 0.0,
    }
    if prev is None or prev.empty or cur is None or cur.empty:
        return out
    cur_map = cur.set_index("code")[["pct_chg", "is_zt", "boards"]]
    prev_zt = prev[prev["is_zt"].astype(bool)]
    if not prev_zt.empty:
        base = prev_zt[["code", "boards"]].rename(columns={"boards": "prev_boards"}).set_index("code")
        joined = base.join(cur_map, how="inner")
        if not joined.empty:
            ret = joined["pct_chg"].astype(float)
            out["prev_zt_avg_ret"] = float(ret.mean())
            out["prev_zt_median_ret"] = float(ret.median())
            out["prev_zt_up_ratio"] = float((ret > 0).mean())
            out["prev_zt_big_loss_ratio"] = float((ret <= -5).mean())
            out["promotion_rate_all"] = float(joined["is_zt"].astype(bool).mean())
            first = joined[joined["prev_boards"] == 1]
            second = joined[joined["prev_boards"] == 2]
            high = joined[joined["prev_boards"] >= 3]
            if not first.empty:
                out["promotion_1to2"] = float(
                    (first["is_zt"].astype(bool) & first["boards"].astype(int).ge(2)).mean()
                )
                out["first_board_premium"] = float(first["pct_chg"].astype(float).mean())
            if not second.empty:
                out["promotion_2to3"] = float(
                    (second["is_zt"].astype(bool) & second["boards"].astype(int).ge(3)).mean()
                )
            if not high.empty:
                out["promotion_3to4plus"] = float(
                    (
                        high["is_zt"].astype(bool)
                        & high["boards"].astype(int).gt(high["prev_boards"].astype(int))
                    ).mean()
                )
                out["high_board_promotion"] = float(high["is_zt"].astype(bool).mean())
    prev_broken = prev[prev["is_broken"].fillna(False).astype(bool)]
    if not prev_broken.empty:
        codes = set(prev_broken["code"].astype(str))
        repaired = cur[cur["code"].astype(str).isin(codes) & cur["is_zt"].astype(bool)]
        out["prev_broken_repair_rate"] = safe_div(len(repaired), len(codes))
    return out


def _theme_effects(
    td: pd.DataFrame,
    prev_td: pd.DataFrame,
    zt_count: int,
    cur: pd.DataFrame,
    leader_switch_3d: int = 0,
) -> dict:
    out = {
        "theme_top_concentration": 0.0,
        "theme_hhi": 0.0,
        "theme_count_ge3": 0,
        "theme_regime": "混沌",
        "mainline_theme": "",
        "mainline_state": "",
        "first_board_ratio": 0.0,
        "rotation_flag": False,
        "assist_score": 0.0,
        "theme_leader_break_count": 0,
    }
    if td is not None and not td.empty:
        live = td[td["zt_count"].astype(float) > 0]
        if not live.empty and zt_count > 0:
            share = live["zt_count"].astype(float) / zt_count
            concentration = float(share.max())
            out["theme_top_concentration"] = concentration
            out["theme_hhi"] = float((share ** 2).sum())
            out["theme_count_ge3"] = int((live["zt_count"].astype(float) >= 3).sum())
            top = live[live["zt_count"].astype(float) >= 2].sort_values("zt_count", ascending=False).head(3)
            if not top.empty:
                out["assist_score"] = float(top["assist_score"].astype(float).mean())

            total_theme_zt = float(live["zt_count"].astype(float).sum())
            if total_theme_zt > 0:
                out["first_board_ratio"] = float(live["zt_1"].astype(float).sum() / total_theme_zt)
            elif zt_count > 0:
                out["first_board_ratio"] = float(
                    live.get("zt_1", pd.Series(dtype="float64")).astype(float).sum() / zt_count
                )

            states = live["theme_state"].astype(str) if "theme_state" in live.columns else None
            if states is None:
                out["theme_regime"] = "混沌"
            else:
                days = (
                    pd.to_numeric(live["theme_days"], errors="coerce").fillna(0)
                    if "theme_days" in live.columns
                    else pd.Series(0, index=live.index, dtype="float64")
                )
                big = live[states.eq("大主线")].sort_values("zt_count", ascending=False)
                mains = live[states.isin(["小主线", "大主线"]) & (days >= 2)].sort_values(
                    ["zt_count", "heat"], ascending=[False, False]
                )
                bursts = live[states.eq("首板潮")].sort_values(
                    ["zt_count", "heat"], ascending=[False, False]
                )
                if not big.empty:
                    out["theme_regime"] = "大主线"
                    selected = big.iloc[0]
                elif not mains.empty:
                    selected = mains.iloc[0]
                    if len(mains) >= 2:
                        second_zt = float(mains.iloc[1]["zt_count"])
                        dominance = float(selected["zt_count"]) / max(1.0, second_zt)
                        # 多条主线并存且没有明显领先 → 轮动；一家独大才是主线
                        if dominance >= 1.5 and float(selected["zt_count"]) >= 6:
                            out["theme_regime"] = "小主线"
                        else:
                            out["theme_regime"] = "轮动"
                            selected = live.sort_values(
                                ["zt_count", "heat"], ascending=[False, False]
                            ).iloc[0]
                    else:
                        out["theme_regime"] = "小主线"
                elif not bursts.empty:
                    if len(bursts) >= 2 and float(bursts["zt_count"].astype(float).sum()) >= 10:
                        # 多个板块同日批量首板，没有单一主线 → 轮动
                        out["theme_regime"] = "轮动"
                        selected = bursts.iloc[0]
                    else:
                        out["theme_regime"] = "首板潮"
                        selected = bursts.iloc[0]
                elif (
                    out["theme_count_ge3"] >= 3
                    and concentration <= 0.30
                    and leader_switch_3d >= 2
                ):
                    out["theme_regime"] = "轮动"
                    selected = live.sort_values(["zt_count", "heat"], ascending=[False, False]).iloc[0]
                else:
                    out["theme_regime"] = "混沌"
                    selected = live.sort_values(["zt_count", "heat"], ascending=[False, False]).iloc[0]

                out["mainline_theme"] = str(selected["theme"])
                out["mainline_state"] = str(selected["theme_state"])
                out["rotation_flag"] = out["theme_regime"] == "轮动"
    if prev_td is not None and not prev_td.empty and cur is not None and not cur.empty:
        cur_map = cur.set_index("code")
        leaders = prev_td[prev_td["zt_count"].astype(float) > 0]["leader_code"].fillna("").astype(str)
        breaks = 0
        for code in leaders:
            if not code:
                continue
            if code not in cur_map.index:
                breaks += 1
            elif not bool(cur_map.loc[code, "is_zt"]):
                breaks += 1
        out["theme_leader_break_count"] = int(breaks)
    return out


def build_market_daily(
    features: pd.DataFrame,
    theme_daily: pd.DataFrame | None = None,
    market_anchors: pd.DataFrame | None = None,
    anchor_history: pd.DataFrame | None = None,
    index_bars: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """按交易日构建市场情绪指标。

    仅使用 T 及以前的数据；所有 T-1 指标均来自前一交易日特征。
    """
    if features.empty:
        return pd.DataFrame()
    df = features.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["amount"] = df.get("amount", pd.Series(0.0, index=df.index)).fillna(0).astype(float)
    df = df.sort_values(["code", "date"]).reset_index(drop=True)
    df["amount_prev5"] = df.groupby("code")["amount"].transform(
        lambda s: s.shift(1).rolling(5, min_periods=1).mean()
    )
    df = df.sort_values(["date", "code"]).reset_index(drop=True)

    dates = sorted(df["date"].unique().tolist())
    by_date = {d: g for d, g in df.groupby("date", sort=True)}
    theme_by_date = {}
    concept_by_date = {}
    if theme_daily is not None and not theme_daily.empty:
        td = theme_daily.copy()
        td["date"] = td["date"].astype(str).str[:10]
        # 旧字段只用行业口径，概念口径单独计算，避免改变 theme_regime 的既有行为
        if "theme_source" in td.columns:
            concept_td = td[td["theme_source"].astype(str).eq("concept")]
            industry_td = td[~td["theme_source"].astype(str).eq("concept")]
            if industry_td.empty:
                industry_td = td
        else:
            concept_td = td.iloc[0:0].copy()
            industry_td = td
        theme_by_date = {d: g for d, g in industry_td.groupby("date", sort=True)}
        if not concept_td.empty:
            concept_by_date = {d: g for d, g in concept_td.groupby("date", sort=True)}
    anchor_map = {}
    if market_anchors is not None and not market_anchors.empty:
        am = market_anchors.copy()
        am["date"] = am["date"].astype(str).str[:10]
        anchor_map = {str(r["date"]): r for _, r in am.iterrows()}
    prev_anchor_map = {}
    if anchor_history is not None and not anchor_history.empty:
        ah = anchor_history.copy()
        ah["date"] = ah["date"].astype(str).str[:10]
        for _, r in ah[ah["role"] == "prev_anchor"].iterrows():
            prev_anchor_map[str(r["date"])] = r
    idx_map = {}
    if index_bars is not None and not index_bars.empty:
        ib = index_bars.copy()
        if "code" in ib.columns:
            ib = ib[ib["code"].astype(str) == _IDX_CODE] if (ib["code"].astype(str) == _IDX_CODE).any() else ib
        for _, r in ib.iterrows():
            idx_map[str(r["date"])[:10]] = r

    rows = []
    prev_d = None
    prev_td = None
    prev_concept_td = None
    top_theme_hist: list[str] = []
    concept_top_hist: list[str] = []
    for d in dates:
        g = by_date[d]
        row = {"date": d}
        row.update(_counts(g))
        if prev_d is not None:
            row.update(_prev_effects(by_date[prev_d], g))
        else:
            row.update(_prev_effects(None, None))
        td_today = theme_by_date.get(d)
        if td_today is not None and not td_today.empty:
            live_today = td_today[td_today["zt_count"].astype(float) > 0]
            top_theme = (
                str(live_today.sort_values("zt_count", ascending=False).iloc[0]["theme"])
                if not live_today.empty
                else ""
            )
        else:
            top_theme = ""
        recent_tops = top_theme_hist[-3:] + [top_theme]
        switches = sum(1 for a, b in zip(recent_tops, recent_tops[1:]) if a != b)
        # 旧字段：仅行业口径，保持既有语义
        row.update(_theme_effects(td_today, prev_td, row["zt_count"], g, switches))
        top_theme_hist.append(top_theme)

        # 新字段：概念口径单独判定，无概念数据时保持中性默认值
        ct_today = concept_by_date.get(d)
        if ct_today is not None and not ct_today.empty:
            live_ct = ct_today[ct_today["zt_count"].astype(float) > 0]
            concept_top = (
                str(live_ct.sort_values("zt_count", ascending=False).iloc[0]["theme"])
                if not live_ct.empty
                else ""
            )
        else:
            concept_top = ""
        concept_tops = concept_top_hist[-3:] + [concept_top]
        concept_switches = sum(1 for a, b in zip(concept_tops, concept_tops[1:]) if a != b)
        concept_effects = _theme_effects(ct_today, prev_concept_td, row["zt_count"], g, concept_switches)
        row["concept_regime"] = concept_effects["theme_regime"]
        # theme_daily 概念行使用“名称#代码”命名空间，市场字段只保留可读名称
        row["concept_mainline_theme"] = str(concept_effects["mainline_theme"] or "").split("#", 1)[0]
        row["concept_rotation_flag"] = bool(concept_effects["rotation_flag"])
        concept_top_hist.append(concept_top)

        a = anchor_map.get(d)
        if a is not None:
            code = str(a.get("anchor_code") or "")
            row["anchor_code"] = code
            row["anchor_boards"] = int(a.get("anchor_boards") or 0)
            row["anchor_is_zt"] = bool(a.get("anchor_is_zt"))
            row["anchor_broken"] = bool(a.get("anchor_broken"))
            row["anchor_state"] = str(a.get("anchor_state") or "")
            row["anchor_ret"] = float(a.get("anchor_ret") or 0.0)
            row["max_board_drop"] = int(a.get("max_board_drop") or 0)
            chg = 0.0
            if code:
                hit = g[g["code"].astype(str) == code]
                if not hit.empty:
                    amt = float(hit.iloc[0]["amount"])
                    base = float(hit.iloc[0]["amount_prev5"] or 0)
                    chg = amt / base - 1 if base > 0 else 0.0
            row["anchor_amount_chg"] = chg
        else:
            row.update(
                {
                    "anchor_code": "",
                    "anchor_boards": 0,
                    "anchor_is_zt": False,
                    "anchor_broken": False,
                    "anchor_state": "无",
                    "anchor_ret": 0.0,
                    "anchor_amount_chg": 0.0,
                    "max_board_drop": 0,
                }
            )
        pa = prev_anchor_map.get(d)
        if a is not None and str(a.get("prev_anchor_code") or ""):
            row["prev_anchor_code"] = str(a.get("prev_anchor_code"))
            row["prev_anchor_state"] = str(a.get("prev_anchor_state") or "")
        else:
            row["prev_anchor_code"] = str(pa.get("code") or "") if pa is not None else ""
            row["prev_anchor_state"] = str(pa.get("state") or "") if pa is not None else ""

        ix = idx_map.get(d)
        row["index_ret"] = float(ix.get("pct_chg") or 0.0) if ix is not None else 0.0
        row["index_amount"] = float(ix.get("amount") or 0.0) if ix is not None else 0.0
        rows.append(row)

        prev_d = d
        prev_td = theme_by_date.get(d)
        prev_concept_td = concept_by_date.get(d)

    out = pd.DataFrame(rows)
    if not out.empty:
        totals = out["total_amount"].astype(float)
        out["amount_chg_5d"] = totals / totals.rolling(5, min_periods=2).mean() - 1
        out["amount_chg_5d"] = out["amount_chg_5d"].replace([np.inf, -np.inf], 0).fillna(0)
    return out
