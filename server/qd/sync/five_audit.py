"""五分钟与日 K 逐股票日对账。覆盖、价格和量额分别标识，差异不自动改值。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.providers.baostock_five import MEASURES, PRICES

SLOTS = tuple(
    f"{minute // 60:02d}:{minute % 60:02d}"
    for start in (9 * 60 + 30, 13 * 60)
    for minute in range(start + 5, start + 121, 5)
)
SLOT_SET = frozenset(SLOTS)


def reconcile(bars: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    """输入单个代码，保留停牌、日线零量、源端全零占位和缺时段的区别。"""
    if daily.empty or daily["code"].nunique() != 1 or daily["date"].duplicated().any():
        raise ValueError("日线必须是单只股票且每个交易日唯一")
    code = daily["code"].iloc[0]
    if not bars["code"].eq(code).all():
        raise ValueError("分钟线和日线代码不一致")
    minute = bars.sort_values("ts", kind="stable").copy()
    minute["slot"] = minute["ts"].dt.strftime("%H:%M")
    minute["missing_amount"] = minute.amount.isna()
    minute["short_input"] = False
    if "input_rows" in minute:
        minute["short_input"] = minute.input_rows.ne(5 + minute.slot.eq("09:35").astype(int))
    minute["amount"] = minute.amount.fillna(0)
    minute["zero"] = minute[MEASURES].eq(0).all(axis=1)
    minute["invalid"] = ~(
        np.isfinite(minute[MEASURES]).all(axis=1)
        & minute["low"].gt(0)
        & minute["low"].le(minute[["open", "close"]].min(axis=1))
        & minute["high"].ge(minute[["open", "close"]].max(axis=1))
        & minute["volume"].ge(0)
        & minute["amount"].ge(0)
    )
    agg = (
        minute.groupby("date")
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            amount=("amount", "sum"),
            rows=("slot", "size"),
            slots=("slot", list),
            invalid=("invalid", "sum"),
            placeholders=("zero", "sum"),
            missing_amount=("missing_amount", "any"),
            short_input=("short_input", "any"),
        )
        .to_dict("index")
    )
    ref = daily.set_index("date").to_dict("index")
    results = []
    for day in sorted(set(agg) | set(ref)):
        m, d = agg.get(day, {}), ref.get(day, {})
        slots = m.get("slots", [])
        seen = set(slots)
        suspended = d.get("trade_status") == "suspended"
        traded = bool(d and not suspended and d["volume"] > 0)
        missing = SLOT_SET - seen if traded else set()
        unexpected = seen - SLOT_SET
        duplicates = len(slots) - len(seen)
        flags = []
        if not d:
            flags.append("no_daily")
        elif suspended:
            if slots and (m["volume"] or m["amount"] or m["high"] != m["low"]):
                flags.append("suspended_with_data")
        elif not traded:
            flags.append("daily_zero_volume")
        if missing:
            flags.append("missing_slots")
        if unexpected:
            flags.append("unexpected_slots")
        if duplicates:
            flags.append("duplicates")
        if m and m["invalid"] and not (suspended and m["placeholders"] == len(slots)):
            flags.append("invalid_prices")
        delta = {}
        if traded and m:
            delta = {field: round(float(m[field]) - float(d[field]), 6) for field in MEASURES}
            if m["short_input"]:
                flags.append("missing_minutes")
            if m["missing_amount"]:
                flags.append("missing_amount")
                delta["amount"] = float("nan")
            for field in PRICES:
                if delta[field]:
                    flags.append(field)
            # 按股记录原始差值，另标注可能由手数取整与元舍入造成的小差额。
            if delta["volume"]:
                flags.append("volume_rounding" if abs(delta["volume"]) <= 50 else "volume")
            if abs(delta["amount"]) > 1:
                flags.append("amount")
        state = "review" if flags else ("suspended" if suspended else "matched")
        results.append(
            {
                "code": code,
                "date": day,
                "state": state,
                "flags": "|".join(flags),
                "daily_source": d.get("source"),
                "trade_status": d.get("trade_status"),
                "traded": traded,
                "rows": len(slots),
                "duplicates": duplicates,
                "placeholders": m.get("placeholders", 0),
                "missing": "|".join(sorted(missing)),
                "unexpected": "|".join(sorted(unexpected)),
                **{f"delta_{key}": value for key, value in delta.items()},
            }
        )
    return pd.DataFrame(results)
