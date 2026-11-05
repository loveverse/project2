"""v2 题材归属与强度重建测试：唯一主因、扩散成员、行业兜底、RS 与幂等（不联网）。"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from qd.features.theme_rebuild import (
    MEMBERSHIP_COLS,
    STRENGTH_COLS,
    build_theme_v2,
    rebuild_theme_v2,
)
from qd.features.theme_taxonomy import load_taxonomy
from qd.store.db import Database

TAX = load_taxonomy()
ALL_DATES = pd.bdate_range(end="2024-01-10", periods=25).strftime("%Y-%m-%d").tolist()
FEATURE_DATES = ["2024-01-08", "2024-01-09", "2024-01-10"]


def _theme(name: str) -> dict:
    return TAX.resolve(name)


def _feature(
    date: str,
    code: str,
    boards: int,
    *,
    is_zt: bool = True,
    is_broken: bool = False,
    industry: str = "通信设备",
    amount: float = 1e8,
    pct_chg: float = 10.0,
) -> dict:
    return {
        "date": date, "code": code, "name": code, "is_zt": is_zt,
        "is_broken": is_broken, "boards": boards, "amount": amount,
        "pct_chg": pct_chg, "turnover": 1.0, "industry": industry,
    }


def _reason(
    date: str,
    code: str,
    theme: str,
    *,
    confidence: str = "exact",
    seal_amount: float = 0.0,
    float_market_cap: float = 0.0,
    first_seal_time: str = "",
) -> dict:
    item = _theme(theme)
    return {
        "date": date, "code": code,
        "primary_theme_id": item["theme_id"],
        "primary_theme_name": item["theme_name"],
        "primary_level": item["level"],
        "confidence": confidence,
        "seal_amount": seal_amount,
        "first_seal_time": first_seal_time,
        "open_count": 0,
        "float_market_cap": float_market_cap,
    }


def _member(code: str, theme: str, theme_code: str = "") -> dict:
    return {
        "code": code, "theme_code": theme_code,
        "theme_name": _theme(theme)["theme_name"],
        "source": "eastmoney", "is_primary": False,
    }


def _fixtures(truncate_at: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    features = [
        # 第 1 天：光模块 2 家（600001 同时带液冷标签），医药 1 家，化工无原因
        _feature("2024-01-08", "600001", 1, amount=1e8),
        _feature("2024-01-08", "600002", 2, amount=2e8),
        _feature("2024-01-08", "600003", 1, industry="医药生物"),
        _feature("2024-01-08", "600004", 0, is_zt=False, pct_chg=2.0),
        _feature("2024-01-08", "600005", 0, is_zt=False, industry="医药生物", pct_chg=2.0),
        _feature("2024-01-08", "600006", 1, industry="化工"),
        # 第 2 天：600001 接力，600002 炸板
        _feature("2024-01-09", "600001", 2, amount=1.5e8),
        _feature("2024-01-09", "600002", 0, is_zt=False, is_broken=True, pct_chg=3.0),
        _feature("2024-01-09", "600003", 1, industry="医药生物"),
        _feature("2024-01-09", "600004", 0, is_zt=False, pct_chg=1.0),
        _feature("2024-01-09", "600005", 0, is_zt=False, industry="医药生物", pct_chg=1.0),
        _feature("2024-01-09", "600006", 0, is_zt=False, industry="化工", pct_chg=1.0),
        # 第 3 天：600001 断板，600002 三板
        _feature("2024-01-10", "600001", 0, is_zt=False, pct_chg=1.0),
        _feature("2024-01-10", "600002", 3, amount=3e8),
        _feature("2024-01-10", "600003", 2, industry="医药生物"),
        _feature("2024-01-10", "600004", 0, is_zt=False, pct_chg=1.0),
        _feature("2024-01-10", "600005", 0, is_zt=False, industry="医药生物", pct_chg=1.0),
        _feature("2024-01-10", "600006", 0, is_zt=False, industry="化工", pct_chg=1.0),
    ]
    reasons = [
        _reason("2024-01-08", "600001", "光模块", seal_amount=1e8, float_market_cap=5e9, first_seal_time="09:35:00"),
        _reason("2024-01-08", "600002", "光模块", seal_amount=2e8, float_market_cap=4e9, first_seal_time="10:00:00"),
        _reason("2024-01-08", "600003", "医药", confidence="low"),
        _reason("2024-01-09", "600001", "光模块", seal_amount=3e8, float_market_cap=5e9, first_seal_time="09:31:00"),
        _reason("2024-01-09", "600003", "医药", confidence="low"),
        _reason("2024-01-10", "600002", "光模块", seal_amount=4e8, float_market_cap=4e9, first_seal_time="10:30:00"),
        _reason("2024-01-10", "600003", "医药", confidence="low"),
    ]
    membership = [
        _member("600001", "光模块", "BK1128"),
        _member("600001", "液冷", "BK1138"),
        _member("600002", "光模块", "BK1128"),
        _member("600004", "光模块", "BK1128"),
        _member("600003", "医药", "BK1046"),
        _member("600005", "医药", "BK1046"),
    ]
    features_df = pd.DataFrame(features)
    reasons_df = pd.DataFrame(reasons)
    if truncate_at:
        features_df = features_df[features_df["date"] <= truncate_at]
        reasons_df = reasons_df[reasons_df["date"] <= truncate_at]
    return features_df, reasons_df, pd.DataFrame(membership)


def _indices() -> tuple[pd.DataFrame, pd.DataFrame]:
    theme_index = pd.DataFrame(
        [
            {"theme_code": "BK1128", "date": d, "close": 100.0 + i, "pct_chg": 1.0}
            for i, d in enumerate(ALL_DATES)
        ]
    )
    market_index = pd.DataFrame(
        [
            {"date": d, "close": 3000.0 + i, "pct_chg": 0.1}
            for i, d in enumerate(ALL_DATES)
        ]
    )
    return theme_index, market_index


def _registry() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"theme_code": "BK1128", "theme_name": "光模块", "is_active": True},
            {"theme_code": "BK1046", "theme_name": "医药", "is_active": True},
        ]
    )


def _build(truncate_at: str | None = None) -> dict[str, pd.DataFrame]:
    features, reasons, membership = _fixtures(truncate_at)
    theme_index, market_index = _indices()
    return build_theme_v2(
        features, reasons, membership, _registry(),
        theme_index, market_index, TAX,
    )


def _row(strength: pd.DataFrame, date: str, theme_id: str) -> pd.Series:
    hit = strength[(strength["date"] == date) & (strength["theme_id"] == theme_id)]
    assert len(hit) == 1
    return hit.iloc[0]


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------
def test_unique_primary_counts_core_members_once():
    built = _build()
    strength = built["strength"]
    membership = built["membership"]
    assert list(strength.columns) == STRENGTH_COLS
    assert list(membership.columns) == MEMBERSHIP_COLS

    optical = _theme("光模块")["theme_id"]
    row = _row(strength, "2024-01-08", optical)
    # 600001 同时带「液冷」标签，但只按唯一主因计入一次
    assert int(row["zt_count"]) == 2
    assert int(row["max_board"]) == 2
    assert int(row["zt_1"]) == 1 and int(row["zt_2"]) == 1
    assert row["leader_code"] == "600002"  # 板高优先
    assert int(row["leader_boards"]) == 2
    assert row["confidence"] == "exact"

    core = membership[
        (membership["date"] == "2024-01-08")
        & (membership["theme_id"] == optical)
        & (membership["membership_type"] == "core")
    ]
    assert sorted(core["code"].tolist()) == ["600001", "600002"]
    assert core["confirmed"].all()
    # 同一股票当日不会在 core 中重复
    assert not membership[membership["membership_type"] == "core"].duplicated(
        ["date", "code", "theme_id"]
    ).any()


def test_extended_members_do_not_raise_zt_count():
    built = _build()
    strength, membership = built["strength"], built["membership"]
    optical = _theme("光模块")["theme_id"]

    extended = membership[
        (membership["date"] == "2024-01-08")
        & (membership["theme_id"] == optical)
        & (membership["membership_type"] == "extended")
    ]
    assert extended["code"].tolist() == ["600004"]
    assert not bool(extended["confirmed"].iloc[0])
    assert set(extended["confidence"]) == {"snapshot"}

    # 扩散成员 600004 当日不是涨停，不增加唯一家数
    assert int(_row(strength, "2024-01-08", optical)["zt_count"]) == 2

    medicine = _theme("医药")["theme_id"]
    row = _row(strength, "2024-01-08", medicine)
    assert int(row["zt_count"]) == 1
    assert row["confidence"] == "low"
    med_ext = membership[
        (membership["date"] == "2024-01-08")
        & (membership["theme_id"] == medicine)
        & (membership["membership_type"] == "extended")
    ]
    assert med_ext["code"].tolist() == ["600005"]


def test_missing_reason_falls_back_to_industry():
    built = _build()
    strength = built["strength"]
    row = strength[strength["date"] == "2024-01-08"].set_index("theme_id")
    fallback_id = "IND_化工"
    assert fallback_id in row.index
    entry = row.loc[fallback_id]
    assert entry["theme_name"] == "化工"
    assert int(entry["zt_count"]) == 1
    assert entry["confidence"] == "industry"


def test_leader_broken_tracks_previous_day():
    built = _build()
    strength = built["strength"]
    optical = _theme("光模块")["theme_id"]
    assert _row(strength, "2024-01-09", optical)["leader_code"] == "600001"
    day3 = _row(strength, "2024-01-10", optical)
    assert day3["leader_code"] == "600002"
    assert bool(day3["leader_broken"])
    # 前一日龙头 600001 今日不在 core
    assert int(day3["persistence"]) == 3


def test_rs_and_heat_have_values_without_lookahead():
    built = _build()
    strength = built["strength"]
    optical = _theme("光模块")["theme_id"]
    row = _row(strength, "2024-01-08", optical)

    assert pd.notna(row["heat"])
    assert row["heat"] == pytest.approx(2 * 10 + 2 * 0.3 + 10 * 2, abs=1e-6)
    assert pd.isna(row["heat_pct"])  # 第 1 天自身滚动分位样本不足
    assert pd.notna(row["rs_5d"])  # 指数/大盘有前置历史，RS 可计算
    assert row["rs_5d"] > 0  # 题材 1% 跑赢大盘 0.1%

    evidence = json.loads(row["evidence_json"])
    assert evidence["index_quality"] == "theme_index"
    assert evidence["index_code"] == "BK1128"

    # 截断未来两天的特征/原因后，前两日结果必须完全一致（无未来数据）
    truncated = _build(truncate_at="2024-01-09")
    before = strength[strength["date"] <= "2024-01-09"].reset_index(drop=True)
    after = truncated["strength"][truncated["strength"]["date"] <= "2024-01-09"].reset_index(drop=True)
    pd.testing.assert_frame_equal(before, after)


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等与日期裁剪
# ---------------------------------------------------------------------------
def _seed_db(db: Database, dates: list[str]) -> None:
    rows = []
    reasons = []
    for i, day in enumerate(dates):
        rows.append(
            {
                "date": day, "code": "600001", "name": "甲", "is_zt": True,
                "is_broken": False, "boards": 1 + i, "amount": 1e8,
                "pct_chg": 10.0, "turnover": 1.0, "industry": "通信设备",
            }
        )
        boards = 2 if i == 3 else 0
        rows.append(
            {
                "date": day, "code": "600002", "name": "乙", "is_zt": i == 3,
                "is_broken": False, "boards": boards, "amount": 1e8,
                "pct_chg": 10.0 if i == 3 else 1.0, "turnover": 1.0, "industry": "通信设备",
            }
        )
        reasons.append(_reason(day, "600001", "光模块", seal_amount=1e8, float_market_cap=5e9))
        if i == 3:
            reasons.append(_reason(day, "600002", "光模块", seal_amount=2e8, float_market_cap=4e9))

    db.upsert(
        "stock_daily_features", pd.DataFrame(rows),
        ["date", "code", "name", "is_zt", "is_broken", "boards", "amount",
         "pct_chg", "turnover", "industry"],
    )
    db.upsert(
        "stock_limit_reason", pd.DataFrame(reasons),
        ["date", "code", "primary_theme_id", "primary_theme_name",
         "confidence", "seal_amount", "first_seal_time", "open_count", "float_market_cap"],
    )
    db.upsert(
        "stock_theme_membership",
        pd.DataFrame([_member("600001", "光模块", "BK1128"), _member("600002", "光模块", "BK1128")]),
        ["code", "theme_code", "theme_name", "source", "is_primary"],
    )
    db.upsert(
        "theme_registry",
        pd.DataFrame([{"theme_code": "BK1128", "theme_name": "光模块", "is_active": True}]),
        ["theme_code", "theme_name", "is_active"],
    )
    db.upsert(
        "theme_index_daily",
        pd.DataFrame(
            [
                {"theme_code": "BK1128", "date": d, "close": 100.0 + i, "pct_chg": 1.0}
                for i, d in enumerate(dates)
            ]
        ),
        ["theme_code", "date", "close", "pct_chg"],
    )
    db.upsert(
        "index_bars",
        pd.DataFrame(
            [
                {"code": "sh000001", "date": d, "close": 3000.0 + i, "pct_chg": 0.1}
                for i, d in enumerate(dates)
            ]
        ),
        ["code", "date", "close", "pct_chg"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])


def test_rebuild_is_idempotent_and_crops_by_date(tmp_db):
    dates = pd.bdate_range("2024-01-02", periods=6).strftime("%Y-%m-%d").tolist()
    _seed_db(tmp_db, dates)
    start, end = dates[2], dates[4]

    first = rebuild_theme_v2(tmp_db, {}, start, end, warmup_days=2)
    rows_first = {
        table: tmp_db.count(table)
        for table in ("theme_strength_daily", "theme_membership_daily", "theme_taxonomy")
    }
    second = rebuild_theme_v2(tmp_db, {}, start, end, warmup_days=2)
    rows_second = {
        table: tmp_db.count(table)
        for table in ("theme_strength_daily", "theme_membership_daily", "theme_taxonomy")
    }

    assert first == second
    assert rows_first == rows_second
    assert first["dates"] == 3
    assert first["theme_strength_daily"] == 3
    assert first["theme_membership_daily"] == 6

    strength = tmp_db.query("SELECT date FROM theme_strength_daily ORDER BY date")
    assert strength["date"].tolist() == [dates[2], dates[3], dates[4]]
    membership = tmp_db.query("SELECT DISTINCT date FROM theme_membership_daily ORDER BY date")
    assert membership["date"].tolist() == [dates[2], dates[3], dates[4]]

    # 只写目标区间：区间外重跑不会删除已写入的其它日期
    early = rebuild_theme_v2(tmp_db, {}, dates[0], dates[1], warmup_days=0)
    assert early["theme_strength_daily"] == 2
    assert tmp_db.count("theme_strength_daily") == 5
    all_dates = tmp_db.query("SELECT DISTINCT date FROM theme_strength_daily ORDER BY date")
    assert all_dates["date"].tolist() == dates[:5]
