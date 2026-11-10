"""主线强度 Top N：弱市降仓、买点保留、一字不可买与触发区间。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.predict import daily_selection, plan_rules
from qd.predict.daily_selection import select_daily_top
from qd.strategies.base import Candidate

DATE = "2024-01-02"
DATES = ["2024-01-02", "2024-01-03"]
FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "theme", "industry", "is_st",
]
MARKET_COLS = ["date", "stage", "index_ret", "zt_count", "dt_count", "max_board", "heat"]


def _seed(
    db,
    codes: tuple[str, ...] = ("600000",),
    theme: str = "半导体",
    stage: str = "发酵",
    index_ret: float = 2.0,
    one_word: bool = False,
    mainline: bool = False,
    role: str = "",
) -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])
    bars = []
    for code in codes:
        bars.append(
            {
                "date": DATE, "code": code, "name": "测试股",
                "close": 10.0, "open": 10.0, "high": 10.5, "low": 9.8, "preclose": 10.0,
                "pct_chg": 5.0, "amount": 1e9, "turnover": 20.0, "boards": 3,
                "is_zt": True, "is_dt": False, "is_broken": False, "is_one_word": one_word,
                "theme": theme, "industry": theme, "is_st": False,
            }
        )
    db.upsert("stock_daily_features", pd.DataFrame(bars), FEATURE_COLS)
    db.upsert(
        "market_daily",
        pd.DataFrame(
            [{
                "date": DATE, "stage": stage, "index_ret": index_ret, "zt_count": 60,
                "dt_count": 2, "max_board": 5, "heat": 60.0,
            }]
        ),
        MARKET_COLS,
    )
    if mainline:
        db.upsert(
            "theme_mainline_daily",
            pd.DataFrame([{
                "date": DATE, "theme_id": theme, "theme_name": theme,
                "tier": "主线", "score": 80.0,
            }]),
            ["date", "theme_id", "theme_name", "tier", "score"],
        )
    if role:
        db.upsert(
            "theme_role_daily",
            pd.DataFrame([{
                "date": DATE, "theme_id": theme, "code": codes[0], "name": "测试股",
                "role": role, "role_rank": 1, "cycle_peak_boards": 0,
            }]),
            ["date", "theme_id", "code", "name", "role", "role_rank", "cycle_peak_boards"],
        )


def _cand(code: str, entry_mode: str = "", score: float = 80.0, grade: str = "核心") -> Candidate:
    return Candidate(
        code=code, name="测试股", strategy="dragon_capture", score=score, grade=grade,
        stage="发酵", theme="半导体", anchor_relation="none", buy_condition="",
        ref_price=10.0, stop_price=9.5, target_price=10.8, max_hold=5,
        priority=1, entry_mode=entry_mode,
    )


def _run(db, monkeypatch, cands: list[Candidate], include_gem_star: bool | None = None, **seed_kw):
    _seed(db, **seed_kw)
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: cands)
    cfg = load_config()
    # 买在分歧的结构过滤由 tests/test_divergence.py 覆盖；这里单独验证选强机制
    cfg["strategies"]["daily_selection"]["buy_on_divergence"] = False
    return select_daily_top(db, cfg, DATE, include_gem_star=include_gem_star)


def test_weak_market_keeps_top3_with_caps(tmp_db, monkeypatch):
    cands = [_cand(f"60000{i}") for i in range(5)]
    result = _run(tmp_db, monkeypatch, cands, stage="冰点")

    assert result["weak_market"] is True
    assert result["top_n"] == 3
    assert result["position_cap"] == pytest.approx(0.10)
    assert result["single_cap"] == pytest.approx(0.05)
    buyable = [c for c in result["candidates"] if c["entry_mode"] != "none"]
    assert len(buyable) == 5
    assert [c["priority"] for c in result["candidates"][:3]] == [1, 2, 3]
    assert result["summary"]["buyable"] == 3


def test_normal_market_keeps_all_candidates(tmp_db, monkeypatch):
    cands = [_cand(f"60000{i}") for i in range(5)]
    result = _run(tmp_db, monkeypatch, cands, stage="发酵", index_ret=2.0)

    assert result["weak_market"] is False
    assert result["top_n"] == 10
    assert result["summary"]["buyable"] == 5
    assert {c["code"] for c in result["candidates"]} == {f"60000{i}" for i in range(5)}


def test_limit_seal_entry_is_preserved(tmp_db, monkeypatch):
    result = _run(tmp_db, monkeypatch, [_cand("600000", entry_mode="limit_seal")])

    assert result["candidates"][0]["entry_mode"] == "limit_seal"


def test_one_word_stock_is_unbuyable(tmp_db, monkeypatch):
    result = _run(
        tmp_db, monkeypatch, [], theme="T1", one_word=True, mainline=True, role="板块龙",
    )

    item = next(c for c in result["candidates"] if c["code"] == "600000")
    assert item["entry_mode"] == "none"
    assert item["position_hint"] == 0.0
    assert result["summary"]["buyable"] == 0


def test_gem_star_excluded_by_default(tmp_db, monkeypatch):
    result = _run(
        tmp_db, monkeypatch, [], codes=("600000", "300001"), theme="T1",
        mainline=True, role="板块龙",
    )

    assert [c["code"] for c in result["candidates"]] == ["600000"]
    assert result["include_gem_star"] is False


def test_gem_star_included_when_enabled(tmp_db, monkeypatch):
    result = _run(
        tmp_db, monkeypatch, [], include_gem_star=True, codes=("600000", "300001"),
        theme="T1", mainline=True, role="板块龙",
    )

    assert {c["code"] for c in result["candidates"]} == {"600000", "300001"}
    assert result["include_gem_star"] is True


def test_legacy_view_filters_gem_star(tmp_db, monkeypatch):
    cands = [_cand("600000"), _cand("300001")]
    result = _run(tmp_db, monkeypatch, cands)

    assert [c["code"] for c in result["candidates"]] == ["600000"]


def test_trigger_range_by_setup_and_board_limit():
    low, high = plan_rules.trigger_range(10.0, "低位1进2", 0.10)
    assert low == pytest.approx(10.2)
    assert high == pytest.approx(10.7)

    low, high = plan_rules.trigger_range(10.0, "趋势低吸", 0.10)
    assert low == pytest.approx(9.9)
    assert high == pytest.approx(10.7)

    low, high = plan_rules.trigger_range(10.0, "前排打板", 0.20)
    assert low == pytest.approx(9.9)
    assert high == pytest.approx(11.2)
