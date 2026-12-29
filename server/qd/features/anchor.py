"""市场锚、前锚与锚定状态。"""

from __future__ import annotations

import pandas as pd


def _anchor_state(row) -> str:
    if row["pct_chg"] <= -5:
        return "核按钮"
    if bool(row["is_zt"]):
        if bool(row.get("is_one_word", False)) or float(row.get("seal_quality", 0) or 0) >= 0.75:
            return "加速"
        if bool(row.get("is_broken", False)):
            return "分歧"
        return "一致"
    if row["pct_chg"] >= 2:
        return "分歧"
    return "断板"


def compute_anchors(features: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (anchor_history, market_anchor_by_date)。"""
    if features.empty:
        return pd.DataFrame(), pd.DataFrame()
    df = features.copy()
    df["date"] = df["date"].astype(str).str[:10]
    rows, market_rows = [], []
    prev_anchor_code = ""
    prev_max_board = 0
    watch: list[dict] = []

    for date, g in df.groupby("date", sort=True):
        zt = g[g["is_zt"]]
        anchor = None
        if len(zt):
            anchor = zt.sort_values(["boards", "amount"], ascending=[False, False]).iloc[0]
        max_board = int(zt["boards"].max()) if len(zt) else 0
        anchor_code = anchor["code"] if anchor is not None else ""

        if prev_anchor_code and prev_anchor_code != anchor_code:
            watch.append({"code": prev_anchor_code, "age": 0})

        if anchor is not None:
            rows.append(
                {
                    "date": date,
                    "code": anchor_code,
                    "role": "market_anchor" if anchor_code != prev_anchor_code else "anchor_continue",
                    "boards": int(anchor["boards"]),
                    "state": _anchor_state(anchor),
                    "ret": float(anchor["pct_chg"]),
                    "is_zt": bool(anchor["is_zt"]),
                    "broken": bool(anchor.get("is_broken", False)),
                }
            )

        keep_watch: list[dict] = []
        for item in watch:
            code = item["code"]
            if code == anchor_code:
                continue
            item["age"] += 1
            if item["age"] > 10:
                continue
            prev = g[g["code"] == code]
            if prev.empty:
                keep_watch.append(item)
                continue
            prev_row = prev.iloc[0]
            state = "补跌" if prev_row["pct_chg"] <= -5 else _anchor_state(prev_row)
            rows.append(
                {
                    "date": date,
                    "code": code,
                    "role": "prev_anchor",
                    "boards": int(prev_row["boards"]),
                    "state": state,
                    "ret": float(prev_row["pct_chg"]),
                    "is_zt": bool(prev_row["is_zt"]),
                    "broken": bool(prev_row.get("is_broken", False)),
                }
            )
            keep_watch.append(item)
        watch = keep_watch

        newest_watch = min(watch, key=lambda x: x["age"]) if watch else None
        prev_code = newest_watch["code"] if newest_watch is not None else ""
        prev_state = ""
        if prev_code:
            pr = g[g["code"] == prev_code]
            if not pr.empty:
                prev_state = "补跌" if pr.iloc[0]["pct_chg"] <= -5 else _anchor_state(pr.iloc[0])

        market_rows.append(
            {
                "date": date,
                "anchor_code": anchor_code,
                "anchor_boards": int(anchor["boards"]) if anchor is not None else 0,
                "anchor_is_zt": bool(anchor["is_zt"]) if anchor is not None else False,
                "anchor_broken": bool(anchor.get("is_broken", False)) if anchor is not None else False,
                "anchor_state": _anchor_state(anchor) if anchor is not None else "无",
                "anchor_ret": float(anchor["pct_chg"]) if anchor is not None else 0.0,
                "max_board_drop": max(0, prev_max_board - max_board),
                "prev_anchor_code": prev_code,
                "prev_anchor_state": prev_state,
            }
        )
        prev_max_board = max_board
        if anchor_code:
            prev_anchor_code = anchor_code
    return pd.DataFrame(rows), pd.DataFrame(market_rows)
