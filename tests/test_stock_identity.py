"""多标签个股定位引擎测试（不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.stock_identity import (
    IDENTITY_ANOMALY,
    IDENTITY_CARD,
    IDENTITY_COLS,
    IDENTITY_COMPANION,
    IDENTITY_CROSS,
    IDENTITY_EARLY,
    IDENTITY_FOLLOWER,
    IDENTITY_EMOTION,
    IDENTITY_FRONT,
    IDENTITY_MID,
    IDENTITY_SUPPLEMENT,
    IDENTITY_THEME,
    IDENTITY_TOTAL,
    IDENTITY_TREND,
    assign_identities,
    rebuild_stock_identity,
)

DATES = pd.bdate_range(end="2024-06-28", periods=70).strftime("%Y-%m-%d").tolist()


def _feature(
    date: str,
    code: str,
    name: str,
    boards: int = 0,
    *,
    is_zt: bool = False,
    pct_chg: float = 0.0,
    is_one_word: bool = False,
    amount: float = 1e8,
) -> dict:
    close = 10.0
    return {
        "date": date, "code": code, "name": name, "close": close,
        "high": close, "low": close, "pct_chg": pct_chg, "amount": amount,
        "boards": boards, "is_zt": is_zt, "is_broken": False,
        "is_one_word": is_one_word, "turnover": 2.0,
    }


def _metrics(
    boards: int,
    *,
    seal_amount: float = 1e8,
    float_market_cap: float = 1e10,
    first_seal_time: str = "09:40:00",
) -> str:
    return json.dumps(
        {
            "boards": boards,
            "seal_amount": seal_amount,
            "first_seal_time": first_seal_time,
            "float_market_cap": float_market_cap,
        },
        ensure_ascii=False,
    )


def _role(
    date: str,
    theme_id: str,
    code: str,
    name: str,
    role: str,
    boards: int,
    *,
    seal_amount: float = 1e8,
    float_market_cap: float = 1e10,
    first_seal_time: str = "09:40:00",
    cycle_id: str = "",
) -> dict:
    return {
        "date": date, "theme_id": theme_id, "code": code, "name": name,
        "role": role, "role_rank": 1, "proxy": False,
        "metrics_json": _metrics(
            boards,
            seal_amount=seal_amount,
            float_market_cap=float_market_cap,
            first_seal_time=first_seal_time,
        ),
        "cycle_id": cycle_id,
        "cycle_start_date": cycle_id.split("@")[-1] if cycle_id else "",
        "role_event": "",
    }


def _strength(
    date: str, theme_id: str, theme_name: str, *, zt_count: int, max_board: int,
    leader_code: str = "", confidence: str = "exact",
) -> dict:
    return {
        "date": date, "theme_id": theme_id, "theme_name": theme_name,
        "zt_count": zt_count, "max_board": max_board, "persistence": 3,
        "leader_code": leader_code, "leader_boards": max_board,
        "leader_seal": 0.0, "leader_broken": False, "confidence": confidence,
    }


def _rows(result: pd.DataFrame) -> dict[tuple[str, str, str], pd.Series]:
    return {
        (row["date"], row["theme_id"], row["code"]): row
        for _, row in result.iterrows()
    }


# ---------------------------------------------------------------------------
# 多标签并存 + primary 优先级
# ---------------------------------------------------------------------------
def test_multi_identity_merge_and_primary_priority():
    theme_id, theme_name = "BK1", "光模块"
    features, roles, strengths = [], [], []
    for index, date in enumerate(DATES):
        for code, name in (("600001", "甲"), ("600002", "乙")):
            if code == "600001" and index >= 60:
                features.append(_feature(date, code, name, index - 59, is_zt=True, pct_chg=10.0))
            elif code == "600002" and index == 60:
                features.append(_feature(date, code, name, 1, is_zt=True, pct_chg=10.0))
            else:
                features.append(
                    _feature(
                        date, code, name, 0, is_zt=False,
                        pct_chg=-3.0 if index >= 62 else 0.0,
                    )
                )
        if index >= 60:
            roles.append(
                _role(
                    date, theme_id, "600001", "甲", "前排/空间龙", index - 59,
                    seal_amount=2e8, float_market_cap=4e9, first_seal_time="09:35:00",
                )
            )
        if index >= 62:
            roles.append(_role(date, theme_id, "600002", "乙", "中军/容量核心", 0))
        if index >= 58:
            # 题材启动前强度为 0，启动日后才是 4 家涨停
            strengths.append(
                _strength(
                    date, theme_id, theme_name,
                    zt_count=4 if index >= 62 else 0,
                    max_board=max(0, index - 59) if index >= 62 else 0,
                    leader_code="600001",
                )
            )

    dragons = pd.DataFrame(
        [{
            "date": DATES[63], "theme_id": theme_id, "theme_name": theme_name,
            "dragon_type": "总龙", "code": "600001", "name": "甲", "role": "前排/空间龙",
            "boards": 4, "first_seal_time": "09:35:00",
        }]
    )
    lifecycle = pd.DataFrame(
        [{
            "date": DATES[63], "code": "600001", "theme_id": theme_id,
            "state": "确认", "anomaly_headroom": 12.0,
        }]
    )

    result = assign_identities(
        pd.DataFrame(features), pd.DataFrame(roles), pd.DataFrame(strengths),
        pd.DataFrame(), dragons, lifecycle, None, DATES,
    )
    assert list(result.columns) == IDENTITY_COLS
    row = _rows(result)[(DATES[63], theme_id, "600001")]
    labels = json.loads(row["identities"])
    assert labels == [IDENTITY_TOTAL, IDENTITY_EARLY, IDENTITY_FRONT, IDENTITY_ANOMALY]
    assert row["primary_identity"] == IDENTITY_TOTAL
    assert bool(row["is_early"]) is True
    assert bool(row["is_anomaly_ok"]) is True
    assert row["leader_state"] == "确认"

    evidence = json.loads(row["evidence_json"])
    assert evidence[IDENTITY_EARLY]["lead_days"] == 2

    failed = _rows(result)[(DATES[63], theme_id, "600002")]
    assert IDENTITY_EARLY not in json.loads(failed["identities"])
    assert failed["primary_identity"] == IDENTITY_MID


def test_early_requires_stock_still_strong_on_theme_start():
    theme_id, theme_name = "BK2", "算力"
    features, roles, strengths = [], [], []
    for index, date in enumerate(DATES):
        if index >= 60:
            boards = index - 59
            features.append(_feature(date, "600011", "甲", boards, is_zt=True, pct_chg=10.0))
        else:
            features.append(_feature(date, "600011", "甲"))
        # 先于失败：首板日之后立刻断板，题材启动日收阴
        if index == 60:
            features.append(_feature(date, "600012", "乙", 1, is_zt=True, pct_chg=10.0))
        else:
            features.append(
                _feature(
                    date, "600012", "乙", 0, is_zt=False,
                    pct_chg=-4.0 if index >= 62 else 0.0,
                )
            )
        if index >= 62:
            roles.append(_role(date, theme_id, "600011", "甲", "前排/空间龙", index - 59))
            roles.append(_role(date, theme_id, "600012", "乙", "中军/容量核心", 0))
        if index >= 58:
            strengths.append(
                _strength(
                    date, theme_id, theme_name,
                    zt_count=4 if index >= 62 else 0,
                    max_board=index - 59 if index >= 62 else 0,
                )
            )

    result = assign_identities(
        pd.DataFrame(features), pd.DataFrame(roles), pd.DataFrame(strengths),
        pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), None, DATES,
    )
    rows = _rows(result)
    assert IDENTITY_EARLY in json.loads(rows[(DATES[63], theme_id, "600011")]["identities"])
    assert IDENTITY_EARLY not in json.loads(rows[(DATES[63], theme_id, "600012")]["identities"])


# ---------------------------------------------------------------------------
# 卡位
# ---------------------------------------------------------------------------
def _card_fixture(next_zt: bool) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    theme_id, theme_name = "BK3", "机器人"
    d, d1 = DATES[65], DATES[66]
    features, roles, strengths = [], [], []
    for index, date in enumerate(DATES):
        if index < 60:
            continue
        leader_zt = index <= 64
        features.append(
            _feature(
                date, "600020", "龙", 3 if leader_zt else 0,
                is_zt=leader_zt, pct_chg=10.0 if leader_zt else -5.0,
            )
        )
        candidate_zt = index >= 65 and (index == 65 or next_zt)
        features.append(
            _feature(
                date, "600021", "候", 1 if index == 65 else (2 if index == 66 else 0),
                is_zt=candidate_zt, pct_chg=10.0 if candidate_zt else 0.0,
            )
        )
        features.append(
            _feature(
                date, "600022", "跟", 1 if index == 65 else 0,
                is_zt=index == 65, pct_chg=10.0 if index == 65 else 0.0,
            )
        )
        roles.append(
            _role(
                date, theme_id, "600020", "龙", "前排/空间龙", 3,
                first_seal_time="09:35:00", seal_amount=3e8, float_market_cap=4e9,
            )
        )
        roles.append(
            _role(
                date, theme_id, "600021", "候", "中军/容量核心", 1,
                first_seal_time="09:40:00", seal_amount=1e8, float_market_cap=4e9,
            )
        )
        roles.append(
            _role(
                date, theme_id, "600022", "跟", "跟风", 1,
                first_seal_time="10:30:00", seal_amount=0.5e8, float_market_cap=4e9,
            )
        )
        zt_count = 2 if index == 65 else 3
        strengths.append(
            _strength(
                date, theme_id, theme_name,
                zt_count=zt_count, max_board=3, leader_code="600020",
            )
        )
    return pd.DataFrame(features), pd.DataFrame(roles), pd.DataFrame(strengths)


def test_card_confirmed_on_next_day_only():
    features, roles, strengths = _card_fixture(next_zt=True)
    result = assign_identities(
        features, roles, strengths, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), None, DATES
    )
    rows = _rows(result)
    theme_id = "BK3"
    assert IDENTITY_CARD not in json.loads(rows[(DATES[65], theme_id, "600021")]["identities"])
    confirmed = rows[(DATES[66], theme_id, "600021")]
    assert IDENTITY_CARD in json.loads(confirmed["identities"])
    evidence = json.loads(confirmed["evidence_json"])
    assert evidence[IDENTITY_CARD]["D"] == DATES[65]
    assert evidence[IDENTITY_CARD]["D1"] == DATES[66]


def test_card_fails_when_next_day_breaks():
    features, roles, strengths = _card_fixture(next_zt=False)
    result = assign_identities(
        features, roles, strengths, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), None, DATES
    )
    rows = _rows(result)
    assert IDENTITY_CARD not in json.loads(rows[(DATES[66], "BK3", "600021")]["identities"])


# ---------------------------------------------------------------------------
# 穿越龙
# ---------------------------------------------------------------------------
def test_cross_dragon_from_retreat_theme_to_new_theme():
    new_id, new_name = "BK_NEW", "新题材"
    old_id, old_name = "BK_OLD", "老题材"
    day = DATES[66]
    features = [
        _feature(DATES[65], "600030", "甲", 1, is_zt=True, pct_chg=10.0),
        _feature(day, "600030", "甲", 2, is_zt=True, pct_chg=10.0),
    ]
    roles = pd.DataFrame(
        [_role(day, new_id, "600030", "甲", "前排/空间龙", 2, first_seal_time="09:40:00")]
    )
    strength = pd.DataFrame(
        [
            _strength(DATES[65], old_id, old_name, zt_count=0, max_board=0),
            _strength(day, new_id, new_name, zt_count=3, max_board=2),
        ]
    )
    mainline = pd.DataFrame([{"date": DATES[65], "theme_id": old_id, "tier": "退潮"}])

    result = assign_identities(
        pd.DataFrame(features), roles, strength, mainline,
        pd.DataFrame(), pd.DataFrame(), None, DATES,
    )
    row = _rows(result)[(day, new_id, "600030")]
    assert IDENTITY_CROSS in json.loads(row["identities"])
    assert bool(row["is_cross"]) is True
    evidence = json.loads(row["evidence_json"])
    assert evidence[IDENTITY_CROSS]["from_theme"] == old_id
    assert evidence[IDENTITY_CROSS]["to_theme"] == new_id


# ---------------------------------------------------------------------------
# 伴生 vs 跟风
# ---------------------------------------------------------------------------
def test_companion_vs_follower():
    theme_id, theme_name = "BK4", "低空经济"
    features, roles, strengths = [], [], []
    for index, date in enumerate(DATES):
        if index < 58:
            continue
        leader_boards = min(index - 57, 4)
        companion_boards = min(max(index - 58, 0), 3)
        follower_boards = 1 if index == 63 else (2 if index == 64 else 0)
        for code, name, boards, seal in (
            ("600040", "龙", leader_boards, 1e8),
            ("600041", "伴", companion_boards, 5e7),
            ("600042", "跟", follower_boards, 2e7),
        ):
            is_zt = boards >= 1
            features.append(
                _feature(date, code, name, boards, is_zt=is_zt, pct_chg=10.0 if is_zt else 0.0)
            )
            roles.append(
                _role(
                    date, theme_id, code, name, "中军/容量核心", boards,
                    seal_amount=seal, float_market_cap=1e10,
                )
            )
        strengths.append(
            _strength(
                date, theme_id, theme_name,
                zt_count=3, max_board=4, leader_code="600040",
            )
        )

    result = assign_identities(
        pd.DataFrame(features), pd.DataFrame(roles), pd.DataFrame(strengths),
        pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), None, DATES,
    )
    rows = _rows(result)
    day = DATES[64]
    companion = json.loads(rows[(day, theme_id, "600041")]["identities"])
    follower = json.loads(rows[(day, theme_id, "600042")]["identities"])
    assert IDENTITY_COMPANION in companion
    assert IDENTITY_FOLLOWER not in companion
    assert IDENTITY_FOLLOWER in follower
    assert IDENTITY_COMPANION not in follower


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等
# ---------------------------------------------------------------------------
def _seed_identity_db(db, dates: list[str]) -> None:
    theme_id, theme_name = "BK1", "光模块"
    features, roles, strengths = [], [], []
    for index, date in enumerate(dates):
        for code, name, role in (
            ("600001", "甲", "前排/空间龙"),
            ("600002", "乙", "中军/容量核心"),
            ("600003", "丙", "跟风"),
        ):
            boards = 1 if code == "600003" else index % 3 + 1
            features.append(
                _feature(date, code, name, boards, is_zt=True, pct_chg=10.0)
            )
            roles.append(_role(date, theme_id, code, name, role, boards))
        strengths.append(
            _strength(
                date, theme_id, theme_name,
                zt_count=3, max_board=max(index % 3 + 1, 1), leader_code="600001",
            )
        )
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(features),
        [
            "date", "code", "name", "close", "high", "low", "pct_chg", "amount",
            "boards", "is_zt", "is_broken", "is_one_word", "turnover",
        ],
    )
    db.upsert(
        "theme_role_daily",
        pd.DataFrame(roles),
        [
            "date", "theme_id", "code", "name", "role", "role_rank", "proxy",
            "metrics_json", "cycle_id", "cycle_start_date", "role_event",
        ],
    )
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame(strengths),
        [
            "date", "theme_id", "theme_name", "zt_count", "max_board",
            "leader_code", "confidence",
        ],
    )
    db.upsert(
        "theme_dragon_daily",
        pd.DataFrame(
            [
                {
                    "date": date, "theme_id": theme_id, "theme_name": theme_name,
                    "dragon_type": "总龙", "code": "600001", "name": "甲",
                    "role": "前排/空间龙", "boards": 3, "first_seal_time": "09:35:00",
                }
                for date in dates
            ]
        ),
        [
            "date", "theme_id", "theme_name", "dragon_type", "code", "name",
            "role", "boards", "first_seal_time",
        ],
    )
    db.upsert(
        "leader_lifecycle_daily",
        pd.DataFrame(
            [
                {
                    "date": date, "code": "600001", "theme_id": theme_id,
                    "state": "确认", "anomaly_headroom": 10.0,
                }
                for date in dates
            ]
        ),
        ["date", "code", "theme_id", "state", "anomaly_headroom"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])


def test_rebuild_stock_identity_idempotent(tmp_db):
    dates = pd.bdate_range(end="2024-06-28", periods=10).strftime("%Y-%m-%d").tolist()
    _seed_identity_db(tmp_db, dates)
    start, end = dates[-3], dates[-1]

    first = rebuild_stock_identity(tmp_db, start, end, warmup_days=5)
    count_first = tmp_db.count("stock_identity_daily")
    second = rebuild_stock_identity(tmp_db, start, end, warmup_days=5)
    count_second = tmp_db.count("stock_identity_daily")

    assert first == second
    assert count_first == count_second
    assert first["rows"] > 0
    assert first["dates"] == 3
    stored = tmp_db.query(
        "SELECT DISTINCT date FROM stock_identity_daily ORDER BY date"
    )
    assert stored["date"].tolist() == [start, dates[-2], end]


def test_rebuild_stock_identity_empty_input(tmp_db):
    result = rebuild_stock_identity(tmp_db, "2024-06-01", "2024-06-28", warmup_days=5)
    assert result == {"rows": 0, "dates": 0}
    assert tmp_db.count("stock_identity_daily") == 0


# ---------------------------------------------------------------------------
# 龙头结构定位：总龙/题材龙/情绪龙/趋势龙/补涨龙
# ---------------------------------------------------------------------------
def test_dragon_structure_identities_and_regulation():
    theme_id, theme_name = "BK_ROBOT", "机器人"
    day = DATES[-1]
    features = pd.DataFrame(
        [
            _feature(day, "603278", "大业股份", 0, is_zt=False, pct_chg=-10.0),
            _feature(day, "605488", "福莱新材", 0, is_zt=False, pct_chg=-0.7),
            _feature(day, "002578", "闽发铝业", 5, is_zt=True, pct_chg=10.0),
        ]
    )
    roles = pd.DataFrame(
        [
            _role(day, theme_id, "603278", "大业股份", "锚定/监管", 0),
            _role(day, theme_id, "605488", "福莱新材", "趋势龙", 0),
            _role(day, theme_id, "002578", "闽发铝业", "补涨龙", 5),
        ]
    )
    roles["reg_state"] = ""
    roles["is_black_room"] = False
    roles["trade_forbidden"] = False
    roles["is_launch_leader"] = False
    roles["is_supplement"] = False
    roles["cycle_peak_boards"] = 0
    roles["cycle_dt_pre_reg"] = 0
    roles["is_arbitrage"] = False
    roles.loc[roles["code"] == "603278", "reg_state"] = "重点监控"
    roles.loc[roles["code"] == "603278", "is_black_room"] = True
    roles.loc[roles["code"] == "603278", "trade_forbidden"] = True
    roles.loc[roles["code"] == "603278", "is_launch_leader"] = True
    roles.loc[roles["code"] == "603278", "cycle_peak_boards"] = 6
    # 福莱新材只是 watch 预警，不构成小黑屋，不得因此被锚定
    roles.loc[roles["code"] == "605488", "reg_state"] = "异常波动"
    roles.loc[roles["code"] == "002578", "is_supplement"] = True
    strength = pd.DataFrame(
        [_strength(day, theme_id, theme_name, zt_count=3, max_board=5, leader_code="603278")]
    )
    dragons = pd.DataFrame(
        [
            {
                "date": day, "theme_id": theme_id, "theme_name": theme_name,
                "dragon_type": "总龙", "code": "603278", "name": "大业股份",
                "role": "题材龙/情绪龙", "boards": 0, "first_seal_time": "",
                "leader_state": "锚定/监管",
            },
            {
                "date": day, "theme_id": theme_id, "theme_name": theme_name,
                "dragon_type": "补涨龙", "code": "002578", "name": "闽发铝业",
                "role": "补涨龙", "boards": 5, "first_seal_time": "09:25:00",
                "leader_state": "",
            },
        ]
    )

    result = assign_identities(
        features, roles, strength, pd.DataFrame(), dragons, pd.DataFrame(), None, DATES
    )
    rows = _rows(result)
    total_labels = json.loads(rows[(day, theme_id, "603278")]["identities"])
    assert total_labels == [IDENTITY_TOTAL, IDENTITY_THEME, IDENTITY_EMOTION]
    assert IDENTITY_TREND not in total_labels
    assert rows[(day, theme_id, "603278")]["reg_state"] == "重点监控"
    assert bool(rows[(day, theme_id, "603278")]["trade_forbidden"]) is True

    catchup_labels = json.loads(rows[(day, theme_id, "002578")]["identities"])
    assert IDENTITY_SUPPLEMENT in catchup_labels
    assert IDENTITY_TOTAL not in catchup_labels
    assert IDENTITY_CROSS not in catchup_labels

    trend_labels = json.loads(rows[(day, theme_id, "605488")]["identities"])
    assert trend_labels == [IDENTITY_TREND]
    assert not bool(rows[(day, theme_id, "605488")]["is_black_room"])
    assert not bool(rows[(day, theme_id, "605488")]["trade_forbidden"])


def test_watch_warning_does_not_force_anchor_but_manual_event_does():
    """福莱新材仅 watch 预警 → 趋势龙；大业人工事件 → 监管锚定。"""
    from qd.features.regulation import compute_regulation

    theme_id, theme_name = "BK_REG", "监管验证"
    day = DATES[-1]

    # 605488：主板 3 次同向 + 10 日偏离 77%，只触发 watch
    watch_dates = DATES[-15:-5]
    watch_bars = pd.DataFrame(
        {
            "date": watch_dates,
            "close": 10.0 * (1 + pd.Series([11.0] * 7 + [0.0] * 3) / 100).cumprod(),
            "pct_chg": [11.0] * 7 + [0.0] * 3,
        }
    )
    watch_index = pd.DataFrame({"date": watch_dates, "pct_chg": 0.0})
    watch_out = compute_regulation(
        watch_bars, watch_index, code="605488", name="福莱新材", events=[]
    )
    watch_row = watch_out.iloc[-1]
    assert bool(watch_row["is_watch"])
    assert not bool(watch_row["is_black_room"])
    assert not bool(watch_row["trade_forbidden"])

    # 603278：人工确认 2026-10-26 ~ 2026-11-06 严重异常/重点监控
    event_dates = pd.bdate_range(end="2026-11-06", periods=12).strftime("%Y-%m-%d").tolist()
    event_bars = pd.DataFrame(
        {"date": event_dates, "close": 10.0, "pct_chg": [0.0] * len(event_dates)}
    )
    event_index = pd.DataFrame({"date": event_dates, "pct_chg": 0.0})
    events = [
        {
            "code": "603278",
            "start": "2026-10-26",
            "end": "2026-11-06",
            "reason": "绕异动失败，交易所重点监控（人工确认）",
        }
    ]
    manual_out = compute_regulation(
        event_bars, event_index, code="603278", name="大业股份", events=events
    )
    manual_row = manual_out.iloc[-1]
    assert manual_row["reg_state"] == "重点监控"
    assert bool(manual_row["is_black_room"])
    assert bool(manual_row["trade_forbidden"])
    assert manual_row["reg_source"] == "manual"

    features = pd.DataFrame(
        [
            _feature(day, "603278", "大业股份", 0),
            _feature(day, "605488", "福莱新材", 0),
        ]
    )
    roles = pd.DataFrame(
        [
            _role(day, theme_id, "603278", "大业股份", "锚定/监管", 0),
            _role(day, theme_id, "605488", "福莱新材", "趋势龙", 0),
        ]
    )
    roles["reg_state"] = ["重点监控", "异常波动"]
    roles["is_black_room"] = [True, False]
    roles["trade_forbidden"] = [True, False]
    roles["next_zt_severe"] = [False, True]
    roles["next_zt_reason"] = ["", "明日涨停后10日偏离 105.00 >= 100.00"]
    roles["is_launch_leader"] = [True, False]
    roles["cycle_peak_boards"] = [6, 0]
    roles["cycle_dt_pre_reg"] = 0
    roles["is_arbitrage"] = False
    strength = pd.DataFrame(
        [_strength(day, theme_id, theme_name, zt_count=3, max_board=6, leader_code="603278")]
    )
    dragons = pd.DataFrame(
        [
            {
                "date": day, "theme_id": theme_id, "theme_name": theme_name,
                "dragon_type": "总龙", "code": "603278", "name": "大业股份",
                "role": "锚定/监管", "boards": 0, "first_seal_time": "",
                "leader_state": "锚定/监管",
            }
        ]
    )
    result = assign_identities(
        features, roles, strength, pd.DataFrame(), dragons, pd.DataFrame(), None, DATES
    )
    rows = _rows(result)
    assert rows[(day, theme_id, "603278")]["trade_forbidden"] is True
    assert "锚定" in str(rows[(day, theme_id, "603278")]["leader_state"])
    trend = rows[(day, theme_id, "605488")]
    assert json.loads(trend["identities"]) == [IDENTITY_TREND]
    assert bool(trend["is_black_room"]) is False
    assert bool(trend["next_zt_severe"]) is True
    assert "10日偏离" in trend["next_zt_reason"]


def test_supplement_and_anchor_cannot_be_cross_dragon():
    new_id, new_name = "BK_NEW2", "新题材"
    old_id, old_name = "BK_OLD2", "老题材"
    day = DATES[66]
    for role, supplement in (("补涨龙", True), ("补涨", False), ("锚定/监管", False)):
        features = [
            _feature(DATES[65], "600031", "甲", 1, is_zt=True, pct_chg=10.0),
            _feature(day, "600031", "甲", 2, is_zt=True, pct_chg=10.0),
        ]
        roles = pd.DataFrame([_role(day, new_id, "600031", "甲", role, 2)])
        roles["is_supplement"] = supplement
        roles["is_launch_leader"] = role == "锚定/监管"
        strength = pd.DataFrame(
            [
                _strength(DATES[65], old_id, old_name, zt_count=0, max_board=0),
                _strength(day, new_id, new_name, zt_count=3, max_board=2),
            ]
        )
        mainline = pd.DataFrame(
            [{"date": DATES[65], "theme_id": old_id, "tier": "退潮"}]
        )
        result = assign_identities(
            pd.DataFrame(features), roles, strength, mainline,
            pd.DataFrame(), pd.DataFrame(), None, DATES,
        )
        labels = json.loads(_rows(result)[(day, new_id, "600031")]["identities"])
        assert IDENTITY_CROSS not in labels
