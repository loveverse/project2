"""概念级核心个股角色测试。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.features.core_roles import LEADER_ROLES, build_core_matrix
from qd.sync.intraday_sync import SNAPSHOT_COLS

DATES = ["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
LATEST = DATES[-1]
LAUNCH = DATES[-2]

FEATURE_COLS = [
    "date", "code", "name", "industry", "close", "boards", "pct_chg", "amount",
    "is_zt", "is_broken", "is_one_word", "zt_5d", "zt_10d", "seal_quality",
]
REASON_COLS = [
    "date", "code", "name", "reason_raw", "primary_theme_name", "float_market_cap",
    "first_seal_time", "seal_amount", "boards",
]


def _stock(code: str, name: str, boards: int = 1, close: float = 10.0,
           amount: float = 1e8, mv: float = 5e9, zt_5d: int = 1,
           first_seal: str = "10:30:00", first_zt: str = LATEST) -> tuple[list[dict], list[dict]]:
    features, reasons = [], []
    for day in DATES:
        features.append({
            "date": day, "code": code, "name": name, "industry": "机器人",
            "close": close,
            "boards": boards if day == LATEST else 0,
            "pct_chg": 10.0 if day == LATEST else 0.0,
            "amount": amount, "is_zt": day == LATEST,
            "is_broken": False, "is_one_word": False,
            "zt_5d": zt_5d, "zt_10d": zt_5d, "seal_quality": 0.8,
        })
        if day == LATEST:
            reasons.append({
                "date": day, "code": code, "name": name, "reason_raw": "机器人",
                "primary_theme_name": "机器人", "float_market_cap": mv,
                "first_seal_time": first_seal, "seal_amount": 1e7, "boards": boards,
            })
    # 额外标记首板日，用于先于/卡位
    for day in DATES:
        if day == first_zt:
            for row in features:
                if row["date"] == day:
                    row["is_zt"] = True
                    row["boards"] = max(1, row["boards"])
    return features, reasons


def _seed(db) -> None:
    features, reasons = [], []
    specs = [
        # code, name, boards, amount, mv, zt_5d, first_seal, first_zt
        ("600001", "总龙", 3, 2.0e8, 5e9, 2, "09:35:00", LATEST),
        ("600002", "板块龙", 2, 1.5e8, 5e9, 2, "09:40:00", LATEST),
        ("600003", "二波", 2, 1.2e8, 5e9, 2, "10:10:00", LATEST),
        ("600004", "卡位", 1, 1.0e8, 5e9, 1, "09:40:00", LAUNCH),
        ("600005", "中军", 1, 1.9e8, 10e9, 1, "10:30:00", LATEST),
        ("600006", "补涨", 1, 0.5e8, 4e9, 1, "10:40:00", LATEST),
        ("600007", "先于", 1, 0.6e8, 4e9, 1, "10:50:00", DATES[0]),
        ("600008", "跟风", 1, 0.4e8, 4e9, 1, "11:00:00", LATEST),
    ]
    for code, name, boards, amount, mv, zt_5d, first_seal, first_zt in specs:
        f, r = _stock(code, name, boards, amount=amount, mv=mv, zt_5d=zt_5d,
                      first_seal=first_seal, first_zt=first_zt)
        features.extend(f)
        reasons.extend(r)
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)
    # 启动日至少 3 家涨停，确保 launch_date 落在 LAUNCH
    launch_reasons = []
    for code, name in (("600001", "总龙"), ("600002", "板块龙"), ("600003", "二波")):
        db.execute(
            "UPDATE stock_daily_features SET is_zt = TRUE, boards = 1 WHERE date = ? AND code = ?",
            (LAUNCH, code),
        )
        launch_reasons.append({
            "date": LAUNCH, "code": code, "name": name, "reason_raw": "机器人",
            "primary_theme_name": "机器人", "float_market_cap": 5e9,
            "first_seal_time": "09:45:00", "seal_amount": 1e7, "boards": 1,
        })
    db.upsert("stock_limit_reason", pd.DataFrame(launch_reasons), REASON_COLS)
    # 为 ret5 准备差异化收盘价：总龙 50%，补涨 0%，跟风 45%
    closes = {
        "600001": [20, 22, 24, 26, 28, 30],
        "600006": [10, 10, 10, 10, 10, 10],
        "600008": [20, 25, 26, 27, 28, 29],
    }
    for code, values in closes.items():
        for day, value in zip(DATES, values):
            db.execute(
                "UPDATE stock_daily_features SET close = ? WHERE date = ? AND code = ?",
                (float(value), day, code),
            )


def test_roles(tmp_db):
    _seed(tmp_db)
    result = build_core_matrix(tmp_db, LATEST, "机器人")
    assert result["available"] is True
    assert result["launch_date"] == LAUNCH
    roles = {row["name"]: row["role"] for row in result["stocks"]}
    assert roles["总龙"] == "周期龙"
    assert roles["板块龙"] == "板块龙"
    assert roles["二波"] == "二波"
    assert roles["卡位"] == "卡位"
    assert roles["中军"] == "中军"
    assert roles["补涨"] == "补涨"
    assert roles["先于"] == "先于"
    assert roles["跟风"] == "跟风"
    leader = result["leader"]
    assert leader["name"] == "总龙"
    assert leader["role"] == "周期龙"
    assert result["cycle_launch_leader"]["code"] == "600001"
    assert result["cycle"]["cycle_members"]
    for row in result["stocks"]:
        for key in (
            "tags", "cycle_max_boards", "cycle_zt_days", "cycle_gain",
            "is_cycle_member", "stale",
        ):
            assert key in row


def test_highest_board_leads_cycle(tmp_db):
    features, reasons = [], []
    for code, name, boards in (("600010", "独苗", 2), ("600011", "跟风", 1)):
        f, r = _stock(code, name, boards=boards, amount=2e8, mv=5e9)
        features.extend(f)
        reasons.extend(r)
    tmp_db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    tmp_db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)
    result = build_core_matrix(tmp_db, LATEST, "机器人")
    row = result["stocks"][0]
    assert row["role"] == "周期龙"
    # 一阶段阶段龙与涨幅龙同为周期龙时，tags 全保留但 role 取最高优先级
    assert row["tags"] == ["周期龙", "阶段龙", "涨幅龙"]
    assert result["leader"]["code"] == "600010"


def test_missing_theme(tmp_db):
    result = build_core_matrix(tmp_db, LATEST, "不存在的题材")
    assert result["available"] is False
    assert result["data_note"]


def _seed_stage_two(db) -> str:
    """一阶段总龙 4 板，今日断板；二阶段补涨龙 3 板接棒。"""
    days = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"]
    plan = {
        "600101": ("总龙A", {0: 2, 1: 3, 2: 4}),
        "600102": ("补涨B", {3: 3}),
        "600103": ("跟风C", {0: 1, 1: 1, 2: 1, 3: 1}),
        "600104": ("跟风D", {0: 1, 1: 1, 2: 1, 3: 1}),
    }
    features, reasons = [], []
    for code, (name, boards_map) in plan.items():
        for index, day in enumerate(days):
            boards = boards_map.get(index, 0)
            is_zt = boards > 0
            features.append({
                "date": day, "code": code, "name": name, "industry": "机器人",
                "close": 10.0 + index * 0.1, "boards": boards,
                "pct_chg": 10.0 if is_zt else (-3.0 if code == "600101" and index == 3 else 0.0),
                "amount": 1e8 if is_zt else 5e7, "is_zt": is_zt,
                "is_broken": False, "is_one_word": False,
                "zt_5d": sum(1 for i, value in boards_map.items() if i <= index and value > 0),
                "zt_10d": sum(boards_map.values()), "seal_quality": 0.8,
            })
            if is_zt:
                reasons.append({
                    "date": day, "code": code, "name": name, "reason_raw": "机器人",
                    "primary_theme_name": "机器人", "float_market_cap": 5e9,
                    "first_seal_time": "11:00:00", "seal_amount": 1e7, "boards": boards,
                })
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)
    return days[-1]


def test_stage_two_pins_cycle_leader_and_marks_catch_up(tmp_db):
    latest = _seed_stage_two(tmp_db)
    result = build_core_matrix(tmp_db, latest, "机器人")
    assert result["available"] is True
    assert result["stage"] == 2
    assert result["stage_label"] == "二阶段"
    # 周期龙头断板仍固定第一
    assert result["stocks"][0]["name"] == "总龙A"
    roles = {row["name"]: row for row in result["stocks"]}
    assert roles["总龙A"]["role"] == "周期龙"
    assert roles["总龙A"]["tags"] == ["周期龙"]
    assert roles["总龙A"]["phase"] == "断板"
    # 二阶段接棒的高度股是阶段龙
    assert roles["补涨B"]["role"] == "阶段龙"
    assert roles["补涨B"]["tags"] == ["阶段龙"]
    # 当日涨幅第二的连板股（排除三龙）为补涨
    assert roles["跟风C"]["role"] == "补涨"


CYCLE_FEATURE_COLS = [
    "date", "code", "name", "industry", "close", "preclose", "pct_chg", "amount",
    "boards", "is_zt", "is_broken", "is_one_word", "is_dt", "zt_5d", "zt_10d",
    "seal_quality",
]
CYCLE_REASON_COLS = [
    "date", "code", "name", "reason_raw", "primary_theme_name", "float_market_cap",
    "first_seal_time", "seal_amount", "boards",
]


def _seed_days(db, days: list[tuple[str, dict[str, dict]]]) -> None:
    """按交易日灌入行情；未涨停个股同样写入收盘价，供涨幅龙计算。"""
    features, reasons = [], []
    for date, rows in days:
        for code, spec in rows.items():
            boards = int(spec.get("boards", 0))
            close = float(spec.get("close", 10.0))
            preclose = float(spec.get("preclose", close))
            features.append({
                "date": date, "code": code, "name": spec.get("name", code),
                "industry": "机器人", "close": close, "preclose": preclose,
                "pct_chg": round((close / preclose - 1) * 100, 4) if preclose else 0.0,
                "amount": float(spec.get("amount", 1e8)), "boards": boards,
                "is_zt": boards > 0, "is_broken": False, "is_one_word": False,
                "is_dt": False, "zt_5d": boards, "zt_10d": boards, "seal_quality": 0.8,
            })
            if boards > 0:
                reasons.append({
                    "date": date, "code": code, "name": spec.get("name", code),
                    "reason_raw": "机器人", "primary_theme_name": "机器人",
                    "float_market_cap": 5e9, "first_seal_time": spec.get("seal", ""),
                    "seal_amount": 1e7, "boards": boards,
                })
    db.upsert("stock_daily_features", pd.DataFrame(features), CYCLE_FEATURE_COLS)
    if reasons:
        db.upsert("stock_limit_reason", pd.DataFrame(reasons), CYCLE_REASON_COLS)


LEADER_DATES = [
    "2026-10-09", "2026-10-12", "2026-10-13",
    "2026-10-14", "2026-10-15", "2026-10-16",
]


def _leader_days(extra_today: int = 0) -> list[tuple[str, dict[str, dict]]]:
    """周期龙 A（启动首板）、阶段龙 B（今日接棒）、涨幅龙 C（区间涨幅最高）。"""
    base = {code: {"close": 10.0, "preclose": 10.0, "name": name} for code, name in (
        ("600201", "周期龙A"), ("600202", "阶段龙B"), ("600203", "涨幅龙C"),
        ("600204", "补涨D"), ("600205", "卡位E"),
    )}
    days = [(LEADER_DATES[0], base)]
    rows = {
        "600201": {"boards": 1, "close": 11.0, "preclose": 10.0, "seal": "09:30:00", "name": "周期龙A"},
        "600204": {"boards": 1, "close": 10.5, "preclose": 10.0, "seal": "09:35:00", "name": "补涨D"},
        "600205": {"boards": 1, "close": 10.5, "preclose": 10.0, "seal": "09:40:00", "name": "卡位E"},
        "600203": {"boards": 1, "close": 10.0, "preclose": 10.0, "seal": "09:45:00", "name": "涨幅龙C"},
    }
    days.append((LEADER_DATES[1], rows))
    days.append((LEADER_DATES[2], {
        "600201": {"boards": 2, "close": 12.1, "preclose": 11.0, "seal": "09:30:00", "name": "周期龙A"},
        "600204": {"boards": 1, "close": 10.8, "preclose": 10.5, "seal": "09:35:00", "name": "补涨D"},
        "600205": {"boards": 1, "close": 10.8, "preclose": 10.5, "seal": "09:40:00", "name": "卡位E"},
        "600203": {"boards": 0, "close": 12.0, "preclose": 10.0, "name": "涨幅龙C"},
    }))
    days.append((LEADER_DATES[3], {
        "600201": {"boards": 3, "close": 13.31, "preclose": 12.1, "seal": "09:30:00", "name": "周期龙A"},
        "600204": {"boards": 1, "close": 11.1, "preclose": 10.8, "seal": "09:35:00", "name": "补涨D"},
        "600205": {"boards": 1, "close": 11.1, "preclose": 10.8, "seal": "09:40:00", "name": "卡位E"},
        "600203": {"boards": 0, "close": 20.0, "preclose": 12.0, "name": "涨幅龙C"},
    }))
    days.append((LEADER_DATES[4], {
        "600201": {"boards": 4, "close": 14.64, "preclose": 13.31, "seal": "09:30:00", "name": "周期龙A"},
        "600204": {"boards": 1, "close": 11.4, "preclose": 11.1, "seal": "09:35:00", "name": "补涨D"},
        "600205": {"boards": 1, "close": 11.4, "preclose": 11.1, "seal": "09:40:00", "name": "卡位E"},
        "600203": {"boards": 0, "close": 30.0, "preclose": 20.0, "name": "涨幅龙C"},
    }))
    today = {
        "600201": {"boards": 0, "close": 13.0, "preclose": 14.64, "name": "周期龙A"},
        "600202": {"boards": 3, "close": 12.0, "preclose": 11.0, "seal": "09:31:00", "name": "阶段龙B"},
        "600204": {"boards": 1, "close": 11.7, "preclose": 11.4, "seal": "09:35:00", "name": "补涨D"},
        "600205": {"boards": 1, "close": 11.7, "preclose": 11.4, "seal": "09:40:00", "name": "卡位E"},
        "600203": {"boards": 0, "close": 50.0, "preclose": 30.0, "name": "涨幅龙C"},
    }
    for index in range(extra_today):
        code = f"61{index:04d}"
        today[code] = {
            "boards": 1, "close": 10.0, "preclose": 10.0,
            "seal": "10:00:00", "name": code,
        }
    days.append((LEADER_DATES[5], today))
    return days


def test_three_leaders_present_and_unique(tmp_db):
    _seed_days(tmp_db, _leader_days())
    result = build_core_matrix(tmp_db, LEADER_DATES[5], "机器人")
    assert result["available"] is True
    assert result["cycle_launch_leader"]["code"] == "600201"
    assert result["stage_leader"]["code"] == "600202"
    assert result["cycle_gain_leader"]["code"] == "600203"
    codes = [row["code"] for row in result["stocks"]]
    assert len(codes) == len(set(codes))
    by_code = {row["code"]: row for row in result["stocks"]}
    assert {"600201", "600202", "600203"} <= set(by_code)
    assert by_code["600201"]["role"] == "周期龙"
    assert by_code["600202"]["role"] == "阶段龙"
    assert by_code["600203"]["role"] == "涨幅龙"
    assert by_code["600201"]["tags"] == ["周期龙"]
    assert by_code["600202"]["tags"] == ["阶段龙"]
    assert by_code["600203"]["tags"] == ["涨幅龙"]
    for row in result["stocks"]:
        assert len(row["tags"]) == len(set(row["tags"]))
        assert row["role"] in LEADER_ROLES or row["role"] in (
            "板块龙", "补涨龙", "二波", "先于", "卡位", "中军", "补涨", "跟风", "前排", "观察",
        )
    # 周期龙/涨幅龙当日未涨停，但仍保留且板数归零
    assert by_code["600201"]["is_zt"] is False
    assert by_code["600201"]["boards"] == 0
    assert by_code["600201"]["cycle_max_boards"] == 4
    assert by_code["600203"]["is_zt"] is False
    assert by_code["600203"]["cycle_gain"] == 4.0
    # 周期成员明细由 theme_cycle 提供
    members = {item["code"]: item for item in result["cycle"]["cycle_members"]}
    assert members["600201"]["max_boards"] == 4
    assert members["600203"]["zt_days"] == 1


def test_non_zt_cycle_member_kept_with_zero_boards(tmp_db):
    _seed_days(tmp_db, _leader_days())
    result = build_core_matrix(tmp_db, LEADER_DATES[5], "机器人")
    by_code = {row["code"]: row for row in result["stocks"]}
    # 600201 只剩 4 板断板，仍作为周期成员保留
    row = by_code["600201"]
    assert row["is_zt"] is False
    assert row["boards"] == 0
    assert row["cycle_max_boards"] >= 2
    assert row["is_cycle_member"] is True


def test_member_quote_prefers_intraday_then_none(tmp_db):
    _seed_days(tmp_db, _leader_days())
    # 模拟收盘日线尚未落库：涨幅龙有当日盘中快照，周期龙无任何当日行情
    tmp_db.execute(
        "DELETE FROM stock_daily_features WHERE date = ? AND code IN ('600201', '600203')",
        (LEADER_DATES[5],),
    )
    tmp_db.upsert(
        "intraday_snapshots",
        pd.DataFrame([{
            "date": LEADER_DATES[5], "ts": f"{LEADER_DATES[5]} 15:00:00",
            "code": "600203", "name": "涨幅龙C", "price": 27.0015, "pct_chg": -9.995,
            "open": 30.0, "high": 30.0, "low": 27.0, "preclose": 30.0,
            "volume": 1e6, "amount": 2e8, "turnover": 1.0,
            "is_zt": False, "is_broken": False, "is_dt": True, "boards": 0,
            "theme": "机器人", "theme_code": "",
        }]),
        SNAPSHOT_COLS,
    )
    result = build_core_matrix(tmp_db, LEADER_DATES[5], "机器人")
    by_code = {row["code"]: row for row in result["stocks"]}

    intraday = by_code["600203"]
    assert result["cycle_gain_leader"]["code"] == "600203"
    assert intraday["pct_chg"] == pytest.approx(-9.995, abs=0.02)
    assert intraday["live"] is True
    assert intraday["stale"] is False
    assert intraday["data_source"] == "intraday"
    assert intraday["boards"] == 0
    assert intraday["is_zt"] is False

    missing = by_code["600201"]
    assert missing["pct_chg"] == 0.0
    assert missing["amount"] == 0.0
    assert missing["boards"] == 0
    assert missing["is_zt"] is False
    assert missing["stale"] is True
    assert missing["live"] is False
    assert missing["data_source"] == "none"
    assert missing["data_note"] == "今日无行情"
    # 静态字段仍回退最近一日特征
    assert missing["name"] == "周期龙A"
    assert missing["cycle_max_boards"] == 4


def test_truncates_to_thirty_keeping_leaders(tmp_db):
    _seed_days(tmp_db, _leader_days(extra_today=40))
    result = build_core_matrix(tmp_db, LEADER_DATES[5], "机器人")
    rows = result["stocks"]
    assert len(rows) == 30
    codes = [row["code"] for row in rows]
    assert len(codes) == len(set(codes))
    assert {"600201", "600202", "600203"} <= set(codes)


def test_fallback_has_no_cycle_or_leaders(tmp_db):
    features = [{
        "date": LATEST, "code": "600301", "name": "独立股", "industry": "半导体",
        "close": 11.0, "boards": 1, "pct_chg": 10.0, "amount": 1e8,
        "is_zt": True, "is_broken": False, "is_one_word": False,
        "zt_5d": 1, "zt_10d": 1, "seal_quality": 0.8,
    }]
    tmp_db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    result = build_core_matrix(tmp_db, LATEST, "其他概念")
    assert result["available"] is True
    assert result["cycle"] == {}
    assert result["cycle_launch_leader"] == {}
    assert result["stage_leader"] == {}
    assert result["cycle_gain_leader"] == {}
    assert result["cycle_stages"] == []
    assert result["leader"] is None
    assert len(result["stocks"]) == 1
    row = result["stocks"][0]
    assert row["tags"] == []
    assert row["is_cycle_member"] is False
    assert row["cycle_max_boards"] == 0
    assert row["role"] not in LEADER_ROLES


def test_dynamic_new_theme_matches_review_category(tmp_db):
    features = [
        {
            "date": LATEST, "code": "600401", "name": "观光A", "industry": "旅游",
            "close": 11.0, "boards": 1, "pct_chg": 10.0, "amount": 2e8,
            "is_zt": True, "is_broken": False, "is_one_word": False,
            "zt_5d": 1, "zt_10d": 1, "seal_quality": 0.8,
        },
        {
            "date": LATEST, "code": "600402", "name": "观光B", "industry": "旅游",
            "close": 22.0, "boards": 1, "pct_chg": 10.0, "amount": 3e8,
            "is_zt": True, "is_broken": False, "is_one_word": False,
            "zt_5d": 1, "zt_10d": 1, "seal_quality": 0.8,
        },
    ]
    reasons = [
        {
            "date": LATEST, "code": "600401", "name": "观光A", "reason_raw": "太空观光+卫星",
            "primary_theme_name": "商业旅游", "float_market_cap": 5e9,
            "first_seal_time": "09:40:00", "seal_amount": 1e7, "boards": 1,
        },
        {
            "date": LATEST, "code": "600402", "name": "观光B", "reason_raw": "太空观光+火箭",
            "primary_theme_name": "商业旅游", "float_market_cap": 5e9,
            "first_seal_time": "09:45:00", "seal_amount": 1e7, "boards": 1,
        },
    ]
    tmp_db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    tmp_db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)
    result = build_core_matrix(tmp_db, LATEST, "太空观光")
    assert result["available"] is True
    assert {row["code"] for row in result["stocks"]} == {"600401", "600402"}


def test_fallback_truncation_prefers_boards_activity_and_amount(tmp_db):
    features = []
    # 35 只普通低成交首板（pct_chg 稍高，模拟 10.05%）
    for index in range(35):
        features.append({
            "date": LATEST, "code": f"6005{index:02d}", "name": f"普通{index}", "industry": "其他",
            "close": 10.0, "boards": 1, "pct_chg": 10.05, "amount": 5e7,
            "is_zt": True, "is_broken": False, "is_one_word": False,
            "zt_5d": 1, "zt_10d": 1, "seal_quality": 0.8,
        })
    # 高连板但涨幅四舍五入偏低（9.92%）
    features.append({
        "date": LATEST, "code": "600901", "name": "连板股", "industry": "其他",
        "close": 12.0, "boards": 2, "pct_chg": 9.92, "amount": 4e7,
        "is_zt": True, "is_broken": False, "is_one_word": False,
        "zt_5d": 2, "zt_10d": 2, "seal_quality": 0.8,
    })
    # 高活跃大成交反包首板但涨幅四舍五入偏低（9.97%）
    features.append({
        "date": LATEST, "code": "600902", "name": "反包股", "industry": "其他",
        "close": 11.47, "boards": 1, "pct_chg": 9.97, "amount": 4.39e9,
        "is_zt": True, "is_broken": False, "is_one_word": False,
        "zt_5d": 3, "zt_10d": 6, "seal_quality": 0.8,
    })
    tmp_db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    result = build_core_matrix(tmp_db, LATEST, "其他概念")
    rows = result["stocks"]
    assert len(rows) == 30
    codes = [row["code"] for row in rows]
    assert "600901" in codes
    assert "600902" in codes
    assert codes[0] == "600901"
    assert codes[1] == "600902"
