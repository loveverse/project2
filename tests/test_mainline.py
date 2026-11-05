"""相对分位主线引擎测试：主线/一日游/轮动/退潮/新题材与 market_summary/写库幂等。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.mainline import (
    MAINLINE_COLS,
    SUMMARY_COLS,
    classify_mainline,
    market_summary,
    rebuild_mainline,
)
from qd.features.theme_rebuild import STRENGTH_COLS

DATES = pd.bdate_range(end="2024-06-28", periods=24).strftime("%Y-%m-%d").tolist()


def _row(
    date: str,
    theme_id: str,
    name: str,
    *,
    zt: int = 1,
    max_board: int = 1,
    rs_5d: float = 1.0,
    persistence: int = 1,
    zt_1_ratio: float = 1.0,
    leader_broken: bool = False,
    leader_seal: float | None = None,
    confidence: str = "exact",
) -> dict:
    return {
        "date": date, "theme_id": theme_id, "theme_name": name,
        "theme_level": "L2", "zt_count": zt, "broken_count": 0,
        "max_board": max_board, "zt_1": 0, "zt_2": 0, "zt_3": 0, "zt_4plus": 0,
        "zt_1_ratio": zt_1_ratio, "zt_20cm": 0, "theme_amount": 1e8, "breadth_up": 1, "breadth_down": 0,
        "index_close": 100.0, "index_pct": 1.0,
        "rs_5d": rs_5d, "rs_10d": rs_5d, "rs_20d": rs_5d,
        "heat": 1.0, "heat_pct": 0.5, "leader_code": "600001",
        "leader_boards": max_board, "leader_seal": leader_seal,
        "leader_broken": leader_broken, "divergence_flag": False,
        "persistence": persistence, "confidence": confidence, "evidence_json": "{}",
    }


def _market(dates: list[str], zt_count: int = 10) -> pd.DataFrame:
    return pd.DataFrame({"date": list(dates), "zt_count": zt_count})


def _at(frame: pd.DataFrame, date: str, theme_id: str | None = None) -> pd.Series:
    hit = frame[frame["date"] == date]
    if theme_id is not None:
        hit = hit[hit["theme_id"] == theme_id]
    assert len(hit) == 1
    return hit.iloc[0]


# ---------------------------------------------------------------------------
# 五类序列
# ---------------------------------------------------------------------------
def _mainline_sequence() -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = [
        _row(d, "BK1128", "光模块", zt=1, max_board=1, leader_seal=1e8)
        for d in DATES[:20]
    ]
    for i, d in enumerate(DATES[20:], start=1):
        rows.append(
            _row(
                d, "BK1128", "光模块",
                zt=2 + i, max_board=2 + i, rs_5d=2.0, persistence=i,
                zt_1_ratio=0.2, leader_seal=(i + 1) * 1e8,
            )
        )
    return pd.DataFrame(rows), _market(DATES)


def test_mainline_sequence_is_mainline():
    strength, market = _mainline_sequence()
    mainline, updates = classify_mainline(strength, market)

    assert list(mainline.columns) == MAINLINE_COLS
    strong = _at(mainline, DATES[23], "BK1128")
    assert strong["tier"] == "主线"
    assert float(strong["score"]) >= 70
    assert not bool(strong["one_day_flag"])
    assert strong["confidence"] == "exact"
    assert float(strong["percentile"]) > 0.5

    evidence = json.loads(strong["evidence_json"])
    for key in ("zt_pct", "height_score", "persistence_score", "rs_pct",
                "concentration", "seal_pct", "zt_count", "persistence",
                "leader_broken", "window"):
        assert key in evidence
    assert evidence["window"] == 60
    assert evidence["zt_count"] == 6
    assert evidence["leader_broken"] is False

    # 持续性不足 3 日的强题材不判主线
    assert _at(mainline, DATES[21], "BK1128")["tier"] == "观察"
    assert "reason_regime" in updates.columns


def test_classify_uses_no_lookahead():
    strength, market = _mainline_sequence()
    full, _ = classify_mainline(strength, market)
    cutoff = DATES[21]
    truncated, _ = classify_mainline(
        strength[strength["date"] <= cutoff], market[market["date"] <= cutoff]
    )
    before = full[full["date"] <= cutoff].reset_index(drop=True)
    after = truncated[truncated["date"] <= cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(before, after)


def test_one_day_sequence_is_pulse():
    rows = [_row(d, "BK2001", "机器人") for d in DATES[:20]]
    rows.append(
        _row(
            DATES[20], "BK2001", "机器人",
            zt=6, max_board=1, zt_1_ratio=1.0, persistence=1, rs_5d=0.5,
        )
    )
    strength, market = pd.DataFrame(rows), _market(DATES[:21])
    mainline, _ = classify_mainline(strength, market)

    row = _at(mainline, DATES[20], "BK2001")
    assert row["tier"] == "一日游"
    assert bool(row["one_day_flag"])


def test_rotation_sequence_is_rotation():
    rows: list[dict] = []
    for theme_id, name, zt in (("BK3001", "算力", 4), ("BK3002", "半导体", 3), ("BK3003", "医药", 3)):
        for d in DATES[:20]:
            rows.append(_row(d, theme_id, name))
    for theme_id, name, zt in (("BK3001", "算力", 4), ("BK3002", "半导体", 3), ("BK3003", "医药", 3)):
        rows.append(
            _row(
                DATES[20], theme_id, name,
                zt=zt, max_board=2, rs_5d=2.0, persistence=2, zt_1_ratio=0.4,
            )
        )
    strength = pd.DataFrame(rows)
    market = _market(DATES[:21], zt_count=10)
    mainline, updates = classify_mainline(strength, market)

    day = mainline[mainline["date"] == DATES[20]]
    assert set(day["tier"]) == {"轮动"}
    assert len(day) == 3
    assert all(float(score) >= 60 for score in day["score"])

    summary = updates[updates["date"] == DATES[20]].iloc[0]
    assert summary["reason_regime"] == "轮动"
    assert summary["reason_mainline_theme"] == "算力"


def test_retreat_sequence():
    rows = [
        _row(d, "BK4001", "新能源", zt=4, max_board=3, persistence=1, zt_1_ratio=0.5, rs_5d=1.0)
        for d in DATES[:20]
    ]
    rows.append(
        _row(
            DATES[20], "BK4001", "新能源",
            zt=2, max_board=2, persistence=2, zt_1_ratio=0.5,
            rs_5d=-1.0, leader_broken=True,
        )
    )
    strength, market = pd.DataFrame(rows), _market(DATES[:21])
    mainline, _ = classify_mainline(strength, market)

    row = _at(mainline, DATES[20], "BK4001")
    assert row["tier"] == "退潮"


def test_new_theme_with_short_history_can_be_mainline():
    rows = [
        _row(
            d, "BK5001", "新题材",
            zt=6, max_board=5, rs_5d=3.0, persistence=3, zt_1_ratio=0.2,
            leader_seal=2e8,
        )
        for d in DATES[20:23]
    ]
    strength, market = pd.DataFrame(rows), _market(DATES[20:23])
    mainline, _ = classify_mainline(strength, market)

    # 新题材不再因 20 日历史不足被硬否决，结构达标即可进主线，但置信度降为 low
    assert (mainline["tier"] == "主线").any()
    row = _at(mainline, DATES[22], "BK5001")
    assert row["tier"] == "主线"
    assert row["confidence"] == "low"
    evidence = json.loads(row["evidence_json"])
    assert evidence["insufficient_history"] is True
    assert evidence["history_days"] == 3


# ---------------------------------------------------------------------------
# market_summary
# ---------------------------------------------------------------------------
def _summary_frame() -> pd.DataFrame:
    rows = [
        {"date": DATES[0], "theme_id": "BK1", "theme_name": "光模块", "tier": "主线",
         "score": 80.0, "zt_count": 5, "confidence": "exact"},
        {"date": DATES[0], "theme_id": "BK9", "theme_name": "其他", "tier": "观察",
         "score": 60.0, "zt_count": 3, "confidence": "exact"},
        {"date": DATES[1], "theme_id": "BK2", "theme_name": "机器人", "tier": "轮动",
         "score": 72.0, "zt_count": 4, "confidence": "exact"},
        {"date": DATES[1], "theme_id": "BK3", "theme_name": "半导体", "tier": "轮动",
         "score": 65.0, "zt_count": 3, "confidence": "exact"},
        {"date": DATES[2], "theme_id": "BK4", "theme_name": "医药", "tier": "一日游",
         "score": 55.0, "zt_count": 6, "confidence": "low"},
        {"date": DATES[2], "theme_id": "BK9", "theme_name": "其他", "tier": "观察",
         "score": 50.0, "zt_count": 2, "confidence": "exact"},
        {"date": DATES[3], "theme_id": "BK5", "theme_name": "退潮题材", "tier": "退潮",
         "score": 40.0, "zt_count": 2, "confidence": "exact"},
        {"date": DATES[3], "theme_id": "BK9", "theme_name": "其他", "tier": "观察",
         "score": 30.0, "zt_count": 1, "confidence": "exact"},
    ]
    return pd.DataFrame(rows)


def test_market_summary_four_regimes():
    mainline = _summary_frame()
    market = _market(DATES[:4], zt_count=10)
    summary = market_summary(mainline, market)

    assert list(summary.columns) == SUMMARY_COLS
    assert summary["date"].tolist() == DATES[:4]

    assert summary.iloc[0]["reason_regime"] == "主线"
    assert summary.iloc[0]["reason_mainline_theme"] == "光模块"
    assert summary.iloc[0]["reason_confidence"] == "exact"

    assert summary.iloc[1]["reason_regime"] == "轮动"
    assert summary.iloc[1]["reason_mainline_theme"] == "机器人"

    assert summary.iloc[2]["reason_regime"] == "一日游"
    assert summary.iloc[2]["reason_mainline_theme"] == "医药"
    assert summary.iloc[2]["reason_confidence"] == "low"

    assert summary.iloc[3]["reason_regime"] == "混沌"
    assert summary.iloc[3]["reason_mainline_theme"] == "退潮题材"


def test_market_summary_empty_mainline_falls_back_to_chaos():
    summary = market_summary(pd.DataFrame(columns=MAINLINE_COLS), _market(DATES[:2]))
    assert summary["date"].tolist() == DATES[:2]
    assert set(summary["reason_regime"]) == {"混沌"}
    assert set(summary["reason_mainline_theme"]) == {""}


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等写入与 market_daily 列保护
# ---------------------------------------------------------------------------
def _seed_mainline_db(db, dates: list[str]) -> None:
    rows = [
        _row(d, "BK1128", "光模块", zt=1, max_board=1, leader_seal=1e8)
        for d in dates[:20]
    ]
    for j, d in enumerate(dates[20:], start=1):
        rows.append(
            _row(
                d, "BK1128", "光模块",
                zt=2 + j, max_board=2 + j, rs_5d=2.0, persistence=j,
                zt_1_ratio=0.2, leader_seal=(j + 1) * 1e8,
            )
        )
    db.upsert("theme_strength_daily", pd.DataFrame(rows), STRENGTH_COLS)
    for d in dates:
        db.execute(
            "INSERT INTO market_daily "
            "(date, zt_count, dt_count, total_amount, max_board, theme_regime, mainline_theme) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (d, 10, 2, 1e8, 5, "旧主线", "旧题材"),
        )
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])


def test_rebuild_mainline_idempotent_and_preserves_market_columns(tmp_db):
    _seed_mainline_db(tmp_db, DATES)
    start, end = DATES[21], DATES[23]

    first = rebuild_mainline(tmp_db, start, end, warmup_days=60)
    count_first = tmp_db.count("theme_mainline_daily")
    second = rebuild_mainline(tmp_db, start, end, warmup_days=60)
    count_second = tmp_db.count("theme_mainline_daily")

    assert first == second
    assert count_first == count_second == 3
    assert first == {"themes": 1, "dates": 3, "mainline_days": 2}

    stored = tmp_db.query("SELECT date, tier FROM theme_mainline_daily ORDER BY date")
    assert stored["date"].tolist() == [DATES[21], DATES[22], DATES[23]]
    assert stored["tier"].tolist() == ["观察", "主线", "主线"]

    market = tmp_db.query(
        "SELECT date, dt_count, total_amount, max_board, theme_regime, mainline_theme, "
        "reason_mainline_theme, reason_regime FROM market_daily "
        "WHERE date BETWEEN ? AND ? ORDER BY date",
        (start, end),
    )
    assert market["dt_count"].tolist() == [2, 2, 2]
    assert market["total_amount"].tolist() == [1e8, 1e8, 1e8]
    assert market["max_board"].tolist() == [5, 5, 5]
    assert market["theme_regime"].tolist() == ["旧主线", "旧主线", "旧主线"]
    assert market["mainline_theme"].tolist() == ["旧题材", "旧题材", "旧题材"]
    assert market["reason_mainline_theme"].tolist() == ["光模块", "光模块", "光模块"]
    assert market["reason_regime"].tolist() == ["混沌", "主线", "主线"]


def test_rebuild_mainline_empty_strength_returns_zeros(tmp_db):
    result = rebuild_mainline(tmp_db, "2024-01-02", "2024-01-10", warmup_days=5)
    assert result == {"themes": 0, "dates": 0, "mainline_days": 0}


def test_classify_empty_inputs():
    mainline, updates = classify_mainline(pd.DataFrame(columns=STRENGTH_COLS), _market([]))
    assert list(mainline.columns) == MAINLINE_COLS
    assert mainline.empty
    assert list(updates.columns) == SUMMARY_COLS
    assert updates.empty
