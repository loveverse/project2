"""板块内角色引擎与总龙/板块龙双轨测试（不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.theme_roles import (
    DRAGON_COLS,
    LEADER_STATE_ACKNOWLEDGED,
    LEADER_STATE_CANDIDATE,
    LEADER_STATE_CONFIRMED,
    ROLE_ANCHOR,
    ROLE_CATCHUP,
    ROLE_COLS,
    ROLE_FOLLOWER,
    ROLE_FRONT,
    ROLE_MID,
    ROLE_PIONEER,
    ROLE_SUPPLEMENT,
    ROLE_THEME,
    ROLE_THEME_EMOTION,
    ROLE_TREND,
    assign_roles,
    rebuild_theme_roles,
    score_dragon,
    select_dragons,
)

DATES = pd.bdate_range(end="2024-06-28", periods=6).strftime("%Y-%m-%d").tolist()
D = DATES[-1]
THEME_ID = "BK1128"
THEME_NAME = "光模块"


# ---------------------------------------------------------------------------
# 主测试夹具：一个题材 6 只股票
# ---------------------------------------------------------------------------
def _feature(
    date: str,
    code: str,
    name: str,
    boards: int,
    *,
    is_zt: bool = True,
    pct_chg: float = 10.0,
    amount: float = 1e8,
    turnover: float = 2.0,
) -> dict:
    return {
        "date": date, "code": code, "name": name, "close": 10.0,
        "open": 10.0, "high": 10.0, "low": 9.9,
        "amount": amount, "pct_chg": pct_chg, "boards": boards,
        "is_zt": is_zt, "is_broken": False, "turnover": turnover,
    }


def _reason(
    date: str,
    code: str,
    *,
    seal_amount: float = 0.0,
    float_market_cap: float = 0.0,
    first_seal_time: str = "",
) -> dict:
    return {
        "date": date, "code": code, "seal_amount": seal_amount,
        "first_seal_time": first_seal_time, "open_count": 0,
        "float_market_cap": float_market_cap,
    }


def _membership(
    date: str, core: list[str], extended: list[str], theme_id: str = THEME_ID
) -> list[dict]:
    rows = [
        {
            "date": date, "code": code, "theme_id": theme_id, "theme_name": THEME_NAME,
            "membership_type": "core", "confirmed": True,
        }
        for code in core
    ]
    rows += [
        {
            "date": date, "code": code, "theme_id": theme_id, "theme_name": THEME_NAME,
            "membership_type": "extended", "confirmed": False,
        }
        for code in extended
    ]
    return rows


def _strength(
    date: str, *, zt_count: int = 4, max_board: int = 3, persistence: int = 3,
    theme_id: str = THEME_ID,
) -> dict:
    return {
        "date": date, "theme_id": theme_id, "theme_name": THEME_NAME,
        "leader_code": "600001", "leader_boards": max_board, "zt_count": zt_count,
        "max_board": max_board, "persistence": persistence, "leader_seal": 3e8,
        "leader_broken": False, "confidence": "exact",
    }


def _mainline(date: str, tier: str = "主线", theme_id: str = THEME_ID) -> dict:
    return {"date": date, "theme_id": theme_id, "tier": tier}


def _features() -> pd.DataFrame:
    return pd.DataFrame(
        [
            _feature(D, "600001", "甲", 3, amount=3e8),
            _feature(D, "600002", "乙", 3, amount=2.5e8),
            _feature(D, "600003", "丙", 1, amount=1e8, turnover=3.0),
            _feature(D, "600004", "丁", 0, is_zt=False, pct_chg=5.0, amount=5e8, turnover=3.0),
            _feature(D, "600005", "戊", 1, amount=0.8e8),
            _feature(D, "600006", "己", 0, is_zt=False, pct_chg=2.0, amount=1e8),
        ]
    )


def _reasons() -> pd.DataFrame:
    return pd.DataFrame(
        [
            _reason(D, "600001", seal_amount=3e8, float_market_cap=4e9, first_seal_time="10:00:00"),
            _reason(D, "600002", seal_amount=2e8, float_market_cap=4e9, first_seal_time="10:20:00"),
            _reason(D, "600003", seal_amount=1e8, float_market_cap=1e9, first_seal_time="09:20:00"),
            _reason(D, "600005", seal_amount=0.5e8, float_market_cap=2e9, first_seal_time="14:00:00"),
        ]
    )


def _memberships() -> pd.DataFrame:
    return pd.DataFrame(
        _membership(
            D,
            core=["600001", "600002", "600003", "600005"],
            extended=["600004", "600006"],
        )
    )


def _history() -> pd.DataFrame:
    """600001 五日涨 30%，其余持平，用于补涨落后判定。"""
    rows = []
    closes = {
        "600001": [10.0, 10.8, 11.5, 11.9, 12.5, 13.0],
        "600002": [10.0] * 6,
        "600003": [10.0] * 6,
        "600004": [10.0] * 6,
        "600005": [10.0] * 6,
        "600006": [10.0] * 6,
    }
    for code, values in closes.items():
        for date, close in zip(DATES, values):
            rows.append({"date": date, "code": code, "close": close})
    return pd.DataFrame(rows)


def _roles() -> pd.DataFrame:
    return assign_roles(
        _features(),
        _memberships(),
        _reasons(),
        pd.DataFrame([_strength(D)]),
        pd.DataFrame([_mainline(D)]),
        history=_history(),
    )


def _role_map(roles: pd.DataFrame) -> dict[str, str]:
    return {str(row.code): str(row.role) for row in roles.itertuples(index=False)}


# ---------------------------------------------------------------------------
# 角色
# ---------------------------------------------------------------------------
def test_assigns_five_roles_once_per_stock():
    roles = _roles()
    assert list(roles.columns) == ROLE_COLS
    assert not roles.duplicated(["date", "theme_id", "code"]).any()
    assert set(roles["role"]) == {
        ROLE_PIONEER, ROLE_FRONT, ROLE_MID, ROLE_FOLLOWER, ROLE_CATCHUP,
    }

    mapping = _role_map(roles)
    assert mapping["600003"] == ROLE_PIONEER  # 09:20 首封最早（周期先锋）
    assert mapping["600001"] == ROLE_FRONT  # 3 板且封单/流通市值更高（空间龙）
    assert mapping["600002"] == ROLE_MID  # core 内成交额分位 ≥70% 的大容量核心
    assert mapping["600005"] == ROLE_FOLLOWER  # 板高 1 < 题材最高板 3
    assert mapping["600004"] == ROLE_CATCHUP  # 低位扩散成员，5 日涨幅落后前排
    assert mapping["600006"] == ROLE_CATCHUP

    # 中军不再接受 extended/confirmed=false 的扩散成员
    assert mapping.get("600004") != ROLE_MID

    for rec in roles.itertuples(index=False):
        metrics = json.loads(rec.metrics_json)
        for key in ("boards", "seal_amount", "first_seal_time", "ret5", "reason"):
            assert key in metrics
        assert metrics["reason"]
        assert rec.cycle_id.startswith(THEME_ID)
        assert rec.cycle_start_date
    assert not roles["proxy"].any()


def test_retreat_tier_has_no_catch_up():
    roles = assign_roles(
        _features(),
        _memberships(),
        _reasons(),
        pd.DataFrame([_strength(D)]),
        pd.DataFrame([_mainline(D, tier="退潮")]),
        history=_history(),
    )
    assert not (roles["role"] == ROLE_CATCHUP).any()
    assert set(roles["role"]) == {ROLE_PIONEER, ROLE_FRONT, ROLE_MID, ROLE_FOLLOWER}


def test_proxy_pioneer_when_first_seal_missing():
    dates = [DATES[-3], DATES[-2], DATES[-1]]
    features = pd.DataFrame(
        [
            _feature(dates[0], "600301", "甲", 1),
            _feature(dates[0], "600302", "乙", 2),
            _feature(dates[1], "600301", "甲", 2),
            _feature(dates[1], "600302", "乙", 1),
            _feature(dates[2], "600301", "甲", 2),
            _feature(dates[2], "600303", "丙", 3),
        ]
    )
    membership = pd.DataFrame(
        _membership(dates[0], core=["600301", "600302"], extended=[])
        + _membership(dates[1], core=["600301", "600302"], extended=[])
        + _membership(dates[2], core=["600301", "600303"], extended=[])
    )
    reasons = pd.DataFrame(
        [
            _reason(d, code, seal_amount=1e8, float_market_cap=3e9)
            for d in dates
            for code in ("600301", "600302", "600303")
            if (d, code) in {
                (dates[0], "600301"), (dates[0], "600302"),
                (dates[1], "600301"), (dates[1], "600302"),
                (dates[2], "600301"), (dates[2], "600303"),
            }
        ]
    )
    strength = pd.DataFrame(
        [
            _strength(dates[0], zt_count=2, max_board=2, persistence=1),
            _strength(dates[1], zt_count=2, max_board=2, persistence=2),
            _strength(dates[2], zt_count=2, max_board=3, persistence=3),
        ]
    )

    roles = assign_roles(features, membership, reasons, strength, pd.DataFrame())
    day = roles[roles["date"] == dates[2]]
    pioneer = day[day["role"] == ROLE_PIONEER]
    assert len(pioneer) == 1
    assert pioneer.iloc[0]["code"] == "600302"  # 周期首板日最高板代理，周期内不变
    assert bool(pioneer.iloc[0]["proxy"]) is True
    assert pioneer.iloc[0]["cycle_start_date"] == dates[0]

    front = day[day["role"] == ROLE_FRONT]
    assert len(front) == 1
    assert front.iloc[0]["code"] == "600303"
    assert front.iloc[0]["role_event"] == "晋级/切换"

    # 三天的 cycle_id 一致
    assert set(roles["cycle_id"]) == {f"{THEME_ID}@{dates[0]}"}


def test_space_dragon_and_pioneer_merge_when_same_stock():
    dates = [DATES[-2], DATES[-1]]
    features = pd.DataFrame(
        [
            _feature(dates[0], "600401", "甲", 2),
            _feature(dates[1], "600401", "甲", 3),
            _feature(dates[1], "600402", "乙", 1),
        ]
    )
    membership = pd.DataFrame(
        _membership(dates[0], core=["600401"], extended=[])
        + _membership(dates[1], core=["600401", "600402"], extended=[])
    )
    reasons = pd.DataFrame(
        [
            _reason(dates[0], "600401", seal_amount=1e8, float_market_cap=3e9),
            _reason(dates[1], "600401", seal_amount=2e8, float_market_cap=3e9),
            _reason(dates[1], "600402", seal_amount=0.5e8, float_market_cap=1e9),
        ]
    )
    strength = pd.DataFrame(
        [
            _strength(dates[0], zt_count=1, max_board=2, persistence=1),
            _strength(dates[1], zt_count=2, max_board=3, persistence=2),
        ]
    )

    roles = assign_roles(features, membership, reasons, strength, pd.DataFrame())
    day = roles[roles["date"] == dates[1]]
    assert day[day["role"] == ROLE_PIONEER].empty
    front = day[day["role"] == ROLE_FRONT].iloc[0]
    assert front["code"] == "600401"
    assert "先锋" in front["role_event"]


# ---------------------------------------------------------------------------
# 双龙
# ---------------------------------------------------------------------------
def test_focus_list_total_and_sector_dragon_deduped():
    roles = _roles()
    strength = pd.DataFrame([_strength(D)])
    mainline = pd.DataFrame([_mainline(D)])

    dragons = select_dragons(roles, strength, _features(), mainline)
    assert list(dragons.columns) == DRAGON_COLS
    assert len(dragons) == 2
    assert not dragons["code"].duplicated().any()
    assert set(dragons["dragon_type"]) == {"总龙", "补涨龙"}
    assert dragons.iloc[0]["dragon_type"] == "总龙"
    assert dragons.iloc[0]["code"] == "600001"  # 3 板空间龙，同时是总龙
    assert dragons.iloc[1]["code"] == "600004"  # 主线内补涨排名第一
    relation = json.loads(dragons.iloc[0]["relation_json"])
    assert relation["total"] == "600001"
    assert relation["sector"] == "600001"
    assert relation["catchup"] == "600004"
    assert all(row.startswith(f"{THEME_ID}@") for row in dragons["cycle_id"])

    # 同一只时不重复：只剩 600003 涨停，总龙与板块龙重合
    only_pioneer = _features()[_features()["code"] == "600003"]
    deduped = select_dragons(roles, strength, only_pioneer, mainline)
    assert len(deduped) == 1
    assert deduped.iloc[0]["code"] == "600003"
    assert deduped.iloc[0]["dragon_type"] == "总龙"


def test_total_dragon_excludes_retreat_and_thin_theme():
    roles = _roles()
    retreat = select_dragons(
        roles, pd.DataFrame([_strength(D)]), _features(),
        pd.DataFrame([_mainline(D, tier="退潮")]),
    )
    # 退潮题材不能出任总龙；但主线题材列表为空，因此整日无聚焦
    assert retreat.empty

    thin = select_dragons(
        roles, pd.DataFrame([_strength(D, zt_count=2)]), _features(),
        pd.DataFrame([_mainline(D)]),
    )
    # 题材涨停 <3 家，不作总龙候选；板块龙仍可从主线题材内选出
    assert not (thin["dragon_type"] == "总龙").any()
    assert set(thin["dragon_type"]) == {"板块龙", "补涨龙"}


def test_no_mainline_only_total_dragon():
    dragons = select_dragons(
        _roles(), pd.DataFrame([_strength(D)]), _features(), pd.DataFrame()
    )
    assert len(dragons) == 1
    assert dragons.iloc[0]["dragon_type"] == "总龙"
    assert dragons.iloc[0]["code"] == "600001"


# ---------------------------------------------------------------------------
# 总龙四要素打分
# ---------------------------------------------------------------------------
def _score_candidate(**overrides) -> dict:
    base = {
        "boards": 4, "pct_chg": 10.0, "is_zt": True, "close": 10.0, "open": 10.0,
        "high": 10.0, "low": 9.0, "open_count": 0,
    }
    base.update(overrides)
    return base


def _score(candidate: dict | None = None, **overrides):
    params = {
        "market_max_board": 4, "zt_count": 3, "prev_zt_count": 3,
        "sector_pct_median": 0.0, "stock_ret5": 0.0, "sector_ret5": 0.0,
        "divergence": False, "persistence": 0, "tier": "", "ended": False,
        "drag_boards": 0,
    }
    params.update(overrides)
    return score_dragon(candidate or _score_candidate(), **params)


def test_score_dragon_board_and_relative_strength_buckets():
    _, parts = _score(candidate=_score_candidate(boards=4))
    assert parts["boards"] == 25.0
    _, parts = _score(candidate=_score_candidate(boards=2), market_max_board=4)
    assert parts["boards"] == 12.5

    for stock_ret5, expected in (
        (0.10, 25.0), (0.07, 20.0), (0.03, 12.0), (0.01, 6.0), (-0.01, 0.0),
    ):
        _, parts = _score(stock_ret5=stock_ret5)
        assert parts["rs"] == expected

    # 分歧日个股收红/上板 → 直接满分
    _, parts = _score(
        candidate=_score_candidate(pct_chg=1.0, is_zt=False),
        stock_ret5=-0.3, divergence=True, sector_pct_median=2.0,
    )
    assert parts["rs"] == 25.0


def test_score_dragon_drive_defense_and_support():
    for zt_count, expected in ((3, 10.0), (4, 15.0), (5, 20.0)):
        _, parts = _score(zt_count=zt_count)
        assert parts["drive"] == expected
    _, parts = _score(zt_count=3, drag_boards=2)
    assert parts["drive"] == 15.0
    _, parts = _score(zt_count=5, drag_boards=3)
    assert parts["drive"] == 20.0

    defense_cases = (
        (1.0, 0.5, 15.0), (0.0, 1.0, 10.0), (-3.0, 0.0, 5.0), (-6.0, 0.0, 0.0),
    )
    for pct_chg, median, expected in defense_cases:
        _, parts = _score(
            candidate=_score_candidate(pct_chg=pct_chg, is_zt=False),
            divergence=True, sector_pct_median=median,
        )
        assert parts["defense"] == expected
    _, parts = _score(divergence=False)
    assert parts["defense"] == 8.0

    # 承接日线代理：收盘位置 1.0 + 下影线 0% + 未炸板 = 8，无分钟数据折算 4
    _, parts = _score()
    assert parts["support"] == 12.0
    assert parts["confidence"] == "low"

    # 收盘位置 0.7 → 4，下影线 7.2% 不计，未炸板 2 → 6，折算 3
    _, parts = _score(candidate=_score_candidate(close=9.7))
    assert parts["support"] == 9.0

    # 有分钟数据：最大回撤 2%、VWAP 上方 70% → 3+2，confidence=normal
    _, parts = _score(
        candidate=_score_candidate(minute_drawdown=2.0, vwap_above_ratio=70.0)
    )
    assert parts["support"] == 13.0
    assert parts["confidence"] == "normal"
    _, parts = _score(
        candidate=_score_candidate(minute_drawdown=5.0, vwap_above_ratio=0.7)
    )
    assert parts["support"] == 10.0
    assert parts["confidence"] == "normal"


def test_score_dragon_bonus_and_total_cap():
    _, parts = _score(persistence=5)
    assert parts["bonus"] == 3.0
    _, parts = _score(persistence=8)
    assert parts["bonus"] == 6.0
    _, parts = _score(persistence=8, ended=True)
    assert parts["bonus"] == 0.0
    _, parts = _score(tier="主线")
    assert parts["bonus"] == 3.0
    _, parts = _score(tier="确认")
    assert parts["bonus"] == 2.0

    cap_candidate = _score_candidate(
        boards=10, low=9.9, open=9.95, minute_drawdown=1.0, vwap_above_ratio=0.8,
        stock_ret5=0.5,
    )
    total, parts = _score(
        candidate=cap_candidate, market_max_board=10, zt_count=5, drag_boards=3,
        divergence=True, sector_pct_median=0.0, persistence=8, tier="主线",
    )
    assert parts["support"] == 15.0
    assert total == 100.0


def test_only_strong_without_followers_is_not_total_dragon():
    features = pd.DataFrame([_feature(D, "600001", "甲", 5)])
    dragons = select_dragons(
        pd.DataFrame(),
        pd.DataFrame([_strength(D, zt_count=2, max_board=5)]),
        features,
        pd.DataFrame([_mainline(D)]),
    )
    assert not (dragons["dragon_type"] == "总龙").any()


def test_dragon_state_machine_confirmed_then_acknowledged():
    dates = DATES[-3:]
    closes = [10.0, 11.0, 12.1]
    boards = [4, 5, 6]
    persistence = [1, 2, 5]
    features = []
    strength = []
    mainline = []
    for index, date in enumerate(dates):
        close = closes[index]
        features.append(
            {
                "date": date, "code": "600010", "name": "甲", "close": close,
                "open": close, "high": close, "low": close * 0.99,
                "amount": 1e8, "pct_chg": 10.0, "boards": boards[index],
                "is_zt": True, "is_broken": False, "turnover": 2.0,
            }
        )
        strength.append(
            {
                "date": date, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "leader_code": "600010", "leader_boards": boards[index],
                "zt_count": 5, "max_board": boards[index],
                "persistence": persistence[index], "leader_seal": 1e8,
                "leader_broken": False, "confidence": "exact",
            }
        )
        mainline.append(_mainline(date))

    dragons = select_dragons(
        pd.DataFrame(), pd.DataFrame(strength), pd.DataFrame(features),
        pd.DataFrame(mainline),
    )
    total = dragons[dragons["dragon_type"] == "总龙"].set_index("date")
    assert total.loc[dates[0], "leader_state"] == LEADER_STATE_CANDIDATE
    assert total.loc[dates[1], "leader_state"] == LEADER_STATE_CONFIRMED
    assert total.loc[dates[2], "leader_state"] == LEADER_STATE_ACKNOWLEDGED
    assert total.loc[dates[2], "score"] >= 70.0


def test_ended_theme_outputs_no_total_dragon():
    dates = DATES[-3:]
    closes = [10.0, 10.5, 11.0]
    boards = [1, 2, 3]
    features = []
    strength = []
    mainline = []
    for index, date in enumerate(dates):
        close = closes[index]
        features.append(
            {
                "date": date, "code": "600011", "name": "乙", "close": close,
                "open": close, "high": close, "low": close * 0.99,
                "amount": 1e8, "pct_chg": 10.0, "boards": boards[index],
                "is_zt": True, "is_broken": False, "turnover": 2.0,
            }
        )
        strength.append(
            {
                **_strength(date, zt_count=5, max_board=boards[index]),
                "leader_code": "600011",
            }
        )
        mainline.append(_mainline(date))

    ends = pd.DataFrame(
        [{
            "date": dates[1], "theme_id": THEME_ID, "end_date": dates[1],
            "exit_only_until": dates[2],
        }]
    )
    dragons = select_dragons(
        pd.DataFrame(), pd.DataFrame(strength), pd.DataFrame(features),
        pd.DataFrame(mainline), theme_ends=ends,
    )
    total_dates = set(
        dragons.loc[dragons["dragon_type"] == "总龙", "date"].tolist()
    )
    assert total_dates == {dates[0]}


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等
# ---------------------------------------------------------------------------
def _seed_role_db(db, dates: list[str]) -> None:
    features: list[dict] = []
    reasons: list[dict] = []
    membership: list[dict] = []
    strength: list[dict] = []
    mainline: list[dict] = []
    closes = {
        "600001": [10.0, 10.8, 11.5, 11.9, 12.5, 13.0],
        "600002": [10.0] * 6,
        "600003": [10.0] * 6,
        "600004": [10.0] * 6,
        "600005": [10.0] * 6,
        "600006": [10.0] * 6,
    }
    for index, date in enumerate(dates):
        features += [
            {**_feature(date, "600001", "甲", 3, amount=3e8), "close": closes["600001"][index]},
            {**_feature(date, "600002", "乙", 3, amount=2.5e8), "close": closes["600002"][index]},
            {**_feature(date, "600003", "丙", 1, amount=1e8, turnover=3.0),
             "close": closes["600003"][index]},
            {**_feature(date, "600004", "丁", 0, is_zt=False, pct_chg=5.0, amount=5e8,
                        turnover=3.0), "close": closes["600004"][index]},
            {**_feature(date, "600005", "戊", 1, amount=0.8e8), "close": closes["600005"][index]},
            {**_feature(date, "600006", "己", 0, is_zt=False, pct_chg=2.0, amount=1e8),
             "close": closes["600006"][index]},
        ]
        reasons += [
            _reason(date, "600001", seal_amount=3e8, float_market_cap=4e9,
                    first_seal_time="10:00:00"),
            _reason(date, "600002", seal_amount=2e8, float_market_cap=4e9,
                    first_seal_time="10:20:00"),
            _reason(date, "600003", seal_amount=1e8, float_market_cap=1e9,
                    first_seal_time="09:20:00"),
            _reason(date, "600005", seal_amount=0.5e8, float_market_cap=2e9,
                    first_seal_time="14:00:00"),
        ]
        membership += _membership(
            date,
            core=["600001", "600002", "600003", "600005"],
            extended=["600004", "600006"],
        )
        strength.append(_strength(date, persistence=index + 1))
        mainline.append(_mainline(date))

    for row in features:
        close = row["close"]
        if row["is_zt"]:
            row["open"], row["high"], row["low"] = close, close, close * 0.99
        else:
            row["open"], row["high"], row["low"] = close, close * 1.02, close * 0.98

    db.upsert(
        "stock_daily_features",
        pd.DataFrame(features),
        ["date", "code", "name", "close", "open", "high", "low", "amount", "pct_chg",
         "boards", "is_zt", "is_broken", "turnover"],
    )
    db.upsert(
        "stock_limit_reason",
        pd.DataFrame(reasons),
        ["date", "code", "seal_amount", "first_seal_time", "open_count", "float_market_cap"],
    )
    db.upsert(
        "theme_membership_daily",
        pd.DataFrame(membership),
        ["date", "code", "theme_id", "theme_name", "membership_type", "confirmed"],
    )
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame(strength),
        ["date", "theme_id", "theme_name", "leader_code", "leader_boards", "zt_count",
         "max_board", "persistence", "leader_seal", "leader_broken", "confidence"],
    )
    db.upsert(
        "theme_mainline_daily",
        pd.DataFrame(mainline),
        ["date", "theme_id", "tier"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])


def test_rebuild_theme_roles_idempotent(tmp_db):
    _seed_role_db(tmp_db, DATES)
    start, end = DATES[-2], DATES[-1]

    first = rebuild_theme_roles(tmp_db, start, end, warmup_days=10)
    count_first = tmp_db.count("theme_role_daily")
    second = rebuild_theme_roles(tmp_db, start, end, warmup_days=10)
    count_second = tmp_db.count("theme_role_daily")

    assert first == second
    assert count_first == count_second
    assert first["dates"] == 2
    assert first["roles"] == 10  # 前一日 4 个角色，最后一日 6 个（含 2 个补涨）
    # 新口径：启动期只有 seed（600001），没有补涨成员，不强行造补涨龙
    assert len(first["dragons"]) == 2  # 两个交易日各一只总龙
    stored_dragons = tmp_db.query(
        "SELECT dragon_type, COUNT(*) AS n FROM theme_dragon_daily GROUP BY 1 ORDER BY 1"
    )
    assert set(stored_dragons["dragon_type"]) == {"总龙"}
    scored = tmp_db.query(
        "SELECT score, leader_state, score_json FROM theme_dragon_daily "
        "WHERE dragon_type = '总龙'"
    )
    assert not scored.empty
    assert scored["score"].notna().all()
    assert all(json.loads(value)["confidence"] in ("low", "normal") for value in scored["score_json"])
    assert set(scored["leader_state"]).issubset({"候选", "确认", "公认总龙", "结束"})

    stored = tmp_db.query("SELECT DISTINCT date FROM theme_role_daily ORDER BY date")
    assert stored["date"].tolist() == [start, end]
    latest = tmp_db.query(
        "SELECT role, code FROM theme_role_daily WHERE date = ? ORDER BY role", (end,)
    )
    # 600003 是本周期 fresh 首板，被龙头结构覆盖为题材龙（原情绪先锋不再重复）
    assert set(latest["role"]) == {
        ROLE_THEME, ROLE_FRONT, ROLE_MID, ROLE_FOLLOWER, ROLE_CATCHUP,
    }


def test_rebuild_theme_roles_empty_features(tmp_db):
    result = rebuild_theme_roles(tmp_db, "2024-06-01", "2024-06-28", warmup_days=5)
    assert result == {"roles": 0, "dates": 0, "dragons": []}
    assert tmp_db.count("theme_role_daily") == 0


# ---------------------------------------------------------------------------
# 新口径：启动期定龙头 + 周期高度唯一
# ---------------------------------------------------------------------------
ROBOT_ID = "R_ROBOT"
ROBOT_NAME = "机器人"
ANCHOR_DATES = ["2026-10-26", "2026-10-30", "2026-11-06"]


def _leader_row(
    date: str,
    code: str,
    name: str,
    role: str,
    rank: int,
    *,
    peak: int,
    zt_count: int,
    appear: str,
    phase: str,
    supplement: bool = False,
) -> dict:
    return {
        "date": date, "theme_id": ROBOT_ID, "theme_name": ROBOT_NAME,
        "code": code, "name": name, "role": role, "role_rank": rank,
        "leader_mode": "双龙头", "appear_date": appear, "appear_phase": phase,
        "cycle_peak_boards": peak, "cycle_zt_count": zt_count,
        "cycle_dt_pre_reg": 0, "cycle_start_date": "2026-10-16",
        "cycle_id": f"{ROBOT_ID}@2026-10-16", "is_supplement": supplement,
        "height_exceeds_incumbent": False, "is_arbitrage": False,
        "reg_state": "正常", "is_black_room": False, "trade_forbidden": False,
        "anchor_health": "健康",
    }


def _anchor_leader_frame(dates: list[str]) -> pd.DataFrame:
    rows: list[dict] = []
    for date in dates:
        rows.append(
            _leader_row(
                date, "603278", "大业股份", ROLE_THEME_EMOTION, 1,
                peak=6, zt_count=6, appear="2026-10-16", phase="启动期",
            )
        )
        rows.append(
            _leader_row(
                date, "605488", "福莱新材", ROLE_TREND, 2,
                peak=2, zt_count=7, appear="2026-10-19", phase="启动期",
            )
        )
        rows.append(
            _leader_row(
                date, "002578", "闽发铝业", ROLE_SUPPLEMENT, 3,
                peak=5, zt_count=6, appear="2026-11-02", phase="延续期",
                supplement=True,
            )
        )
    return pd.DataFrame(rows)


def _anchor_stats_frame(dates: list[str], challenger_peak: int = 0) -> pd.DataFrame:
    rows: list[dict] = []
    for date in dates:
        for code, peak, launch in (
            ("603278", 6, True), ("605488", 2, False), ("002578", 5, False),
        ):
            rows.append(
                {
                    "date": date, "theme_id": ROBOT_ID, "code": code,
                    "theme_launch_date": "2026-10-16", "appear_date": "2026-10-16",
                    "appear_phase": "启动期", "cycle_peak_boards": peak,
                    "cycle_zt_count": peak, "cycle_dt_pre_reg": 0,
                    "is_launch_leader": launch, "is_supplement": code == "002578",
                    "height_exceeds_incumbent": False, "is_arbitrage": False,
                    "incumbent_code": "603278", "incumbent_peak_boards": 6,
                }
            )
        if challenger_peak:
            rows.append(
                {
                    "date": date, "theme_id": ROBOT_ID, "code": "002999",
                    "theme_launch_date": "2026-10-16", "appear_date": "2026-10-28",
                    "appear_phase": "延续期", "cycle_peak_boards": challenger_peak,
                    "cycle_zt_count": challenger_peak, "cycle_dt_pre_reg": 0,
                    "is_launch_leader": False, "is_supplement": False,
                    "height_exceeds_incumbent": True, "is_arbitrage": False,
                    "incumbent_code": "603278", "incumbent_peak_boards": 6,
                }
            )
    return pd.DataFrame(rows)


def _anchor_inputs(dates: list[str]):
    features: list[dict] = []
    for date in dates:
        features.append(
            _feature(date, "603278", "大业股份", 0, is_zt=False, pct_chg=-10.0)
        )
        features.append(
            _feature(date, "605488", "福莱新材", 0, is_zt=False, pct_chg=-0.7)
        )
        features.append(
            _feature(date, "002578", "闽发铝业", 5, is_zt=True)
        )
    strength = pd.DataFrame(
        [
            {
                "date": date, "theme_id": ROBOT_ID, "theme_name": ROBOT_NAME,
                "zt_count": 3, "max_board": 5, "leader_code": "603278",
                "leader_boards": 5, "persistence": 16, "leader_seal": 1e8,
                "leader_broken": False, "confidence": "exact",
            }
            for date in dates
        ]
    )
    mainline = pd.DataFrame(
        [{"date": date, "theme_id": ROBOT_ID, "tier": "观察"} for date in dates]
    )
    roles = _anchor_leader_frame(dates)
    return features, roles, strength, mainline


def test_select_dragons_unique_anchor_total():
    dates = ANCHOR_DATES
    features, roles, strength, mainline = _anchor_inputs(dates)
    leader = _anchor_leader_frame(dates)
    stats = _anchor_stats_frame(dates)

    dragons = select_dragons(
        roles, strength, pd.DataFrame(features), mainline,
        leader_structure=leader, cycle_stats=stats,
    )
    assert list(dragons.columns) == DRAGON_COLS
    total = dragons[dragons["dragon_type"] == "总龙"]
    assert total["date"].tolist() == dates
    assert set(total["code"]) == {"603278"}
    assert (total["boards"] == 0).all()
    assert set(total["cycle_peak_boards"]) == {6}
    assert set(total["leader_state"]) == {"锚定"}
    assert (total["appear_date"] == "2026-10-16").all()

    # 闽发只能补涨龙，永远不是总龙
    assert not (
        (dragons["dragon_type"] == "总龙") & (dragons["code"] == "002578")
    ).any()
    catchup = dragons[dragons["dragon_type"] == "补涨龙"]
    assert set(catchup["code"]) == {"002578"}

    relation = json.loads(total.iloc[0]["relation_json"])
    assert relation["total"] == "603278"
    assert relation["sector"] == "603278"
    assert relation["catchup"] == "002578"


def test_only_height_exceeding_challenger_replaces_total():
    dates = [ANCHOR_DATES[-1]]
    features, roles, strength, mainline = _anchor_inputs(dates)
    features.append(_feature(dates[0], "002999", "挑战者", 7, is_zt=True))
    leader = _anchor_leader_frame(dates)
    stats = _anchor_stats_frame(dates, challenger_peak=7)

    replaced = select_dragons(
        roles, strength, pd.DataFrame(features), mainline,
        leader_structure=leader, cycle_stats=stats,
    )
    total = replaced[replaced["dragon_type"] == "总龙"]
    assert total["code"].tolist() == ["002999"]

    # 冲高断板（7 板但当日未封）不接替
    features_break = [
        row for row in features if not (row["code"] == "002999" and row["is_zt"])
    ]
    features_break.append(
        _feature(dates[0], "002999", "挑战者", 7, is_zt=False, pct_chg=3.0)
    )
    broken = select_dragons(
        roles, strength, pd.DataFrame(features_break), mainline,
        leader_structure=leader, cycle_stats=stats,
    )
    assert broken[broken["dragon_type"] == "总龙"]["code"].tolist() == ["603278"]

    # 只有 5 板的延续期票不接替
    stats5 = _anchor_stats_frame(dates)
    stats5.loc[stats5["code"] == "002578", "height_exceeds_incumbent"] = False
    five = select_dragons(
        roles, strength, pd.DataFrame(features), mainline,
        leader_structure=leader, cycle_stats=stats5,
    )
    assert five[five["dragon_type"] == "总龙"]["code"].tolist() == ["603278"]
    assert ROLE_ANCHOR not in set(five["role"])
