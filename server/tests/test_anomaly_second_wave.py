"""绕异动二波策略测试（不联网、不依赖 DB）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.config import load_config
from qd.strategies.anomaly_second_wave import AnomalySecondWave
from qd.strategies.base import StrategyContext

DATE = "2024-03-01"
CODE = "600000"
THEME = "算力"
THEME_ID = "T_算力"


def _row(
    date: str,
    close: float,
    amount: float,
    boards: int,
    zt: bool,
) -> dict:
    pct = 10.0 if zt else 0.0
    return {
        "date": date,
        "code": CODE,
        "name": CODE,
        "close": close,
        "open": close * 0.98,
        "high": close,
        "low": close * 0.97,
        "preclose": close / (1 + pct / 100.0),
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
        "is_broken": False,
        "is_one_word": False,
        "is_st": False,
        "theme": THEME,
        "industry": THEME,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "official_seal_amount": 5e7,
        "official_first_seal": "09:40:00",
        "official_broken_times": 0,
    }


def _history(today: dict, *, pullback_days: int = 4) -> pd.DataFrame:
    rows: list[dict] = []
    # 9 个平盘日 + 6 连板
    closes = [10.0] * 9 + [11.0, 12.1, 13.31, 14.64, 16.1, 17.71]
    boards = [0] * 9 + [1, 2, 3, 4, 5, 6]
    zt = [False] * 9 + [True] * 6
    amounts = [1e8] * 15
    for index, (close, board, flag, amount) in enumerate(zip(closes, boards, zt, amounts)):
        rows.append(_row(f"2024-01-{index + 1:02d}", close, amount, board, flag))
    # 调整期：收盘不破 MA10、缩量至峰值 40%
    adjust = [16.8, 16.2, 15.9, 15.5][:pullback_days]
    for offset, close in enumerate(adjust):
        rows.append(_row(f"2024-02-{offset + 1:02d}", close, 4e7, 0, False))
    rows.append(today)
    return pd.DataFrame(rows)


def _today(*, zt: bool = True, close: float = 17.05) -> dict:
    return _row(DATE, close, 1.5e8, 1 if zt else 0, zt)


def _role() -> dict:
    metrics = {"float_market_cap": 80e8, "seal_amount": 5e7, "first_seal_time": "09:40:00"}
    return {
        "date": DATE,
        "theme_id": THEME_ID,
        "theme_name": THEME,
        "code": CODE,
        "name": CODE,
        "role": "前排/空间龙",
        "role_rank": 1,
        "metrics_json": json.dumps(metrics, ensure_ascii=False),
    }


def _ctx(
    today: dict,
    *,
    history: pd.DataFrame | None = None,
    headroom: float | None = 12.0,
    tier: str = "启动",
    theme_end: list[dict] | None = None,
    market_stage: str = "启动",
) -> StrategyContext:
    themes = pd.DataFrame(
        [
            {
                "date": DATE,
                "theme": THEME,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "zt_count": 5,
                "max_board": 6,
                "heat": 80.0,
                "leader_code": CODE,
                "theme_state": tier,
            }
        ]
    )
    mainline = pd.DataFrame(
        [{"date": DATE, "theme_id": THEME_ID, "theme_name": THEME, "tier": tier}]
    )
    lifecycle = pd.DataFrame(
        [
            {
                "date": DATE,
                "code": CODE,
                "name": CODE,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "state": "二波启动",
                "anomaly_headroom": headroom,
            }
        ]
    )
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": market_stage, "anchor_code": ""},
        regime={},
        themes=themes,
        features=pd.DataFrame([today]),
        history={CODE: history if history is not None else _history(today)},
        anchor_codes=set(),
        config=load_config(),
        theme_v2=themes,
        theme_roles=pd.DataFrame([_role()]),
        mainline=mainline,
        lifecycle=lifecycle,
        identity=pd.DataFrame(),
        theme_end=pd.DataFrame(theme_end or []),
    )


def _run(ctx: StrategyContext) -> list:
    cfg = ctx.config
    return AnomalySecondWave(cfg["strategies"].get("anomaly_second_wave", {}), cfg).generate(ctx)


def test_anomaly_second_wave_generates_after_six_board_pullback():
    cands = _run(_ctx(_today()))
    assert len(cands) == 1
    cand = cands[0]
    assert cand.setup == "绕异动二波"
    assert cand.take_profit_mode == "trailing"
    assert cand.max_hold == 10
    assert cand.position_hint == 0.20
    assert cand.meta["peak_board"] == 6
    assert cand.meta["pullback_days"] == 4
    assert cand.meta["anomaly_headroom"] == 12.0
    assert cand.meta["emotion_gate"]["level"] == "neutral"
    assert cand.score >= 60


def test_anomaly_second_wave_blocked_by_weak_emotion():
    assert _run(_ctx(_today(), market_stage="冰点")) == []


def test_anomaly_second_wave_rejects_zero_headroom():
    assert _run(_ctx(_today(), headroom=0.0)) == []


def test_anomaly_second_wave_rejects_ma10_break():
    assert _run(_ctx(_today(close=14.0))) == []


def test_anomaly_second_wave_rejects_one_day_pullback():
    today = _today()
    history = _history(today, pullback_days=1)
    assert _run(_ctx(today, history=history)) == []


def test_anomaly_second_wave_rejects_retreat_theme_and_exit_only():
    assert _run(_ctx(_today(), tier="退潮")) == []

    ended = _ctx(
        _today(),
        theme_end=[
            {
                "date": DATE,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "end_date": DATE,
                "exit_only_until": "2024-03-15",
            }
        ],
    )
    assert _run(ended) == []


def test_anomaly_second_wave_pullback_uses_dragon_reflux(monkeypatch):
    import qd.strategies.anomaly_second_wave as module

    fixed = {
        "mode": "龙头二波·分歧回流",
        "peak_board": 6,
        "pullback_days": 4,
        "drawdown": 0.2,
        "shrink": 0.4,
        "pullback_low": 15.0,
        "trigger_zt": False,
        "support": 70,
    }
    calls: list[dict] = []

    def fake(ctx, row, code=None, theme=None, params=None):
        calls.append(dict(params or {}))
        return dict(fixed)

    monkeypatch.setattr(module, "detect_dragon_reflux", fake)

    today = _row(DATE, 15.5, 5e7, 0, False)
    today["pct_chg"] = -2.0
    cands = _run(_ctx(today))

    assert calls and calls[0]["min_peak_boards"] == 5
    assert calls[0]["min_support"] == 60.0
    assert len(cands) == 1
    assert cands[0].setup == "龙头二波·分歧回流"
    assert cands[0].take_profit_mode == "trailing"
