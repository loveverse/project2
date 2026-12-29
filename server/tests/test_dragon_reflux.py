"""龙头二波 · 分歧回流识别测试（合成行情，不依赖真实数据库）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.strategies.base import StrategyContext
from qd.strategies.dragon_reflux import detect_dragon_reflux

DATE = "2024-03-15"
THEME = "机器人"
THEME_ID = "T_ROBOT"
CODE = "600123"  # 福莱：非连续连板但累计高度高的候选
INC = "600111"  # 大业：首波原龙头
PEERS = ("600201", "600202", "600203")
TREND = "600300"

DATES = pd.bdate_range(end=DATE, periods=24).strftime("%Y-%m-%d").tolist()

ZT_COUNTS = [2, 3, 6, 5, 4, 5, 6, 4, 3, 5, 4, 3, 5, 5]
MAX_BOARDS = [1, 2, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 5]
PERSISTENCE = [1, 1, 2, 2, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3]


def _bar(
    date: str,
    code: str,
    close: float,
    *,
    amount: float = 1e8,
    boards: int = 0,
    is_zt: bool = False,
    is_dt: bool = False,
    pct: float | None = None,
) -> dict:
    if pct is None:
        pct = 10.0 if is_zt else (-10.0 if is_dt else 0.0)
    return {
        "date": date,
        "code": code,
        "name": code,
        "close": close,
        "open": close,
        "high": close * 1.01,
        "low": close * 0.98,
        "preclose": close / (1 + pct / 100.0),
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": is_zt,
        "is_dt": is_dt,
        "is_broken": False,
        "is_one_word": False,
        "is_st": False,
        "theme": THEME,
        "industry": THEME,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "official_seal_amount": 0.0,
        "official_first_seal": "09:40:00",
        "official_broken_times": 0,
    }


def _hist(
    closes: list[float],
    *,
    code: str = CODE,
    boards: list[int] | None = None,
    zt_indexes: set[int] | None = None,
    dt_indexes: set[int] | None = None,
    amounts: list[float] | None = None,
) -> pd.DataFrame:
    zt_indexes = zt_indexes or set()
    dt_indexes = dt_indexes or set()
    boards = boards or [0] * len(closes)
    amounts = amounts or [1e8] * len(closes)
    days = DATES[-len(closes):]
    return pd.DataFrame(
        [
            _bar(
                day,
                code,
                close,
                amount=amounts[index],
                boards=int(boards[index]),
                is_zt=index in zt_indexes,
                is_dt=index in dt_indexes,
            )
            for index, (day, close) in enumerate(zip(days, closes))
        ]
    )


def _candidate_hist(dt_indexes: set[int] | None = None) -> pd.DataFrame:
    """福莱：首波 2 板后断板再连板，累计涨幅高，回调 3 日缩量抗跌。"""
    closes = [10.0] * 9 + [11.0, 12.1, 11.8, 12.98, 14.28, 13.7, 13.2, 12.9, 12.85]
    boards = [0] * 9 + [1, 2, 0, 1, 2, 0, 0, 0, 0]
    amounts = [1e8] * 9 + [1.5e8, 2e8, 1.2e8, 3e8, 5e8, 1.6e8, 1.3e8, 1.1e8, 1.2e8]
    return _hist(
        closes,
        boards=boards,
        zt_indexes={9, 10, 12, 13},
        dt_indexes=dt_indexes or set(),
        amounts=amounts,
    )


def _mild_peer_hist(code: str) -> pd.DataFrame:
    """成员回调回撤约 11.8%，候选抗跌差值转正。"""
    closes = [10.0] * 6 + [11.0, 11.8, 12.3, 12.6, 12.3, 12.2, 12.0, 10.85]
    return _hist(closes, code=code)


def _flat_peer_hist(code: str) -> pd.DataFrame:
    return _hist([10.0] * 14, code=code)


def _zt_peer_hist(code: str) -> pd.DataFrame:
    """旧库降级场景：成员当日涨停，尾部 4 日回撤约 8.3%。"""
    closes = [10.0] * 6 + [11.0, 11.8, 12.5, 13.2, 13.8, 12.5, 11.5, 12.65]
    return _hist(closes, code=code, zt_indexes={13})


def _incumbent_hist(closes: list[float]) -> pd.DataFrame:
    return _hist(closes, code=INC)


def _themes(zt_count: int = 5, max_board: int = 5) -> pd.DataFrame:
    return pd.DataFrame(
        [{"date": DATE, "theme": THEME, "theme_id": THEME_ID,
          "zt_count": zt_count, "max_board": max_board, "heat": 80.0}]
    )


def _strength() -> pd.DataFrame:
    days = DATES[-len(ZT_COUNTS):]
    return pd.DataFrame(
        [
            {
                "date": day,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "zt_count": zt,
                "max_board": board,
                "zt_20cm": 1 if index == 2 else 0,
                "persistence": persist,
                "cycle_leader_code": INC,
                "cycle_leader_peak_boards": board,
                "leader_reg_state": "",
                "zt_2": 0,
                "zt_3": 0,
                "zt_4plus": 0,
                "leader_code": INC,
            }
            for index, (day, zt, board, persist) in enumerate(
                zip(days, ZT_COUNTS, MAX_BOARDS, PERSISTENCE)
            )
        ]
    )


def _role(code: str = CODE, **overrides) -> dict:
    base = {
        "date": DATE,
        "theme_id": THEME_ID,
        "theme_name": THEME,
        "code": code,
        "role": "前排",
        "role_rank": 1,
        "cycle_start_date": DATES[-14],
        "theme_launch_date": DATES[-14],
        "cycle_peak_boards": 2,
        "incumbent_code": INC,
        "incumbent_peak_boards": 5,
        "height_exceeds_incumbent": False,
        "is_launch_leader": False,
        "appear_lag": 0,
    }
    base.update(overrides)
    return base


def _identity(labels: tuple[str, ...] = ("前排",), code: str = CODE) -> pd.DataFrame:
    return pd.DataFrame(
        [{"date": DATE, "code": code, "theme_name": THEME, "theme_id": THEME_ID,
          "identities": json.dumps(list(labels)), "trade_forbidden": False,
          "reg_state": ""}]
    )


def _regulation(code: str = INC, state: str = "重点监控") -> pd.DataFrame:
    return pd.DataFrame([{"date": DATE, "code": code, "reg_state": state}])


def _features(history: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for frame in history.values():
        record = frame.iloc[-1].to_dict()
        record["theme"] = THEME
        rows.append(record)
    return pd.DataFrame(rows)


def _ctx(
    history: dict[str, pd.DataFrame],
    *,
    roles: pd.DataFrame | None = None,
    identity: pd.DataFrame | None = None,
    regulation: pd.DataFrame | None = None,
    strength: pd.DataFrame | None = None,
    themes: pd.DataFrame | None = None,
) -> StrategyContext:
    kwargs = {} if strength is None else {"theme_strength_history": strength}
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": "启动"},
        regime={},
        themes=_themes() if themes is None else themes,
        features=_features(history),
        history=history,
        anchor_codes=set(),
        # 单测锁定代码默认口径，避免 server/config/strategies.yaml 的回测校准值影响边界用例
        config={"strategies": {}},
        theme_roles=pd.DataFrame() if roles is None else roles,
        identity=pd.DataFrame() if identity is None else identity,
        regulation=pd.DataFrame() if regulation is None else regulation,
        theme_end=pd.DataFrame(),
        **kwargs,
    )


def _base_history(peer_builder=_mild_peer_hist, **kwargs) -> dict[str, pd.DataFrame]:
    history = {CODE: _candidate_hist(**kwargs)}
    for peer in PEERS:
        history[peer] = peer_builder(peer)
    return history


def test_relay_when_incumbent_regulated():
    """福莱累计高度达原龙头 70%+，原龙头监管 → 龙头让位二波，S/A 且仓位 ≥0.85。"""
    history = _base_history()
    history[INC] = _incumbent_hist(
        [10.0, 10.0, 10.0, 10.0, 10.0, 10.5, 11.0, 11.6, 12.2, 13.0, 14.2, 15.2, 16.0, 13.9]
    )
    ctx = _ctx(
        history,
        roles=pd.DataFrame([_role()]),
        identity=_identity(),
        regulation=_regulation(),
        strength=_strength(),
    )

    setup = detect_dragon_reflux(ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME)

    assert setup is not None
    assert setup["mode"] == "龙头让位二波"
    assert setup["quality"] in ("S", "A")
    assert setup["size_mult"] >= 0.85
    assert setup["is_relay"] is True
    assert setup["incumbent_regulated"] is True
    assert setup["incumbent_code"] == INC
    assert setup["take_profit_mode"] == "trailing"
    assert setup["trigger_zt"] is False
    required = {
        "mode", "quality", "size_mult", "peak_board", "peak_idx", "pullback_days",
        "drawdown", "shrink", "pullback_low", "trigger_zt", "support", "ma10",
        "candidate_gain", "incumbent_gain", "first_wave_ratio", "incumbent_code",
        "incumbent_peak_boards", "incumbent_regulated", "height_exceeds_incumbent",
        "is_relay", "is_low_high_switch", "resilience", "incumbent_resilience",
        "peer_members", "peer_degraded", "rs_recent", "theme_health", "theme_tier",
        "launch", "take_profit_mode", "reasons",
    }
    assert required.issubset(setup)


def test_true_dragon_when_height_exceeds_incumbent():
    """候选累计涨幅反超原龙头 → 二波真龙。"""
    history = _base_history()
    history[INC] = _incumbent_hist(
        [10.0, 10.0, 10.0, 10.0, 10.0, 10.3, 10.6, 11.0, 11.4, 11.7, 12.0, 11.8, 11.5, 11.0]
    )
    ctx = _ctx(
        history,
        roles=pd.DataFrame([_role(height_exceeds_incumbent=True)]),
        identity=_identity(),
        strength=_strength(),
    )

    setup = detect_dragon_reflux(ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME)

    assert setup is not None
    assert setup["mode"] == "二波真龙"
    assert setup["quality"] in ("S", "A")
    assert setup["height_exceeds_incumbent"] is True
    assert setup["first_wave_ratio"] > 1.0


def test_reject_follower_with_deep_drawdown():
    """同题材成员几乎不回调，候选回撤明显落后 → 跟跌不抗跌，淘汰。"""
    history = _base_history(peer_builder=_flat_peer_hist)
    ctx = _ctx(
        history,
        roles=pd.DataFrame([_role()]),
        identity=_identity(labels=("前排",)),
        strength=_strength(),
    )

    setup = detect_dragon_reflux(ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME)

    assert setup is None


def test_reject_consecutive_limit_down_in_pullback():
    history = _base_history(**{"dt_indexes": {14, 15}})
    ctx = _ctx(
        history,
        roles=pd.DataFrame([_role()]),
        identity=_identity(),
        strength=_strength(),
    )

    setup = detect_dragon_reflux(ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME)

    assert setup is None


def test_reject_too_long_pullback():
    """回调 11 个交易日，超过 max_pullback_days=10。"""
    closes = [10.0] * 5 + [11.0, 12.1, 13.31] + [
        13.0, 12.9, 12.8, 12.7, 12.6, 12.5, 12.4, 12.3, 12.25, 12.2, 12.2
    ] + [12.2]
    boards = [0] * 5 + [1, 2, 3] + [0] * 12
    history = {
        CODE: _hist(closes, boards=boards, zt_indexes={5, 6, 7}),
    }
    for peer in PEERS:
        history[peer] = _mild_peer_hist(peer)
    ctx = _ctx(
        history,
        roles=pd.DataFrame([_role()]),
        identity=_identity(),
        strength=_strength(),
    )
    row = ctx.features[ctx.features["code"] == CODE].iloc[0]

    assert detect_dragon_reflux(ctx, row, CODE, THEME) is None


def test_reject_negative_feedback_from_trend_leader():
    """中军窗口内连续跌停 → 题材健康负反馈，禁止入选。"""
    history = _base_history()
    history[TREND] = _hist(
        [12.0] * 10 + [11.0, 10.5, 10.0, 9.5],
        code=TREND,
        dt_indexes={11, 12, 13},
    )
    roles = pd.DataFrame(
        [
            _role(),
            _role(TREND, role="趋势龙", role_rank=2, incumbent_code="", cycle_peak_boards=0),
        ]
    )
    ctx = _ctx(history, roles=roles, identity=_identity(), strength=_strength())
    row = ctx.features[ctx.features["code"] == CODE].iloc[0]

    assert ctx.theme_health(THEME, window=4)["negative_feedback"] is True
    assert detect_dragon_reflux(ctx, row, CODE, THEME) is None


def _history_without_incumbent(**kwargs) -> dict[str, pd.DataFrame]:
    history = _base_history(**kwargs)
    history.pop(INC, None)
    return history


def _strength_without_leader() -> pd.DataFrame:
    strength = _strength()
    strength["cycle_leader_code"] = ""
    strength["leader_code"] = ""
    return strength


def test_reject_follower_only_when_incumbent_missing():
    """高德红外/红豆股份类：仅跟风身份且原龙头缺失，直接拒绝。"""
    ctx = _ctx(
        _history_without_incumbent(),
        roles=pd.DataFrame(
            [_role(role="跟风", role_rank=1, incumbent_code="", incumbent_peak_boards=0)]
        ),
        identity=_identity(labels=("跟风",)),
        strength=_strength_without_leader(),
    )

    setup = detect_dragon_reflux(
        ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME
    )

    assert setup is None


def test_reject_follower_only_even_with_high_first_wave_ratio():
    """跟风-only 即使累计高度比很高也被拒绝，不再按高低切兜底。"""
    history = _base_history()
    history[INC] = _incumbent_hist([10.0] * 10 + [10.2, 10.4, 10.3, 10.1])
    ctx = _ctx(
        history,
        roles=pd.DataFrame(
            [_role(role="跟风/补涨", role_rank=1, incumbent_peak_boards=5)]
        ),
        identity=_identity(labels=("跟风", "补涨")),
        strength=_strength(),
    )

    setup = detect_dragon_reflux(
        ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME
    )

    assert setup is None


def test_current_cycle_core_passes_on_valid_structure_day():
    """题材龙 role_rank<=3 属于当前周期核心，结构日可通过。"""
    history = _base_history()
    history[INC] = _incumbent_hist(
        [10.0] * 5 + [10.5, 11.0, 11.6, 12.2, 13.0, 14.2, 15.2, 16.0, 13.9]
    )
    ctx = _ctx(
        history,
        roles=pd.DataFrame([_role(role="题材龙", role_rank=3)]),
        identity=_identity(labels=("题材龙",)),
        strength=_strength(),
    )

    setup = detect_dragon_reflux(
        ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME
    )

    assert setup is not None
    assert setup["setup_family"] == "龙头二波"
    assert setup["quality"] in ("S", "A", "B")
    assert setup["take_profit_mode"] == "trailing"
    assert setup["first_wave_ratio"] > 0


def test_missing_incumbent_no_longer_defaults_to_full_first_wave_ratio():
    """原龙头缺失时 ratio 用 0.0，不再伪装成 100%。"""
    ctx = _ctx(
        _history_without_incumbent(),
        roles=pd.DataFrame(
            [_role(role="前排", role_rank=2, incumbent_code="", incumbent_peak_boards=0)]
        ),
        identity=_identity(labels=("前排",)),
        strength=_strength_without_leader(),
    )

    setup = detect_dragon_reflux(
        ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME
    )

    assert setup is not None
    assert setup["first_wave_ratio"] == 0.0
    assert setup["incumbent_gain"] == 0.0
    assert setup["is_relay"] is False


def test_missing_incumbent_rejects_core_without_rank_or_peak():
    """原龙头缺失且 role_rank>2、未达题材周期最高板，不再默认放行。"""
    ctx = _ctx(
        _history_without_incumbent(),
        roles=pd.DataFrame(
            [
                _role(
                    role="前排", role_rank=4, cycle_peak_boards=2,
                    incumbent_code="", incumbent_peak_boards=0,
                ),
                _role(
                    PEERS[0], role="总龙", role_rank=1, cycle_peak_boards=5,
                    incumbent_code="", incumbent_peak_boards=0,
                ),
            ]
        ),
        identity=_identity(labels=("前排",)),
        strength=_strength_without_leader(),
    )

    setup = detect_dragon_reflux(
        ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME
    )

    assert setup is None


def test_old_db_without_strength_history_falls_back_to_daily_strength_row():
    """旧库无 theme_strength_history 时，用当日强度行兜底启动判定与涨停家数门槛。"""
    history = _base_history(peer_builder=_zt_peer_hist)
    ctx = _ctx(
        history,
        themes=_themes(zt_count=6, max_board=4),
        roles=pd.DataFrame([_role(incumbent_code="", incumbent_peak_boards=0)]),
        identity=_identity(),
    )
    assert ctx.theme_strength_history.empty
    assert ctx.theme_strength_row(THEME) == {}

    setup = detect_dragon_reflux(ctx, ctx.features[ctx.features["code"] == CODE].iloc[0], CODE, THEME)

    assert setup is not None
    assert setup["mode"] == "龙头二波·分歧回流"
    assert setup["quality"] in ("S", "A", "B")
    assert setup["peer_members"] >= 3
    assert setup["incumbent_code"] == ""
