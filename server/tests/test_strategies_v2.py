"""v2 题材/角色/主线/生命周期门控下的四策略测试（不联网、不依赖 DB）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.config import load_config
from qd.features.theme_view import attach_primary_theme, strength_view, view_mainline
from qd.strategies.base import StrategyContext
from qd.strategies.catch_up import CatchUp
from qd.strategies.dragon_capture import DragonCapture
from qd.strategies.high_low_switch import HighLowSwitch
from qd.strategies.registry import collect
from qd.strategies.second_wave import SecondWave

DATE = "2024-03-01"


# ---------------------------------------------------------------------------
# 构造辅助
# ---------------------------------------------------------------------------
def _bar(
    code: str,
    close: float = 20.0,
    *,
    name: str = "",
    boards: int = 0,
    zt: bool = False,
    one_word: bool = False,
    pct: float = 0.0,
    amount: float = 1e8,
    theme: str = "算力",
    seal: float = 0.9,
    anchor_risk: float = 0.0,
    relation: str = "none",
    high: float | None = None,
    low: float | None = None,
    open_: float | None = None,
) -> dict:
    return {
        "date": DATE,
        "code": code,
        "name": name or code,
        "close": close,
        "open": close if open_ is None else open_,
        "high": close if high is None else high,
        "low": close if low is None else low,
        "preclose": close,
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
        "is_broken": False,
        "is_one_word": one_word,
        "seal_quality": seal if zt else 0.0,
        "theme": theme,
        "industry": theme,
        "anchor_relation": relation,
        "anchor_risk": anchor_risk,
    }


def _v2_theme(
    theme: str = "算力",
    theme_id: str = "T_算力",
    *,
    tier: str = "主线",
    zt_count: int = 5,
    max_board: int = 4,
    leader_code: str = "600000",
    leader_boards: int = 4,
    leader_broken: bool = False,
    heat: float = 80.0,
    persistence: int = 3,
) -> dict:
    return {
        "date": DATE,
        "theme_id": theme_id,
        "theme_name": theme,
        "zt_count": zt_count,
        "broken_count": 0,
        "max_board": max_board,
        "zt_1": 1,
        "zt_2": 1,
        "zt_3": 1,
        "zt_4plus": 1,
        "zt_1_ratio": 0.2,
        "zt_20cm": 1,
        "theme_amount": 5e8,
        "breadth_up": 4,
        "breadth_down": 1,
        "heat": heat,
        "heat_pct": 0.9,
        "rs_5d": 6.0,
        "rs_10d": 8.0,
        "rs_20d": 10.0,
        "leader_code": leader_code,
        "leader_boards": leader_boards,
        "leader_seal": 1e8,
        "leader_broken": leader_broken,
        "divergence_flag": False,
        "persistence": persistence,
        "tier": tier,
        "confidence": "exact",
    }


def _mainline(theme: str = "算力", theme_id: str = "T_算力", tier: str = "主线") -> dict:
    return {
        "date": DATE,
        "theme_id": theme_id,
        "theme_name": theme,
        "tier": tier,
        "score": 80.0,
        "confidence": "exact",
    }


def _role(
    code: str,
    role: str,
    *,
    theme: str = "算力",
    theme_id: str = "T_算力",
    quadrant: str = "",
) -> dict:
    metrics = {"quadrant": quadrant} if quadrant else {}
    return {
        "date": DATE,
        "theme_id": theme_id,
        "theme_name": theme,
        "code": code,
        "name": code,
        "role": role,
        "role_rank": 1,
        "proxy": False,
        "metrics_json": json.dumps(metrics, ensure_ascii=False),
    }


def _lifecycle(
    code: str,
    state: str,
    *,
    theme: str = "算力",
    theme_id: str = "T_算力",
    headroom: float | None = None,
    money: float | None = None,
    quadrant: str = "",
    catch_up_allowed: bool | None = None,
) -> dict:
    evidence: dict = {}
    if catch_up_allowed is not None:
        evidence["catch_up_allowed"] = bool(catch_up_allowed)
    return {
        "date": DATE,
        "code": code,
        "name": code,
        "theme_id": theme_id,
        "theme_name": theme,
        "role": "",
        "state": state,
        "stage_days": 1,
        "money_score": money,
        "sector_score": None,
        "quadrant": quadrant,
        "anomaly_headroom": headroom,
        "anomaly_state": "",
        "evidence_json": json.dumps(evidence, ensure_ascii=False),
    }


def _ctx(
    stage: str,
    features: list[dict],
    strength_rows: list[dict] | None = None,
    *,
    mainline_rows: list[dict] | None = None,
    roles: list[dict] | None = None,
    lifecycle: list[dict] | None = None,
    membership: list[dict] | None = None,
    history: dict | None = None,
    identity: list[dict] | None = None,
    theme_end: list[dict] | None = None,
    **market,
) -> StrategyContext:
    mkt = {
        "date": DATE,
        "stage": stage,
        "anchor_code": "600000",
        "anchor_state": "一致",
        "anchor_broken": False,
        "theme_leader_break_count": 0,
        "prev_anchor_state": "",
    }
    mkt.update(market)
    life_df = pd.DataFrame(lifecycle or [])
    strength_df = pd.DataFrame(strength_rows or [])
    if strength_df.empty:
        themes = pd.DataFrame()
    else:
        themes = strength_view(strength_df, None if life_df.empty else life_df)
    return StrategyContext(
        date=DATE,
        market=mkt,
        regime={},
        themes=themes,
        features=pd.DataFrame(features),
        history=history or {},
        anchor_codes={"600000"},
        config=load_config(),
        theme_v2=themes,
        theme_roles=pd.DataFrame(roles or []),
        mainline=pd.DataFrame(mainline_rows or []),
        lifecycle=life_df,
        membership=pd.DataFrame(membership or []),
        identity=pd.DataFrame(identity or []),
        theme_end=pd.DataFrame(theme_end or []),
    )


def _second_wave_history() -> pd.DataFrame:
    closes = [10.0] * 5 + [10.5, 11.5, 12.7, 14.0] + [12.8, 11.0, 10.6, 10.5] + [11.55]
    boards = [0] * 5 + [1, 2, 3, 4] + [0, 0, 0, 0] + [1]
    zt = [False] * 5 + [True, True, True, True] + [False, False, False, False] + [True]
    amounts = [1e8] * 9 + [5e7] * 4 + [6e7]
    rows = []
    for i, (close, board, is_zt, amount) in enumerate(zip(closes, boards, zt, amounts)):
        rows.append(
            _bar(
                "600000",
                close,
                boards=board,
                zt=is_zt,
                amount=amount,
                pct=(close / closes[i - 1] - 1) * 100 if i else 0,
            )
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 擒龙
# ---------------------------------------------------------------------------
def test_dragon_capture_v2_leader_confirm_signal():
    ctx = _ctx(
        "发酵",
        [_bar("600000", boards=4, zt=True, seal=0.95)],
        [_v2_theme(zt_count=5, max_board=4, leader_boards=4, persistence=4)],
        mainline_rows=[_mainline()],
        roles=[_role("600000", "前排/空间龙", quadrant="真龙头/主升")],
        lifecycle=[_lifecycle("600000", "确认", money=70)],
    )
    cands = DragonCapture(ctx.config["strategies"]["dragon_capture"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].code == "600000"
    reasons = " ".join(cands[0].reasons)
    assert "真龙头/主升" in reasons
    assert "确认" in reasons


def test_dragon_capture_v2_one_day_and_giveup_skipped():
    one_day = _ctx(
        "发酵",
        [_bar("600000", boards=4, zt=True, seal=0.95)],
        [_v2_theme(tier="一日游")],
        mainline_rows=[_mainline(tier="一日游")],
        roles=[_role("600000", "前排/空间龙", quadrant="真龙头/主升")],
        lifecycle=[_lifecycle("600000", "确认", money=70)],
    )
    assert DragonCapture(one_day.config["strategies"]["dragon_capture"], one_day.config).generate(one_day) == []

    giveup = _ctx(
        "发酵",
        [_bar("600000", boards=4, zt=True, seal=0.95)],
        [_v2_theme()],
        mainline_rows=[_mainline()],
        roles=[_role("600000", "前排/空间龙", quadrant="放弃")],
        lifecycle=[_lifecycle("600000", "确认", money=70)],
    )
    assert DragonCapture(giveup.config["strategies"]["dragon_capture"], giveup.config).generate(giveup) == []


def _isolate_dragon(ctx: StrategyContext) -> StrategyContext:
    """关闭共振与其它策略，只保留擒龙，便于断言 collect 的统一加成。"""
    cfg = ctx.config
    cfg["strategies"].setdefault("resonance", {})["enabled"] = False
    for name in (
        "second_wave",
        "anomaly_second_wave",
        "first_board_to_second",
        "high_low_switch",
        "catch_up",
        "mainline_swing",
        "front_row_limit_up",
    ):
        cfg["strategies"].setdefault(name, {})["enabled"] = False
    cfg["strategies"].setdefault("dragon_capture", {})["enabled"] = True
    return ctx


def _dragon_ctx(theme_end: list[dict] | None = None) -> StrategyContext:
    return _isolate_dragon(
        _ctx(
            "发酵",
            [_bar("600000", boards=4, zt=True, seal=0.95)],
            [_v2_theme(zt_count=5, max_board=4, leader_boards=4, persistence=4)],
            mainline_rows=[_mainline()],
            roles=[_role("600000", "前排/空间龙", quadrant="真龙头/主升")],
            lifecycle=[_lifecycle("600000", "确认", money=70)],
            theme_end=theme_end,
        )
    )


def test_collect_applies_mainline_bonus():
    ctx = _dragon_ctx()
    base = DragonCapture(ctx.config["strategies"]["dragon_capture"], ctx.config).generate(ctx)
    assert len(base) == 1

    merged = collect(ctx)
    assert len(merged) == 1
    assert merged[0].score == min(100.0, base[0].score + 8.0)
    assert merged[0].position_hint == min(0.35, base[0].position_hint + 0.10)
    assert "主线题材加成 +8" in merged[0].reasons


def test_collect_drops_exit_only_theme():
    ctx = _dragon_ctx(
        theme_end=[
            {
                "date": DATE,
                "theme_id": "T_算力",
                "theme_name": "算力",
                "end_date": DATE,
                "exit_only_until": "2024-03-15",
            }
        ]
    )
    assert collect(ctx) == []


# ---------------------------------------------------------------------------
# 二波
# ---------------------------------------------------------------------------
def test_second_wave_v2_requires_second_wave_state_or_headroom():
    hist = _second_wave_history()
    ctx = _ctx(
        "修复",
        [hist.iloc[-1].to_dict()],
        [_v2_theme(zt_count=2, max_board=4, leader_boards=4)],
        mainline_rows=[_mainline()],
        lifecycle=[_lifecycle("600000", "二波启动", headroom=5.0, money=70)],
        history={"600000": hist},
    )
    cands = SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert any("异动安全垫" in r for r in cands[0].reasons)

    no_headroom = _ctx(
        "修复",
        [hist.iloc[-1].to_dict()],
        [_v2_theme(zt_count=2, max_board=4, leader_boards=4)],
        mainline_rows=[_mainline()],
        lifecycle=[_lifecycle("600000", "确认", headroom=None, money=80)],
        history={"600000": hist},
    )
    # 生命周期缺 headroom 时用指数收益代理计算，仍有正安全垫则允许二波
    fallback = SecondWave(
        no_headroom.config["strategies"]["second_wave"], no_headroom.config
    ).generate(no_headroom)
    assert len(fallback) == 1
    assert fallback[0].meta["anomaly_headroom"] is not None


# ---------------------------------------------------------------------------
# 高低切
# ---------------------------------------------------------------------------
def test_high_low_switch_v2_low_mainline_start_signal():
    ctx = _ctx(
        "分歧",
        [_bar("600001", 11.0, boards=2, zt=True, theme="机器人")],
        [
            _v2_theme("机器人", "T_机器人", zt_count=4, max_board=3, leader_code="600001",
                      leader_boards=2, heat=70, persistence=2),
            _v2_theme("算力", "T_算力", tier="退潮", zt_count=2, max_board=3,
                      leader_code="600000", leader_boards=3, heat=40, persistence=6),
        ],
        mainline_rows=[
            _mainline("机器人", "T_机器人"),
            _mainline("算力", "T_算力", tier="退潮"),
        ],
        lifecycle=[
            _lifecycle("600000", "退潮", theme="算力", theme_id="T_算力"),
            _lifecycle("600001", "启动", theme="机器人", theme_id="T_机器人"),
        ],
        anchor_broken=True,
        anchor_state="断板",
    )
    cands = HighLowSwitch(ctx.config["strategies"]["high_low_switch"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].theme == "机器人"

    rotation = _ctx(
        "分歧",
        [_bar("600001", 11.0, boards=1, zt=True, theme="机器人")],
        [_v2_theme("机器人", "T_机器人", tier="轮动", zt_count=4, max_board=1, leader_code="600001", leader_boards=1, heat=70, persistence=1)],
        mainline_rows=[_mainline("机器人", "T_机器人", tier="轮动")],
        lifecycle=[
            _lifecycle("600000", "分歧/首阴"),
            _lifecycle("600001", "启动", theme="机器人", theme_id="T_机器人"),
        ],
        anchor_broken=True,
        anchor_state="断板",
    )
    assert HighLowSwitch(rotation.config["strategies"]["high_low_switch"], rotation.config).generate(rotation) == []


# ---------------------------------------------------------------------------
# 补涨
# ---------------------------------------------------------------------------
def _catch_up_history() -> dict:
    leader_hist = pd.DataFrame(
        [
            _bar("600000", c, boards=min(i + 1, 5))
            for i, c in enumerate([10.0, 11.0, 12.0, 13.0, 14.0, 14.2, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0])
        ]
    )
    member_hist = pd.DataFrame(
        [_bar("600002", 10.0 + 0.07 * i, boards=0) for i in range(15)]
    )
    return {"600000": leader_hist, "600002": member_hist}


def _catch_up_features() -> list[dict]:
    return [
        _bar("600000", 25.0, boards=6, zt=True, seal=0.95, relation="theme_leader"),
        _bar("600002", 11.5, boards=1, zt=False, pct=4.0),
    ]


def test_catch_up_v2_mainline_catch_up_allowed_signal():
    ctx = _ctx(
        "发酵",
        _catch_up_features(),
        [_v2_theme(zt_count=5, max_board=6, leader_boards=6, heat=95)],
        mainline_rows=[_mainline()],
        roles=[
            _role("600000", "前排/空间龙", quadrant="真龙头/主升"),
            _role("600002", "补涨", quadrant="跟风/补涨"),
        ],
        lifecycle=[
            _lifecycle("600000", "加速", money=80, catch_up_allowed=True)
        ],
        history=_catch_up_history(),
    )
    cands = CatchUp(ctx.config["strategies"]["catch_up"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].code == "600002"

    retreat = _ctx(
        "发酵",
        _catch_up_features(),
        [_v2_theme(tier="退潮", zt_count=5, max_board=6, leader_boards=6, heat=95)],
        mainline_rows=[_mainline(tier="退潮")],
        roles=[
            _role("600000", "前排/空间龙", quadrant="放弃"),
            _role("600002", "补涨", quadrant="放弃"),
        ],
        lifecycle=[_lifecycle("600000", "退潮", money=20, catch_up_allowed=False)],
        history=_catch_up_history(),
    )
    assert CatchUp(retreat.config["strategies"]["catch_up"], retreat.config).generate(retreat) == []


# ---------------------------------------------------------------------------
# v2 为空时保持旧行为
# ---------------------------------------------------------------------------
def test_strategies_keep_legacy_behaviour_without_v2():
    legacy_theme = {
        "theme": "算力",
        "zt_count": 5,
        "max_board": 4,
        "leader_code": "600000",
        "leader_boards": 4,
        "ladder_score": 80,
        "assist_score": 90,
        "prev_zt_count": 3,
        "heat": 80,
    }
    ctx = StrategyContext(
        date=DATE,
        market={"stage": "发酵", "anchor_code": "600000", "anchor_state": "一致", "anchor_broken": False},
        regime={},
        themes=pd.DataFrame([legacy_theme]),
        features=pd.DataFrame([_bar("600000", boards=4, zt=True, seal=0.95)]),
        history={},
        anchor_codes={"600000"},
        config=load_config(),
    )
    assert not ctx.v2_active
    assert len(DragonCapture(ctx.config["strategies"]["dragon_capture"], ctx.config).generate(ctx)) == 1

    catch_theme = dict(legacy_theme, theme_state="大主线", leader_boards=6, max_board=6, zt_count=5, prev_zt_count=4)
    catch_ctx = StrategyContext(
        date=DATE,
        market={"stage": "发酵", "anchor_code": "600000", "anchor_state": "一致", "anchor_broken": False},
        regime={},
        themes=pd.DataFrame([catch_theme]),
        features=pd.DataFrame(_catch_up_features()),
        history=_catch_up_history(),
        anchor_codes={"600000"},
        config=load_config(),
    )
    cands = CatchUp(catch_ctx.config["strategies"]["catch_up"], catch_ctx.config).generate(catch_ctx)
    assert [c.code for c in cands] == ["600002"]


def test_theme_view_empty_inputs_are_safe():
    assert strength_view(pd.DataFrame()).empty
    assert attach_primary_theme(pd.DataFrame(), pd.DataFrame()).empty
    assert view_mainline(pd.DataFrame()).empty


# ---------------------------------------------------------------------------
# 首阴 / 反包 / 调整二波
# ---------------------------------------------------------------------------
def _hist_series(
    closes: list[float],
    pcts: list[float],
    boards: list[int],
    zt: list[bool],
    amounts: list[float],
) -> pd.DataFrame:
    return pd.DataFrame([
        _bar("600000", close, boards=board, zt=is_zt, pct=pct, amount=amount)
        for close, pct, board, is_zt, amount in zip(closes, pcts, boards, zt, amounts)
    ])


def _second_wave_ctx(history: pd.DataFrame, today: dict):
    return _ctx(
        "启动",
        [today],
        [_v2_theme("机器人", "T_机器人", zt_count=5, max_board=4, leader_code="600000",
                   leader_boards=3, persistence=4)],
        mainline_rows=[_mainline("机器人", "T_机器人")],
        lifecycle=[_lifecycle("600000", "二波启动", theme="机器人", theme_id="T_机器人",
                              headroom=12.0, money=70.0)],
        history={"600000": history},
    )


def _six_board_history() -> pd.DataFrame:
    closes = [10.0] * 9 + [11.0, 12.1, 13.31, 14.64, 16.1, 17.71]
    boards = [0] * 9 + [1, 2, 3, 4, 5, 6]
    zt = [False] * 9 + [True] * 6
    amounts = [1e8] * 15
    rows = [
        _bar("600000", close, boards=board, zt=flag, amount=amount, theme="机器人")
        for close, board, flag, amount in zip(closes, boards, zt, amounts)
    ]
    for close in (15.5, 15.0, 14.5, 13.59):
        rows.append(_bar("600000", close, boards=0, zt=False, amount=5e7, theme="机器人"))
    today = _bar(
        "600000", 14.95, boards=1, zt=True, pct=10.0, amount=1.5e8, theme="机器人",
        high=14.95, low=13.9, open_=14.0,
    )
    rows.append(today)
    return pd.DataFrame(rows)


def test_second_wave_labels_anomaly_second_wave_and_trailing():
    hist = _six_board_history()
    identity = [
        {
            "date": DATE,
            "theme_id": "T_机器人",
            "theme_name": "机器人",
            "code": "600000",
            "identities": json.dumps(["先于"], ensure_ascii=False),
        }
    ]
    ctx = _ctx(
        "启动",
        [hist.iloc[-1].to_dict()],
        [_v2_theme("机器人", "T_机器人", zt_count=5, max_board=6, leader_code="600000",
                   leader_boards=6, persistence=5)],
        mainline_rows=[_mainline("机器人", "T_机器人")],
        lifecycle=[_lifecycle("600000", "二波启动", theme="机器人", theme_id="T_机器人",
                              headroom=12.0, money=70.0)],
        history={"600000": hist},
        identity=identity,
    )
    cands = SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx)
    assert len(cands) == 1
    cand = cands[0]
    assert cand.setup == "绕异动二波"
    assert cand.take_profit_mode == "trailing"
    assert cand.identity_labels == ["先于"]
    assert cand.meta["peak_board"] == 6
    assert cand.meta["anomaly_headroom"] == 12.0


def test_second_wave_skips_exit_only_theme():
    hist = _six_board_history()
    ctx = _ctx(
        "启动",
        [hist.iloc[-1].to_dict()],
        [_v2_theme("机器人", "T_机器人", zt_count=5, max_board=6, leader_code="600000",
                   leader_boards=6, persistence=5)],
        mainline_rows=[_mainline("机器人", "T_机器人")],
        lifecycle=[_lifecycle("600000", "二波启动", theme="机器人", theme_id="T_机器人",
                              headroom=12.0, money=70.0)],
        history={"600000": hist},
        theme_end=[
            {
                "date": DATE,
                "theme_id": "T_机器人",
                "theme_name": "机器人",
                "end_date": DATE,
                "exit_only_until": "2024-03-15",
            }
        ],
    )
    assert SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx) == []


def test_second_wave_pullback_uses_dragon_reflux_mode(monkeypatch):
    import qd.strategies.second_wave as module

    fixed = {
        "mode": "龙头二波·分歧回流",
        "peak_board": 6,
        "pullback_days": 4,
        "drawdown": 0.2,
        "shrink": 0.4,
        "pullback_low": 15.0,
        "trigger_zt": False,
        "support": 70,
        "take_profit_mode": "trailing",
    }

    def fake(ctx, row, code=None, theme=None, params=None):
        return dict(fixed)

    monkeypatch.setattr(module, "detect_dragon_reflux", fake)

    today = _bar("600000", 15.5, boards=0, zt=False, pct=-2.0, amount=5e7, theme="机器人")
    ctx = _ctx(
        "修复",
        [today],
        [_v2_theme("机器人", "T_机器人", zt_count=5, max_board=6, leader_code="600000",
                   leader_boards=6, persistence=5)],
        mainline_rows=[_mainline("机器人", "T_机器人")],
        lifecycle=[_lifecycle("600000", "二波启动", theme="机器人", theme_id="T_机器人",
                              headroom=5.0, money=70.0)],
    )
    cands = SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx)

    assert len(cands) == 1
    cand = cands[0]
    assert cand.meta["mode"] == "龙头二波·分歧回流"
    assert cand.setup == "龙头二波·分歧回流"
    assert cand.setup != "波段二波"
    assert cand.take_profit_mode == "trailing"


def test_second_wave_first_yin_reversal():
    closes = [10.0] * 10 + [10.3, 10.6, 10.9, 11.2, 10.8, 11.4]
    pcts = [0.0] * 10 + [3.0, 3.0, 3.0, 3.0, -3.6, 5.5]
    boards = [0] * 10 + [1, 2, 2, 2, 0, 1]
    zt = [False] * 10 + [True, True, True, True, False, True]
    amounts = [1e8] * 14 + [5e7, 1.3e8]
    history = _hist_series(closes, pcts, boards, zt, amounts)
    today = _bar("600000", 11.4, boards=1, zt=True, pct=5.5, amount=1.3e8, theme="机器人")

    ctx = _second_wave_ctx(history, today)
    cands = SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].meta["mode"] == "首阴反包"


def test_second_wave_first_yin_platform():
    closes = [10.0] * 9 + [10.3, 10.6, 10.9, 11.2, 11.4, 11.0, 11.05, 11.1, 11.15, 11.7]
    pcts = [0.0] * 9 + [3.0, 3.0, 3.0, 3.0, -3.5, 0.5, 0.5, 0.45, 0.5, 5.0]
    boards = [0] * 9 + [1, 2, 3, 3, 0, 0, 0, 0, 0, 1]
    zt = [False] * 9 + [True, True, True, True, False, False, False, False, False, True]
    amounts = [1e8] * 13 + [5e7] + [1e8] * 4 + [1.4e8]
    history = _hist_series(closes, pcts, boards, zt, amounts)
    today = _bar("600000", 11.7, boards=1, zt=True, pct=5.0, amount=1.4e8, theme="机器人")

    ctx = _second_wave_ctx(history, today)
    cands = SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].meta["mode"] == "首阴调整二波"


def test_high_low_switch_rejects_false_switch():
    base = dict(
        stage="分歧",
        features=[_bar("600001", 11.0, boards=2, zt=True, theme="机器人")],
        strength_rows=[
            _v2_theme("机器人", "T_机器人", zt_count=4, max_board=3, leader_code="600001",
                      leader_boards=2, heat=70, persistence=2),
            _v2_theme("算力", "T_算力", zt_count=3, max_board=3, leader_code="600000",
                      leader_boards=3, heat=60, persistence=5),
        ],
        lifecycle=[
            _lifecycle("600000", "分歧/首阴", theme="算力", theme_id="T_算力"),
            _lifecycle("600001", "启动", theme="机器人", theme_id="T_机器人"),
        ],
        anchor_broken=True,
        anchor_state="断板",
    )
    # 旧主线仍为主线（未退潮）→ 不算真切换
    ctx = _ctx(
        **base,
        mainline_rows=[
            _mainline("机器人", "T_机器人"),
            _mainline("算力", "T_算力", tier="主线"),
        ],
    )
    assert HighLowSwitch(ctx.config["strategies"]["high_low_switch"], ctx.config).generate(ctx) == []

    # 新题材没有 ≥3 板高标 → 不接
    thin = _ctx(
        "分歧",
        [_bar("600001", 11.0, boards=2, zt=True, theme="机器人")],
        [
            _v2_theme("机器人", "T_机器人", zt_count=4, max_board=2, leader_code="600001",
                      leader_boards=2, heat=70, persistence=2),
            _v2_theme("算力", "T_算力", tier="退潮", zt_count=2, max_board=3,
                      leader_code="600000", leader_boards=3, heat=40, persistence=6),
        ],
        mainline_rows=[
            _mainline("机器人", "T_机器人"),
            _mainline("算力", "T_算力", tier="退潮"),
        ],
        lifecycle=[
            _lifecycle("600000", "退潮", theme="算力", theme_id="T_算力"),
            _lifecycle("600001", "启动", theme="机器人", theme_id="T_机器人"),
        ],
        anchor_broken=True,
        anchor_state="断板",
    )
    assert HighLowSwitch(thin.config["strategies"]["high_low_switch"], thin.config).generate(thin) == []


def test_high_low_switch_target_from_anchor_height():
    ctx = _ctx(
        "分歧",
        [_bar("600001", 11.0, boards=3, zt=True, theme="机器人")],
        [
            _v2_theme("机器人", "T_机器人", zt_count=5, max_board=3, leader_code="600001",
                      leader_boards=3, heat=75, persistence=2),
            _v2_theme("算力", "T_算力", tier="退潮", zt_count=2, max_board=6,
                      leader_code="600000", leader_boards=6, heat=40, persistence=6),
        ],
        mainline_rows=[
            _mainline("机器人", "T_机器人"),
            _mainline("算力", "T_算力", tier="退潮"),
        ],
        lifecycle=[
            _lifecycle("600000", "退潮", theme="算力", theme_id="T_算力"),
            _lifecycle("600001", "启动", theme="机器人", theme_id="T_机器人"),
        ],
        anchor_broken=True,
        anchor_state="断板",
        anchor_boards=6,
    )
    cands = HighLowSwitch(ctx.config["strategies"]["high_low_switch"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].meta["target_boards"] == 4  # 6 板 × 0.65
    assert cands[0].meta["require_gap_up"] == 0.05
