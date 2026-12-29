"""主线波段策略：主线题材 + 中军/前排趋势股（不联网、不依赖 DB）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.mainline_swing import MainlineSwing

DATE = "2024-03-01"
THEME = "AI算力"
THEME_CODE = "T_AI"


def _bar(
    code: str,
    close: float = 20.0,
    *,
    name: str = "",
    pct: float = 3.0,
    amount: float = 1e8,
    one_word: bool = False,
    theme: str = THEME,
    is_st: bool = False,
    boards: int = 0,
    zt: bool = False,
) -> dict:
    return {
        "date": DATE,
        "code": code,
        "name": name or code,
        "close": close,
        "open": close,
        "high": close,
        "low": close,
        "preclose": close,
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
        "is_broken": False,
        "is_one_word": one_word,
        "seal_quality": 0.0,
        "theme": theme,
        "industry": theme,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "is_st": is_st,
    }


def _history(code: str, closes: list[float], *, amount: float = 1e8) -> pd.DataFrame:
    rows = []
    for i, close in enumerate(closes):
        pct = (close / closes[i - 1] - 1) * 100 if i else 0.0
        rows.append(_bar(code, close, pct=pct, amount=amount))
    return pd.DataFrame(rows)


def _theme(
    *,
    state: str = "主线",
    zt_count: int = 5,
    rs_5d: float = 6.0,
    heat: float = 80.0,
    theme_days: int = 0,
    max_board: int = 0,
) -> dict:
    return {
        "theme": THEME,
        "theme_code": THEME_CODE,
        "theme_state": state,
        "zt_count": zt_count,
        "rs_5d": rs_5d,
        "heat": heat,
        "theme_days": theme_days,
        "max_board": max_board,
    }


def _role(
    code: str,
    role: str,
    *,
    rank: int = 1,
    money: float | None = 70.0,
    sector: float | None = 80.0,
    quadrant: str = "",
) -> dict:
    metrics: dict = {"quadrant": quadrant} if quadrant else {}
    if money is not None:
        metrics["money_score"] = money
    if sector is not None:
        metrics["sector_score"] = sector
    return {
        "date": DATE,
        "theme_id": THEME_CODE,
        "theme_name": THEME,
        "code": code,
        "name": code,
        "role": role,
        "role_rank": rank,
        "metrics_json": json.dumps(metrics, ensure_ascii=False),
    }


def _ctx(
    features: list[dict],
    themes: list[dict],
    roles: list[dict],
    history: dict[str, pd.DataFrame],
    *,
    identity: list[dict] | None = None,
    theme_end: list[dict] | None = None,
) -> StrategyContext:
    cfg = load_config()
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": "发酵", "anchor_code": "", "anchor_state": ""},
        regime={},
        themes=pd.DataFrame(themes),
        features=pd.DataFrame(features),
        history=history,
        anchor_codes=set(),
        config=cfg,
        theme_v2=pd.DataFrame(themes),
        theme_roles=pd.DataFrame(roles),
        mainline=pd.DataFrame(),
        lifecycle=pd.DataFrame(),
        membership=pd.DataFrame(),
        identity=pd.DataFrame(identity or []),
        theme_end=pd.DataFrame(theme_end or []),
    )


def _run(ctx: StrategyContext) -> list:
    cfg = ctx.config
    return MainlineSwing(cfg["strategies"]["mainline_swing"], cfg).generate(ctx)


def _steady_closes() -> list[float]:
    return [10.0, 10.05, 10.1, 10.15, 10.2, 10.25, 10.3, 10.35, 10.4, 10.45]


def test_mainline_swing_picks_mid_and_front_trend_stocks():
    roles = [
        _role("600001", "中军/容量核心", rank=1),
        _role("600002", "前排/空间龙", rank=1),
    ]
    ctx = _ctx(
        [
            _bar("600001", 10.45, pct=3.0),
            _bar("600002", 11.0, pct=2.5),
        ],
        [_theme()],
        roles,
        {
            "600001": _history("600001", _steady_closes()),
            "600002": _history("600002", [11.0 * (1 + 0.005 * i) for i in range(10)]),
        },
    )
    cands = _run(ctx)
    assert {c.code for c in cands} == {"600001", "600002"}
    assert all("主线波段" in " ".join(c.reasons) for c in cands)
    assert all(c.stop_price < c.ref_price < c.target_price for c in cands)


def test_mainline_swing_skips_retreat_theme():
    ctx = _ctx(
        [_bar("600001", 10.45, pct=3.0)],
        [_theme(state="退潮")],
        [_role("600001", "中军/容量核心")],
        {"600001": _history("600001", _steady_closes())},
    )
    assert _run(ctx) == []


def test_mainline_swing_requires_mainline_theme():
    ctx = _ctx(
        [_bar("600001", 10.45, pct=3.0)],
        [_theme(state="轮动")],
        [_role("600001", "中军/容量核心")],
        {"600001": _history("600001", _steady_closes())},
    )
    assert _run(ctx) == []


def test_mainline_swing_rejects_overextended_one_word_and_illiquid():
    overextended = [10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.5, 11.5, 12.5, 14.0]
    over_ctx = _ctx(
        [_bar("600001", 14.0, pct=3.0)],
        [_theme()],
        [_role("600001", "中军/容量核心")],
        {"600001": _history("600001", overextended)},
    )
    assert _run(over_ctx) == []

    one_word_ctx = _ctx(
        [_bar("600001", 10.45, pct=1.0, one_word=True)],
        [_theme()],
        [_role("600001", "中军/容量核心")],
        {"600001": _history("600001", _steady_closes())},
    )
    assert _run(one_word_ctx) == []

    illiquid_ctx = _ctx(
        [_bar("600001", 10.45, pct=3.0, amount=4e7)],
        [_theme()],
        [_role("600001", "中军/容量核心")],
        {"600001": _history("600001", _steady_closes(), amount=4e7)},
    )
    assert _run(illiquid_ctx) == []


def test_mainline_swing_labels_early_and_strongest_setup():
    early = _ctx(
        [_bar("600002", 11.0, pct=2.5)],
        [_theme(max_board=2)],
        [_role("600002", "前排/空间龙")],
        {"600002": _history("600002", [11.0 * (1 + 0.004 * i) for i in range(10)])},
        identity=[
            {
                "date": DATE,
                "theme_id": THEME_CODE,
                "theme_name": THEME,
                "code": "600002",
                "identities": json.dumps(["先于"], ensure_ascii=False),
            }
        ],
    )
    cands = _run(early)
    assert [c.setup for c in cands] == ["先于"]
    assert cands[0].identity_labels == ["先于"]

    strongest = _ctx(
        [_bar("600002", 11.0, pct=2.5, boards=2, zt=True)],
        [_theme(max_board=2)],
        [_role("600002", "前排/空间龙")],
        {"600002": _history("600002", [11.0 * (1 + 0.004 * i) for i in range(10)])},
    )
    cands = _run(strongest)
    assert [c.setup for c in cands] == ["启动最强"]


def test_mainline_swing_skips_exit_only_theme():
    ctx = _ctx(
        [_bar("600001", 10.45, pct=3.0)],
        [_theme()],
        [_role("600001", "中军/容量核心")],
        {"600001": _history("600001", _steady_closes())},
        theme_end=[
            {
                "date": DATE,
                "theme_id": THEME_CODE,
                "theme_name": THEME,
                "end_date": DATE,
                "exit_only_until": "2024-03-15",
            }
        ],
    )
    assert _run(ctx) == []


def test_mainline_swing_allows_chasing_front_on_startup():
    roles = [
        _role("600002", "前排/空间龙"),
        _role("600003", "前排/空间龙"),
        _role("600001", "中军/容量核心"),
    ]
    ctx = _ctx(
        [
            _bar("600002", 11.5, pct=6.0, boards=1, zt=True),
            _bar("600003", 11.5, pct=6.0, boards=2, zt=True),
            _bar("600001", 10.6, pct=6.0),
        ],
        [_theme(state="主线", theme_days=3)],
        roles,
        {
            "600002": _history("600002", [11.5 * (1 + 0.004 * i) for i in range(10)]),
            "600003": _history("600003", [11.5 * (1 + 0.004 * i) for i in range(10)]),
            "600001": _history("600001", _steady_closes()),
        },
    )
    cands = _run(ctx)
    # 确认日允许追首板前排；连板前排打板与高开中军均不追
    assert [c.code for c in cands] == ["600002"]
