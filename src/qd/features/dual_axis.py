"""资金认可 × 板块跟进双轴评分。

口径：
- 资金认可分只对当日涨停股计算，使用封单额/流通市值、封单额/成交额、
  首封时间、打开次数、涨停类型、竞价溢价与竞价承接；
- 封单类指标先做当日横截面百分位，样本不足 5 只时退回原始值截断 0-1；
- 缺失分项不计入，按剩余权重重新归一化，``confidence`` 为有效权重覆盖率；
- 板块跟进分使用涨停家数分位、梯队、RS、成交占比、炸板率与龙头封板后的
  新增跟风涨停数；
- 四象限：真龙头/主升、孤军独苗、跟风/补涨、放弃。

纯函数不读写库；``rebuild_dual_axis`` 读取 v2 表，把双轴结果合入
``theme_role_daily.metrics_json`` 并幂等 upsert。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.ladder import first_seal_minutes
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.dual_axis")

MONEY_COLS = ["date", "code", "money_score", "confidence", "evidence_json"]
SECTOR_COLS = ["date", "theme_id", "sector_score", "confidence", "evidence_json"]
AXIS_COLS = [
    "date", "theme_id", "code", "role", "money_score", "sector_score",
    "quadrant", "confidence", "evidence_json", "metrics_json",
]
ROLE_WRITE_COLS = [
    "date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json",
    "cycle_id", "cycle_start_date", "role_event",
    # 回写时保留 Task 2 周期与出现时间字段，避免 INSERT OR REPLACE 置空
    "theme_launch_date", "appear_date", "appear_lag", "appear_phase",
    "leader_divergence_date", "is_launch_leader", "is_supplement",
    "height_exceeds_incumbent", "cycle_peak_boards", "cycle_zt_count",
    "cycle_dt_count", "cycle_dt_pre_reg", "cycle_first_zt_date",
    "cycle_max_drawdown", "is_arbitrage", "incumbent_code", "incumbent_peak_boards",
]

# 资金认可分权重（合计 1.0）
MONEY_WEIGHTS: dict[str, float] = {
    "seal_ratio": 0.30,
    "seal_to_amount": 0.20,
    "first_seal": 0.20,
    "open_count": 0.10,
    "limit_type": 0.10,
    "auction": 0.05,
    "auction_ratio": 0.05,
}
# 板块跟进分权重（合计 1.0）
SECTOR_WEIGHTS: dict[str, float] = {
    "zt_count": 0.30,
    "ladder": 0.20,
    "rs_5d": 0.20,
    "amount_share": 0.10,
    "broken_reverse": 0.10,
    "diffusion": 0.10,
}

QUADRANT_LEADER = "真龙头/主升"
QUADRANT_SOLO = "孤军独苗"
QUADRANT_FOLLOW = "跟风/补涨"
QUADRANT_GIVEUP = "放弃"

_MIN_SAMPLES = 5


# ---------------------------------------------------------------------------
# 字段清洗
# ---------------------------------------------------------------------------
def _text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _date_text(value) -> str:
    text = _text(value)
    return text[:10] if text else ""


def _norm_code(value) -> str:
    text = _text(value)
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and text:
        return text.zfill(6)
    return text


def _is_missing(value) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _num_or_nan(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return np.nan
    return np.nan if np.isnan(number) else number


def _json_number(value) -> float | None:
    number = _num_or_nan(value)
    if np.isnan(number):
        return None
    return round(number, 4)


def _raw_json(value):
    if isinstance(value, str):
        return value or None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if _is_missing(value):
        return None
    number = _num_or_nan(value)
    if np.isnan(number):
        return None
    return round(number, 4)


def _truthy(value) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "t")
    return bool(value)


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


def _crop(frame: pd.DataFrame, start, end) -> pd.DataFrame:
    if frame is None or frame.empty:
        return frame
    start_iso = to_date(start).isoformat() if start is not None else None
    end_iso = to_date(end).isoformat() if end is not None else None
    dates = frame["date"].astype(str).str[:10]
    if start_iso is not None:
        frame = frame[dates >= start_iso]
    if end_iso is not None:
        frame = frame[frame["date"].astype(str).str[:10] <= end_iso]
    return frame.reset_index(drop=True)


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    cols = [
        "date", "code", "amount", "turnover", "is_zt",
        "auction_pct", "auction_amount_ratio",
    ]
    if features is None or features.empty or not {"date", "code"}.issubset(features.columns):
        return _empty(cols)
    df = features.copy()
    for col, default in (
        ("amount", np.nan), ("turnover", np.nan), ("is_zt", False),
        ("auction_pct", np.nan), ("auction_amount_ratio", np.nan),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    for col in ("amount", "turnover", "auction_pct", "auction_amount_ratio"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["is_zt"] = df["is_zt"].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[cols]


def _normalize_reasons(reasons: pd.DataFrame | None) -> pd.DataFrame:
    cols = [
        "date", "code", "seal_amount", "float_market_cap", "open_count",
        "first_seal_time", "limit_type", "boards_desc", "theme_id",
    ]
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return _empty(cols)
    df = reasons.copy()
    for col, default in (
        ("seal_amount", np.nan), ("float_market_cap", np.nan), ("open_count", np.nan),
        ("first_seal_time", ""), ("limit_type", ""), ("boards_desc", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    for col in ("seal_amount", "float_market_cap", "open_count"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("first_seal_time", "limit_type", "boards_desc"):
        df[col] = df[col].map(_text)
    if "primary_theme_id" in df.columns:
        df["theme_id"] = df["primary_theme_id"].map(_text)
    elif "theme_id" in df.columns:
        df["theme_id"] = df["theme_id"].map(_text)
    else:
        df["theme_id"] = ""
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[cols]


def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    cols = [
        "date", "theme_id", "zt_count", "broken_count", "zt_1", "zt_2", "zt_3",
        "zt_4plus", "rs_5d", "theme_amount", "leader_code",
    ]
    if strength is None or strength.empty or not {"date", "theme_id"}.issubset(strength.columns):
        return _empty(cols)
    df = strength.copy()
    for col, default in (
        ("zt_count", 0.0), ("broken_count", 0.0), ("zt_1", 0.0), ("zt_2", 0.0),
        ("zt_3", 0.0), ("zt_4plus", 0.0), ("rs_5d", np.nan),
        ("theme_amount", np.nan), ("leader_code", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    for col in (
        "zt_count", "broken_count", "zt_1", "zt_2", "zt_3", "zt_4plus",
        "rs_5d", "theme_amount",
    ):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["leader_code"] = df["leader_code"].map(_norm_code)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[cols]


def _normalize_market(market: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["date", "total_amount"]
    if market is None or market.empty or "date" not in market.columns:
        return _empty(cols)
    df = market.copy()
    if "total_amount" not in df.columns:
        df["total_amount"] = np.nan
    df["date"] = df["date"].map(_date_text)
    df["total_amount"] = pd.to_numeric(df["total_amount"], errors="coerce")
    df = df[df["date"].ne("")]
    return df.drop_duplicates(["date"], keep="last").reset_index(drop=True)[cols]


def _normalize_roles(roles: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["date", "theme_id", "code", "role", "metrics_json"]
    if roles is None or roles.empty or not {"date", "theme_id", "code"}.issubset(roles.columns):
        return _empty(cols)
    df = roles.copy()
    for col, default in (("role", ""), ("metrics_json", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    df["role"] = df["role"].map(_text)
    df["metrics_json"] = df["metrics_json"].map(_text)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[cols]


def _normalize_money_scores(money: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["date", "code", "money_score", "confidence", "evidence_json"]
    if money is None or money.empty or not {"date", "code"}.issubset(money.columns):
        return _empty(cols)
    df = money.copy()
    for col, default in (("money_score", np.nan), ("confidence", np.nan), ("evidence_json", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["money_score"] = pd.to_numeric(df["money_score"], errors="coerce")
    df["confidence"] = pd.to_numeric(df["confidence"], errors="coerce")
    df["evidence_json"] = df["evidence_json"].map(_text)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[cols]


def _normalize_sector_scores(sector: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["date", "theme_id", "sector_score", "confidence", "evidence_json"]
    if sector is None or sector.empty or not {"date", "theme_id"}.issubset(sector.columns):
        return _empty(cols)
    df = sector.copy()
    for col, default in (("sector_score", np.nan), ("confidence", np.nan), ("evidence_json", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["sector_score"] = pd.to_numeric(df["sector_score"], errors="coerce")
    df["confidence"] = pd.to_numeric(df["confidence"], errors="coerce")
    df["evidence_json"] = df["evidence_json"].map(_text)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[cols]


# ---------------------------------------------------------------------------
# 分项映射
# ---------------------------------------------------------------------------
def _first_seal_score(minutes) -> float:
    value = _num_or_nan(minutes)
    if np.isnan(value):
        return np.nan
    if value <= 570.0:      # 09:30
        return 1.0
    if value <= 600.0:      # 10:00
        return 0.85
    if value <= 630.0:      # 10:30
        return 0.70
    if value <= 780.0:      # 13:00
        return 0.50
    if value <= 870.0:      # 14:30
        return 0.30
    return 0.15


def _open_score(value) -> float:
    count = _num_or_nan(value)
    if np.isnan(count):
        return np.nan
    if count < 1:
        return 1.0
    if count < 2:
        return 0.70
    if count < 3:
        return 0.50
    return 0.30


def _limit_type_score(value) -> float:
    text = _text(value)
    if not text:
        return np.nan
    if "一字" in text or "秒板" in text:
        return 1.0
    if "换手" in text:
        return 0.70
    return 0.50


def _auction_score(value) -> float:
    pct = _num_or_nan(value)
    if np.isnan(pct):
        return np.nan
    if pct >= 3.0:
        return 1.0
    if pct >= 1.0:
        return 0.80
    if pct >= 0.0:
        return 0.60
    if pct >= -1.0:
        return 0.40
    return 0.20


def _support_score(value) -> float:
    ratio = _num_or_nan(value)
    if np.isnan(ratio):
        return np.nan
    if ratio >= 1.5:
        return 1.0
    if ratio >= 1.0:
        return 0.80
    if ratio >= 0.7:
        return 0.60
    return 0.30


def _rs_score(value) -> float:
    rs = _num_or_nan(value)
    if np.isnan(rs):
        return np.nan
    if rs > 10.0:
        return 1.0
    if rs >= 5.0:
        return 0.85
    if rs >= 2.0:
        return 0.70
    if rs >= 0.0:
        return 0.55
    return 0.20


def _cross_section(
    frame: pd.DataFrame,
    col: str,
    *,
    fallback_raw: bool = True,
    min_samples: int = _MIN_SAMPLES,
) -> pd.Series:
    """按 ``date`` 做横截面百分位；样本不足时（可选）退回原始值截断 0-1。"""
    values = pd.to_numeric(frame[col], errors="coerce")
    out = pd.Series(np.nan, index=frame.index, dtype="float64")
    for _, index in frame.groupby("date", sort=False).groups.items():
        group = values.loc[index]
        valid = group.dropna()
        if valid.empty:
            continue
        if fallback_raw and len(valid) < min_samples:
            out.loc[index] = group.clip(lower=0.0, upper=1.0)
        else:
            out.loc[index] = group.rank(pct=True)
    return out


def _weighted_score(components: pd.DataFrame, weights: dict[str, float]) -> tuple[pd.Series, pd.Series]:
    """按有效分项重新归一化；无有效分项时给中性 50 分、置信度 0。"""
    weight_series = pd.Series(weights, dtype="float64")
    valid = components.notna()
    coverage = valid.mul(weight_series, axis=1).sum(axis=1)
    weighted = components.fillna(0.0).mul(weight_series, axis=1).sum(axis=1)
    score = (weighted / coverage.where(coverage > 0.0) * 100.0).fillna(50.0)
    confidence = coverage.clip(lower=0.0, upper=1.0)
    return score, confidence


def _evidence_text(
    raws: dict,
    components: dict,
    weights: dict[str, float],
    confidence: float,
) -> str:
    payload: dict[str, Any] = {}
    missing: list[str] = []
    for name in weights:
        entry: dict[str, Any] = {"weight": weights[name]}
        raw = _raw_json(raws.get(name))
        score = _json_number(components.get(name))
        if raw is not None:
            entry["raw"] = raw
        if score is not None:
            entry["score"] = score
        else:
            missing.append(name)
        payload[name] = entry
    payload["missing"] = missing
    payload["confidence"] = round(float(confidence), 4)
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 资金认可分
# ---------------------------------------------------------------------------
def compute_money_scores(
    features: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    start=None,
    end=None,
) -> pd.DataFrame:
    """对当日涨停股计算 0-100 资金认可分与置信度。"""
    feat = _normalize_features(features)
    if feat.empty:
        return _empty(MONEY_COLS)
    feat = _crop(feat, start, end)
    zt = feat[feat["is_zt"]].copy()
    if zt.empty:
        return _empty(MONEY_COLS)

    reason_df = _normalize_reasons(reasons)
    df = zt.reset_index(drop=True).merge(reason_df, on=["date", "code"], how="left")
    df = df.reset_index(drop=True)

    seal = pd.to_numeric(df["seal_amount"], errors="coerce")
    seal = seal.where(seal > 0)
    amount = pd.to_numeric(df["amount"], errors="coerce")
    turnover = pd.to_numeric(df["turnover"], errors="coerce")
    cap = pd.to_numeric(df["float_market_cap"], errors="coerce")
    cap = cap.where(cap > 0)
    est_cap = amount.where((amount > 0) & (turnover > 0)) / (turnover.where(turnover > 0) / 100.0)
    cap_used = cap.fillna(est_cap.where(est_cap > 0))

    seal_ratio = (seal / cap_used.where(cap_used > 0)).replace([np.inf, -np.inf], np.nan)
    seal_to_amount = (seal / amount.where(amount > 0)).replace([np.inf, -np.inf], np.nan)

    minutes = pd.to_numeric(df["first_seal_time"].map(first_seal_minutes), errors="coerce")
    open_count = pd.to_numeric(df["open_count"], errors="coerce")
    limit_text = df["limit_type"].map(_text)
    limit_text = limit_text.where(limit_text.ne(""), df["boards_desc"].map(_text))
    auction_pct = pd.to_numeric(df["auction_pct"], errors="coerce")
    auction_ratio = pd.to_numeric(df["auction_amount_ratio"], errors="coerce")

    df["_seal_ratio_raw"] = seal_ratio
    df["_seal_to_amount_raw"] = seal_to_amount
    seal_ratio_scaled = _cross_section(df, "_seal_ratio_raw")
    seal_to_amount_scaled = _cross_section(df, "_seal_to_amount_raw")

    components = pd.DataFrame(
        {
            "seal_ratio": seal_ratio_scaled,
            "seal_to_amount": seal_to_amount_scaled,
            "first_seal": minutes.map(_first_seal_score),
            "open_count": open_count.map(_open_score),
            "limit_type": limit_text.map(_limit_type_score),
            "auction": auction_pct.map(_auction_score),
            "auction_ratio": auction_ratio.map(_support_score),
        },
        index=df.index,
    )
    components = components.apply(pd.to_numeric, errors="coerce")
    raws = pd.DataFrame(
        {
            "seal_ratio": seal_ratio,
            "seal_to_amount": seal_to_amount,
            "first_seal": minutes,
            "open_count": open_count,
            "limit_type": limit_text,
            "auction": auction_pct,
            "auction_ratio": auction_ratio,
        },
        index=df.index,
    )

    score, confidence = _weighted_score(components, MONEY_WEIGHTS)
    evidence = [
        _evidence_text(
            raws.loc[index].to_dict(),
            components.loc[index].to_dict(),
            MONEY_WEIGHTS,
            confidence.loc[index],
        )
        for index in df.index
    ]

    out = pd.DataFrame(
        {
            "date": df["date"],
            "code": df["code"],
            "money_score": score.round(2),
            "confidence": confidence.round(4),
            "evidence_json": evidence,
        }
    )
    return out[MONEY_COLS].sort_values(["date", "code"], kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------------------
# 板块跟进分
# ---------------------------------------------------------------------------
def _diffusion_scores(
    strength: pd.DataFrame,
    reasons: pd.DataFrame | None,
) -> pd.Series:
    """龙头首封后新增涨停数 / max(1, zt_count-1)。"""
    reason_df = _normalize_reasons(reasons)
    out = pd.Series(np.nan, index=strength.index, dtype="float64")
    if reason_df.empty:
        return out

    rz = reason_df[["date", "theme_id", "code", "first_seal_time"]].copy()
    rz["_minutes"] = pd.to_numeric(
        rz["first_seal_time"].map(first_seal_minutes), errors="coerce"
    )
    rz = rz[rz["_minutes"].notna() & rz["theme_id"].ne("")]
    if rz.empty:
        return out

    grouped: dict[tuple[str, str], np.ndarray] = {}
    for (date, theme_id), group in rz.groupby(["date", "theme_id"], sort=False):
        if theme_id:
            grouped[(str(date), str(theme_id))] = group["_minutes"].to_numpy(dtype=float)
    leader: dict[tuple[str, str, str], float] = {
        (str(row["date"]), str(row["theme_id"]), str(row["code"])): float(row["_minutes"])
        for row in rz.to_dict("records")
    }

    scores: list[float] = []
    for row in strength.to_dict("records"):
        date = str(row["date"])
        theme_id = str(row["theme_id"])
        leader_code = str(row["leader_code"])
        leader_minutes = leader.get((date, theme_id, leader_code))
        minutes = grouped.get((date, theme_id))
        zt_count = _num_or_nan(row.get("zt_count"))
        if leader_minutes is None or minutes is None:
            scores.append(np.nan)
            continue
        followers = int((minutes > leader_minutes).sum())
        denominator = max(1.0, (0.0 if np.isnan(zt_count) else zt_count) - 1.0)
        scores.append(float(min(1.0, followers / denominator)))
    out.loc[strength.index] = scores
    return out


def compute_sector_scores(
    strength: pd.DataFrame | None,
    market: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    start=None,
    end=None,
) -> pd.DataFrame:
    """按日按题材计算 0-100 板块跟进分与置信度。"""
    df = _normalize_strength(strength)
    if df.empty:
        return _empty(SECTOR_COLS)
    df = _crop(df, start, end)
    if df.empty:
        return _empty(SECTOR_COLS)
    df = df.reset_index(drop=True)

    market_df = _normalize_market(market)
    total_map = dict(zip(market_df["date"].tolist(), market_df["total_amount"].tolist()))
    total_amount = df["date"].map(total_map)
    total_amount = pd.to_numeric(total_amount, errors="coerce")
    amount_share = (df["theme_amount"] / total_amount.where(total_amount > 0)).replace(
        [np.inf, -np.inf], np.nan
    ).clip(lower=0.0, upper=1.0)

    zt_count = df["zt_count"]
    ladder_ratio = (
        (df["zt_2"].fillna(0.0) + df["zt_3"].fillna(0.0) + df["zt_4plus"].fillna(0.0))
        / np.maximum(1.0, zt_count.fillna(0.0))
    )
    total_boards = zt_count.fillna(0.0) + df["broken_count"].fillna(0.0)
    broken_reverse = 1.0 - df["broken_count"] / total_boards.where(total_boards > 0)
    broken_reverse = broken_reverse.where(total_boards > 0).clip(lower=0.0, upper=1.0)

    df["_amount_share_raw"] = amount_share
    zt_scaled = _cross_section(df, "zt_count", fallback_raw=False)
    amount_share_scaled = _cross_section(df, "_amount_share_raw", fallback_raw=True)
    diffusion = _diffusion_scores(df, reasons)

    components = pd.DataFrame(
        {
            "zt_count": zt_scaled,
            "ladder": ladder_ratio,
            "rs_5d": df["rs_5d"].map(_rs_score),
            "amount_share": amount_share_scaled,
            "broken_reverse": broken_reverse,
            "diffusion": diffusion,
        },
        index=df.index,
    )
    components = components.apply(pd.to_numeric, errors="coerce")
    raws = pd.DataFrame(
        {
            "zt_count": zt_count,
            "ladder": ladder_ratio,
            "rs_5d": df["rs_5d"],
            "amount_share": amount_share,
            "broken_reverse": broken_reverse,
            "diffusion": diffusion,
        },
        index=df.index,
    )

    score, confidence = _weighted_score(components, SECTOR_WEIGHTS)
    evidence = [
        _evidence_text(
            raws.loc[index].to_dict(),
            components.loc[index].to_dict(),
            SECTOR_WEIGHTS,
            confidence.loc[index],
        )
        for index in df.index
    ]

    out = pd.DataFrame(
        {
            "date": df["date"],
            "theme_id": df["theme_id"],
            "sector_score": score.round(2),
            "confidence": confidence.round(4),
            "evidence_json": evidence,
        }
    )
    return out[SECTOR_COLS].sort_values(["date", "theme_id"], kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------------------
# 四象限与合并
# ---------------------------------------------------------------------------
def quadrant(
    money_score,
    sector_score,
    money_threshold: float = 60,
    sector_threshold: float = 60,
) -> str:
    """资金认可 × 板块跟进四象限。"""
    money = _num_or_nan(money_score)
    sector = _num_or_nan(sector_score)
    money_strong = not np.isnan(money) and money >= money_threshold
    sector_strong = not np.isnan(sector) and sector >= sector_threshold
    if money_strong and sector_strong:
        return QUADRANT_LEADER
    if money_strong and not sector_strong:
        return QUADRANT_SOLO
    if not money_strong and sector_strong:
        return QUADRANT_FOLLOW
    return QUADRANT_GIVEUP


def _parse_json(value) -> dict:
    text = _text(value)
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def combine_axes(
    money: pd.DataFrame | None,
    sector: pd.DataFrame | None,
    roles: pd.DataFrame | None,
    thresholds: tuple[float, float] = (60, 60),
) -> pd.DataFrame:
    """按 ``date, theme_id, code`` 把双轴分数合入角色行。"""
    role_df = _normalize_roles(roles)
    if role_df.empty:
        return _empty(AXIS_COLS)
    money_df = _normalize_money_scores(money).rename(
        columns={
            "money_score": "_money_score",
            "confidence": "_money_conf",
            "evidence_json": "_money_evidence",
        }
    )
    sector_df = _normalize_sector_scores(sector).rename(
        columns={
            "sector_score": "_sector_score",
            "confidence": "_sector_conf",
            "evidence_json": "_sector_evidence",
        }
    )

    out = role_df.merge(
        money_df, on=["date", "code"], how="left"
    ).merge(
        sector_df, on=["date", "theme_id"], how="left"
    )
    out["money_score"] = pd.to_numeric(out["_money_score"], errors="coerce")
    out["sector_score"] = pd.to_numeric(out["_sector_score"], errors="coerce")
    money_conf = pd.to_numeric(out["_money_conf"], errors="coerce")
    sector_conf = pd.to_numeric(out["_sector_conf"], errors="coerce")

    money_threshold, sector_threshold = thresholds
    out["quadrant"] = [
        quadrant(money_value, sector_value, money_threshold, sector_threshold)
        for money_value, sector_value in zip(out["money_score"], out["sector_score"])
    ]

    confidence: list[float] = []
    evidence: list[str] = []
    for money_value, sector_value, m_conf, s_conf, m_ev, s_ev in zip(
        out["money_score"], out["sector_score"], money_conf, sector_conf,
        out["_money_evidence"], out["_sector_evidence"],
    ):
        available = [value for value in (m_conf, s_conf) if pd.notna(value)]
        confidence.append(float(min(available)) if available else 0.0)
        payload: dict[str, Any] = {}
        if pd.notna(money_value):
            payload["money_score"] = round(float(money_value), 2)
        if pd.notna(sector_value):
            payload["sector_score"] = round(float(sector_value), 2)
        if _text(m_ev):
            payload["money"] = _parse_json(m_ev)
        if _text(s_ev):
            payload["sector"] = _parse_json(s_ev)
        evidence.append(json.dumps(payload, ensure_ascii=False) if payload else "")

    out["confidence"] = confidence
    out["evidence_json"] = evidence
    return out[AXIS_COLS].reset_index(drop=True)


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取双轴输入失败: %s", exc)
        return pd.DataFrame()


def rebuild_dual_axis(db, start: str, end: str) -> dict[str, Any]:
    """读取 v2 表重算双轴，并把结果合入 ``theme_role_daily.metrics_json``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso

    features = _query(
        db,
        "SELECT date, code, amount, turnover, is_zt, auction_pct, auction_amount_ratio "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    reasons = _query(
        db,
        "SELECT date, code, seal_amount, first_seal_time, open_count, float_market_cap, "
        "limit_type, boards_desc, primary_theme_id "
        "FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    strength = _query(
        db,
        "SELECT date, theme_id, zt_count, broken_count, zt_1, zt_2, zt_3, zt_4plus, "
        "rs_5d, theme_amount, leader_code "
        "FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    market = _query(
        db,
        "SELECT date, total_amount FROM market_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    roles = _query(
        db,
        "SELECT date, theme_id, code, name, role, role_rank, proxy, metrics_json, "
        "cycle_id, cycle_start_date, role_event, theme_launch_date, appear_date, "
        "appear_lag, appear_phase, leader_divergence_date, is_launch_leader, "
        "is_supplement, height_exceeds_incumbent, cycle_peak_boards, cycle_zt_count, "
        "cycle_dt_count, cycle_dt_pre_reg, cycle_first_zt_date, cycle_max_drawdown, "
        "is_arbitrage, incumbent_code, incumbent_peak_boards "
        "FROM theme_role_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    if roles.empty:
        log.info("%s ~ %s 双轴重建：角色表为空，跳过写入", start_iso, end_iso)
        return {"rows": 0, "dates": 0}

    money = compute_money_scores(features, reasons, start_iso, end_iso)
    sector = compute_sector_scores(strength, market, reasons, start_iso, end_iso)
    combined = combine_axes(money, sector, roles)
    if combined.empty:
        return {"rows": 0, "dates": 0}

    write = roles.merge(
        combined[["date", "theme_id", "code", "money_score", "sector_score", "quadrant"]],
        on=["date", "theme_id", "code"],
        how="left",
    )
    metrics: list[str] = []
    for row in write.to_dict("records"):
        payload = _parse_json(row.get("metrics_json"))
        if pd.notna(row.get("money_score")):
            payload["money_score"] = round(float(row["money_score"]), 2)
        if pd.notna(row.get("sector_score")):
            payload["sector_score"] = round(float(row["sector_score"]), 2)
        payload["quadrant"] = _text(row.get("quadrant"))
        metrics.append(json.dumps(payload, ensure_ascii=False))
    write["metrics_json"] = metrics

    written = db.upsert("theme_role_daily", write, ROLE_WRITE_COLS)
    dates = int(write["date"].nunique()) if not write.empty else 0
    log.info(
        "%s ~ %s 双轴重建：%d 行，%d 个交易日", start_iso, end_iso, written, dates
    )
    return {"rows": written, "dates": dates}
