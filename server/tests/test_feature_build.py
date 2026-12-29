"""特征流水线端到端、滚动 warmup 与幂等测试。"""

from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from qd.config import load_config
from qd.store.db import Database
from qd.sync.feature_build import build_features, warmup_start
from tests.conftest import basic_frame, make_bar

DERIVED_TABLES = [
    "stock_daily_features",
    "theme_daily",
    "anchor_history",
    "regime_daily",
    "market_daily",
]


def _seed(db: Database, n_days: int = 5) -> None:
    dates = pd.date_range("2024-01-02", periods=n_days, freq="B").strftime("%Y-%m-%d").tolist()
    rows = []
    pre = 10.0
    for i, d in enumerate(dates):
        # A 连续涨停，pre 沿用上一日收盘，涨停价与 limit.py 的四舍五入口径一致
        close = round(pre * 1.1, 2)
        rows.append(make_bar(d, "600000", "A", pre, close))
        pre = close
        # B 首板后震荡
        rows.append(make_bar(d, "600001", "B", 10.0, 10.5 if i == 0 else 10.2))
        # C 创业板 20% 首板后回落
        rows.append(make_bar(d, "300001", "C", 10.0, 12.0 if i == 0 else 11.0, industry="算力"))
    bars = pd.DataFrame(rows)
    basic = basic_frame({"600000": ("A", "半导体"), "600001": ("B", "半导体"), "300001": ("C", "算力")})
    db.upsert("daily_bars", bars, [
        "code", "date", "open", "high", "low", "close", "preclose", "volume", "amount",
        "turnover", "pct_chg", "is_st", "trade_status", "source",
    ])
    db.upsert("stock_basic", basic, ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"])
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])
    idx = pd.DataFrame([
        {
            "code": "sh000001", "date": d, "open": 3000, "high": 3010, "low": 2990,
            "close": 3000 + i, "preclose": 3000, "amount": 1e10, "pct_chg": 0.1,
        }
        for i, d in enumerate(dates)
    ])
    db.upsert("index_bars", idx, ["code", "date", "open", "high", "low", "close", "preclose", "amount", "pct_chg"])


def test_build_features_end_to_end(tmp_db):
    _seed(tmp_db, 5)
    cfg = load_config()
    counts = build_features(tmp_db, cfg, start="2024-01-01", end="2024-12-31")
    assert counts["market_daily"] == 5
    assert counts["theme_daily"] > 0
    market = tmp_db.query("SELECT date, stage, heat, zt_count, max_board FROM market_daily ORDER BY date")
    assert market["date"].tolist() == pd.date_range("2024-01-02", periods=5, freq="B").strftime("%Y-%m-%d").tolist()
    # A 连续涨停，最高板应逐日上升
    assert market["max_board"].iloc[-1] == 5


def test_no_lookahead_market(tmp_path):
    cfg = load_config()
    db1 = Database(str(tmp_path / "a.duckdb"))
    db1.init_schema()
    _seed(db1, 5)
    build_features(db1, cfg, start="2024-01-01", end="2024-01-05")

    db2 = Database(str(tmp_path / "b.duckdb"))
    db2.init_schema()
    _seed(db2, 5)
    build_features(db2, cfg, start="2024-01-01", end="2024-12-31")

    cols = ["date", "zt_count", "max_board", "prev_zt_median_ret", "stage", "heat"]
    a = db1.query(f"SELECT {', '.join(cols)} FROM market_daily ORDER BY date")
    b = db2.query(f"SELECT {', '.join(cols)} FROM market_daily ORDER BY date").head(len(a))
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))


# ---------------------------------------------------------------------------
# 每日滚动特征重建（warmup）
# ---------------------------------------------------------------------------


def _rolling_dates(n_days: int = 45) -> list[str]:
    return pd.date_range("2024-01-02", periods=n_days, freq="B").strftime("%Y-%m-%d").tolist()


def _seed_rolling(db: Database, n_days: int = 45) -> list[str]:
    """多日合成行情：A 连续涨停（连板递增），B/C 间歇涨停（制造滚动分布）。"""
    dates = _rolling_dates(n_days)
    rows = []
    pre_a = 10.0
    for i, d in enumerate(dates):
        close_a = round(pre_a * 1.1, 2)
        rows.append(make_bar(d, "600000", "A", pre_a, close_a))
        pre_a = close_a
        # B 每 4 个交易日一板，其余小涨
        rows.append(make_bar(d, "600001", "B", 10.0, 11.0 if i % 4 == 0 else 10.3))
        # C 创业板每 5 个交易日一板（20% 涨停）
        rows.append(make_bar(d, "300001", "C", 10.0, 12.0 if i % 5 == 0 else 10.5, industry="算力"))
    bars = pd.DataFrame(rows)
    basic = basic_frame({"600000": ("A", "半导体"), "600001": ("B", "半导体"), "300001": ("C", "算力")})
    db.upsert(
        "daily_bars",
        bars,
        [
            "code", "date", "open", "high", "low", "close", "preclose", "volume", "amount",
            "turnover", "pct_chg", "is_st", "trade_status", "source",
        ],
    )
    db.upsert(
        "stock_basic", basic,
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])
    idx = pd.DataFrame(
        [
            {
                "code": "sh000001", "date": d, "open": 3000, "high": 3010, "low": 2990,
                "close": 3000 + i, "preclose": 3000, "amount": 1e10, "pct_chg": 0.1,
            }
            for i, d in enumerate(dates)
        ]
    )
    db.upsert(
        "index_bars", idx,
        ["code", "date", "open", "high", "low", "close", "preclose", "amount", "pct_chg"],
    )
    return dates


def _new_db(tmp_path, name: str) -> Database:
    db = Database(str(tmp_path / name))
    db.init_schema()
    return db


def test_warmup_start_uses_trade_calendar():
    calendar = pd.date_range("2024-01-01", periods=200, freq="B").strftime("%Y-%m-%d").tolist()
    start = calendar[150]
    assert warmup_start(start, calendar, 120) == calendar[30]
    # 日历不足 120 个交易日时退回 start 前 180 个自然日
    early = calendar[50]
    fallback = (dt.date.fromisoformat(early) - dt.timedelta(days=180)).isoformat()
    assert warmup_start(early, calendar, 120) == fallback
    assert warmup_start(start, calendar, 0) == start


def test_warmup_builds_boards_percentile_and_regime(tmp_path):
    cfg = load_config()
    db = _new_db(tmp_path, "warm.duckdb")
    dates = _seed_rolling(db, 45)
    target = dates[-1]
    counts = build_features(db, cfg, start=target, end=target)
    assert counts["market_daily"] == 1

    feat = db.query(
        "SELECT boards, zt_5d, zt_10d FROM stock_daily_features WHERE date = ? AND code = '600000'",
        (target,),
    ).iloc[0]
    # 连续 45 个交易日涨停：只有使用 warmup 才能得到 45 板（单日构建只会是 1）
    assert int(feat["boards"]) == 45
    assert int(feat["zt_5d"]) == 5
    assert int(feat["zt_10d"]) == 10

    regime = db.query("SELECT * FROM regime_daily WHERE date = ?", (target,)).iloc[0]
    # 20 日中枢来自 warmup 历史（最后 20 日最高板为 26..45），不是单日的 NaN
    assert regime["height_center_20"] == pytest.approx(35.5, abs=0.5)
    assert float(regime["height_ratio"]) == pytest.approx(45 / 35.5, rel=0.02)
    assert pd.notna(regime["zt_center_60"])

    market = db.query("SELECT heat, stage FROM market_daily WHERE date = ?", (target,)).iloc[0]
    # 60 日滚动分位有历史样本，heat 不应退化为样本不足时的默认 50
    assert pd.notna(market["heat"])
    assert market["heat"] != pytest.approx(50.0, abs=1e-6)

    # 对照：关闭 warmup 后同一目标日连板退化为 1，regime 中枢为空
    no_warm = _new_db(tmp_path, "no_warm.duckdb")
    _seed_rolling(no_warm, 45)
    build_features(no_warm, cfg, start=target, end=target, warmup_days=0)
    bare = no_warm.query(
        "SELECT boards FROM stock_daily_features WHERE date = ? AND code = '600000'", (target,)
    ).iloc[0]
    assert int(bare["boards"]) == 1
    bare_regime = no_warm.query("SELECT * FROM regime_daily WHERE date = ?", (target,)).iloc[0]
    assert pd.isna(bare_regime["height_center_20"])


def test_only_target_range_written(tmp_db):
    dates = _seed_rolling(tmp_db, 45)
    cfg = load_config()
    start, end = dates[40], dates[42]
    build_features(tmp_db, cfg, start=start, end=end)

    for table in DERIVED_TABLES:
        rng = tmp_db.query(f"SELECT MIN(date) AS lo, MAX(date) AS hi FROM {table}").iloc[0]
        assert str(rng["lo"]) >= start, table
        assert str(rng["hi"]) <= end, table
    warm_rows = tmp_db.query("SELECT COUNT(*) AS n FROM market_daily WHERE date < ?", (start,)).iloc[0]
    assert int(warm_rows["n"]) == 0
    # 目标区间的首日已使用 warmup 计算连板
    feat = tmp_db.query(
        "SELECT boards FROM stock_daily_features WHERE date = ? AND code = '600000'", (start,)
    ).iloc[0]
    assert int(feat["boards"]) == 41


ORDER_KEYS = {
    "stock_daily_features": "date, code",
    "theme_daily": "date, theme",
    "anchor_history": "date, code, role",
    "regime_daily": "date",
    "market_daily": "date",
}


def test_rerun_is_idempotent(tmp_db):
    dates = _seed_rolling(tmp_db, 45)
    cfg = load_config()
    start, end = dates[35], dates[-1]
    first = build_features(tmp_db, cfg, start=start, end=end)
    snapshot = {
        table: tmp_db.query(f"SELECT * FROM {table} ORDER BY {ORDER_KEYS[table]}")
        for table in DERIVED_TABLES
    }

    second = build_features(tmp_db, cfg, start=start, end=end)
    assert second == first
    for table in DERIVED_TABLES:
        after = tmp_db.query(f"SELECT * FROM {table} ORDER BY {ORDER_KEYS[table]}")
        assert len(after) == len(snapshot[table])
        pd.testing.assert_frame_equal(after.reset_index(drop=True), snapshot[table].reset_index(drop=True))


def test_single_day_entry_matches_batch_interval(tmp_path):
    cfg = load_config()
    dates = _rolling_dates(45)
    target = dates[-1]

    single = _new_db(tmp_path, "single.duckdb")
    _seed_rolling(single, 45)
    build_features(single, cfg, start=target, end=target)

    batch = _new_db(tmp_path, "batch.duckdb")
    _seed_rolling(batch, 45)
    build_features(batch, cfg, start=dates[35], end=target)

    cases = {
        "market_daily": [
            "date", "zt_count", "dt_count", "broken_count", "max_board", "heat",
            "stage", "raw_stage", "confidence", "prev_zt_median_ret",
        ],
        "regime_daily": [
            "date", "height_center_20", "height_center_60", "height_ratio",
            "zt_center_20", "zt_center_60", "premium_center_20",
        ],
        "stock_daily_features": ["date", "code", "boards", "zt_5d", "zt_10d", "seal_quality"],
        "theme_daily": ["date", "theme", "zt_count", "max_board", "leader_code", "prev_zt_count"],
        "anchor_history": ["date", "code", "role", "boards", "state"],
    }
    for table, cols in cases.items():
        a = single.query(
            f"SELECT {', '.join(cols)} FROM {table} WHERE date = ? ORDER BY {cols[1]}", (target,)
        ).reset_index(drop=True)
        b = batch.query(
            f"SELECT {', '.join(cols)} FROM {table} WHERE date = ? ORDER BY {cols[1]}", (target,)
        ).reset_index(drop=True)
        pd.testing.assert_frame_equal(a, b, check_dtype=False)


def test_empty_result_clears_target_range(tmp_db):
    dates = _seed_rolling(tmp_db, 45)
    cfg = load_config()
    target = dates[-1]
    build_features(tmp_db, cfg, start=target, end=target)
    assert tmp_db.count("market_daily") == 1

    # 目标日无日线（warmup 仍在），新结果为空时应删除目标区间的旧行
    tmp_db.execute("DELETE FROM daily_bars WHERE date = ?", (target,))
    counts = build_features(tmp_db, cfg, start=target, end=target)
    assert counts == {table: 0 for table in DERIVED_TABLES}
    for table in DERIVED_TABLES:
        stale = tmp_db.query(f"SELECT COUNT(*) AS n FROM {table} WHERE date = ?", (target,)).iloc[0]
        assert int(stale["n"]) == 0, table
