"""回测 v2 题材口径与主线命中率指标（临时 DuckDB，不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.backtest import engine
from qd.backtest.data import MarketData
from qd.backtest.metrics import (
    attach_ended_check,
    attach_regulated_check,
    compute_dragon_premium,
    compute_metrics,
)
from qd.config import load_config
from qd.strategies.base import Candidate

DATES = ["2024-03-01", "2024-03-04", "2024-03-05"]
CODE = "600000"
THEME_ID = "T_算力"
THEME_NAME = "算力"
OLD_THEME = "半导体"

FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "seal_quality", "theme", "industry", "anchor_relation", "anchor_risk", "is_st",
]
MARKET_COLS = ["date", "zt_count", "dt_count", "max_board", "heat", "stage", "raw_stage"]
OLD_THEME_COLS = [
    "date", "theme", "zt_count", "max_board", "leader_code", "leader_boards",
    "heat", "theme_days", "theme_state", "theme_source",
]
STRENGTH_COLS = [
    "date", "theme_id", "theme_name", "zt_count", "max_board", "leader_code",
    "leader_boards", "heat", "persistence", "leader_broken", "divergence_flag",
    "confidence",
]
MEMBERSHIP_COLS = ["date", "code", "theme_id", "theme_name", "membership_type", "role", "confirmed", "confidence"]
ROLE_COLS = ["date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json"]
MAINLINE_COLS = ["date", "theme_id", "theme_name", "tier", "score", "confidence"]
LIFECYCLE_COLS = [
    "date", "code", "name", "theme_id", "theme_name", "role", "state",
    "stage_days", "money_score", "sector_score", "quadrant",
]
INDEX_COLS = ["code", "date", "close", "preclose", "pct_chg"]
THEME_END_COLS = [
    "date", "theme_id", "theme_name", "end_date", "end_reason",
    "leader_code", "leader_name", "exit_only_until", "evidence_json",
]

# 每个交易日的 v2 标注：用不同值验证未来行不会渗入 T 日 features
TIERS = {DATES[0]: "主线", DATES[1]: "一日游", DATES[2]: "轮动"}
STATES = {DATES[0]: "确认", DATES[1]: "退潮", DATES[2]: "分歧"}


def _seed_base(db) -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])
    bars = []
    for i, date in enumerate(DATES):
        preclose = 20.0
        bars.append(
            {
                "date": date, "code": CODE, "name": "测试股",
                "close": 20.0, "open": 20.0, "high": 20.2, "low": 19.8,
                "preclose": preclose, "pct_chg": 0.0, "amount": 1e8, "turnover": 1.0,
                "boards": 0, "is_zt": False, "is_dt": False, "is_broken": False,
                "is_one_word": False, "seal_quality": 0.0,
                "theme": OLD_THEME, "industry": OLD_THEME,
                "anchor_relation": "none", "anchor_risk": 0.0, "is_st": False,
            }
        )
    db.upsert("stock_daily_features", pd.DataFrame(bars), FEATURE_COLS)
    db.upsert(
        "market_daily",
        pd.DataFrame(
            [{"date": d, "zt_count": 10, "dt_count": 0, "max_board": 3, "heat": 50.0,
              "stage": "启动", "raw_stage": "启动"} for d in DATES]
        ),
        MARKET_COLS,
    )
    db.upsert(
        "index_bars",
        pd.DataFrame(
            [{"code": "sh000001", "date": d, "close": 3000.0, "preclose": 2980.0,
              "pct_chg": 0.5} for d in DATES]
        ),
        INDEX_COLS,
    )


def _seed_old_theme(db) -> None:
    db.upsert(
        "theme_daily",
        pd.DataFrame(
            [{"date": d, "theme": OLD_THEME, "zt_count": 5, "max_board": 2,
              "leader_code": CODE, "leader_boards": 2, "heat": 60.0, "theme_days": 2,
              "theme_state": "发酵", "theme_source": "industry"} for d in DATES]
        ),
        OLD_THEME_COLS,
    )


def _seed_v2(db) -> None:
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame(
            [{"date": d, "theme_id": THEME_ID, "theme_name": THEME_NAME, "zt_count": 5,
              "max_board": 3, "leader_code": CODE, "leader_boards": 3, "heat": 80.0,
              "persistence": 3, "leader_broken": False, "divergence_flag": False,
              "confidence": "exact"} for d in DATES]
        ),
        STRENGTH_COLS,
    )
    db.upsert(
        "theme_membership_daily",
        pd.DataFrame(
            [{"date": d, "code": CODE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
              "membership_type": "core", "role": "前排/空间龙", "confirmed": True,
              "confidence": "exact"} for d in DATES]
        ),
        MEMBERSHIP_COLS,
    )
    db.upsert(
        "theme_role_daily",
        pd.DataFrame(
            [{"date": d, "theme_id": THEME_ID, "code": CODE, "name": "测试股",
              "role": "前排/空间龙", "role_rank": 1, "proxy": False,
              "metrics_json": json.dumps({"quadrant": "真龙头/主升"}, ensure_ascii=False)}
             for d in DATES]
        ),
        ROLE_COLS,
    )
    db.upsert(
        "theme_mainline_daily",
        pd.DataFrame(
            [{"date": d, "theme_id": THEME_ID, "theme_name": THEME_NAME,
              "tier": TIERS[d], "score": 80.0, "confidence": "exact"} for d in DATES]
        ),
        MAINLINE_COLS,
    )
    db.upsert(
        "leader_lifecycle_daily",
        pd.DataFrame(
            [{"date": d, "code": CODE, "name": "测试股", "theme_id": THEME_ID,
              "theme_name": THEME_NAME, "role": "前排/空间龙", "state": STATES[d],
              "stage_days": 2, "money_score": 70.0, "sector_score": 60.0,
              "quadrant": "真龙头/主升"} for d in DATES]
        ),
        LIFECYCLE_COLS,
    )


def _row(md: MarketData, date: str) -> pd.Series:
    return md.features_by_date[date].iloc[0]


def test_default_load_uses_v2_and_enriches_features(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)
    _seed_v2(tmp_db)

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert md.v2_active is True
    themes = md.themes_by_date[DATES[0]]
    assert THEME_NAME in themes["theme"].astype(str).tolist()
    assert OLD_THEME not in themes["theme"].astype(str).tolist()

    row = _row(md, DATES[0])
    assert row["theme"] == THEME_NAME          # core 归属覆盖旧行业题材
    assert row["theme_v2_id"] == THEME_ID
    assert row["theme_id"] == THEME_ID
    assert row["theme_tier"] == "主线"
    assert row["role"] == "前排/空间龙"
    assert row["lifecycle_state"] == "确认"
    assert row["quadrant"] == "真龙头/主升"

    ctx = md.context(DATES[0], load_config())
    assert ctx.v2_active
    assert ctx.theme_v2_row(THEME_NAME)
    assert ctx.theme_tier(THEME_NAME) == "主线"


def test_future_v2_rows_do_not_leak_into_t_features(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)
    _seed_v2(tmp_db)

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert _row(md, DATES[0])["lifecycle_state"] == "确认"
    assert _row(md, DATES[0])["theme_tier"] == "主线"
    assert _row(md, DATES[1])["lifecycle_state"] == "退潮"
    assert _row(md, DATES[1])["theme_tier"] == "一日游"
    assert _row(md, DATES[2])["lifecycle_state"] == "分歧"


def test_legacy_industry_reads_old_theme_daily(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)
    _seed_v2(tmp_db)

    cfg = load_config()
    cfg["backtest"]["legacy_industry"] = True
    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=cfg)

    assert md.v2_active is False
    assert OLD_THEME in md.themes_by_date[DATES[0]]["theme"].astype(str).tolist()
    row = _row(md, DATES[0])
    assert row["theme"] == OLD_THEME
    assert "theme_tier" not in row.index


def test_empty_v2_falls_back_to_old_theme_daily(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert md.v2_active is False
    assert OLD_THEME in md.themes_by_date[DATES[0]]["theme"].astype(str).tolist()
    assert _row(md, DATES[0])["theme"] == OLD_THEME
    assert _row(md, DATES[0]).get("theme_tier", "") == ""


def test_theme_end_window_marks_theme_ended(tmp_db):
    _seed_base(tmp_db)
    _seed_v2(tmp_db)
    tmp_db.upsert(
        "theme_end_daily",
        pd.DataFrame(
            [{"date": DATES[1], "theme_id": THEME_ID, "theme_name": THEME_NAME,
              "end_date": DATES[1], "end_reason": "龙头双跌停", "leader_code": CODE,
              "leader_name": "测试股", "exit_only_until": DATES[2], "evidence_json": "{}"}]
        ),
        THEME_END_COLS,
    )

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert md.theme_ended(THEME_NAME, DATES[0]) is False
    assert md.theme_ended(THEME_NAME, DATES[1]) is True
    assert md.theme_ended(THEME_ID, DATES[2]) is True
    assert md.theme_ended("其他题材", DATES[1]) is False


def test_compute_metrics_mainline_and_lifecycle():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    trades = [
        {"ret": 0.05, "hold_days": 2, "theme_tier": "主线", "lifecycle_state": "确认"},
        {"ret": -0.03, "hold_days": 1, "theme_tier": "一日游", "lifecycle_state": "退潮"},
        {"ret": 0.01, "hold_days": 1, "theme_tier": "一日游", "lifecycle_state": "确认"},
        {"ret": -0.02, "hold_days": 3, "theme_tier": "轮动", "lifecycle_state": "确认"},
    ]
    metrics = compute_metrics(equity, trades, pd.DataFrame(), 100000.0, DATES[0], DATES[1])

    assert metrics["mainline_hit_rate"] == 0.25
    assert metrics["one_day_trades"] == 2
    assert metrics["one_day_misjudgment_rate"] == 0.5
    tier = metrics["theme_tier_distribution"]
    assert tier["主线"]["trades"] == 1
    assert tier["主线"]["win_rate"] == 1.0
    assert tier["一日游"]["trades"] == 2
    assert tier["一日游"]["win_rate"] == 0.5
    assert tier["一日游"]["avg_return"] == -0.01
    life = metrics["lifecycle_attribution"]
    assert life["确认"]["trades"] == 3
    assert life["确认"]["win_rate"] == 0.6667
    assert life["退潮"]["trades"] == 1

    empty = compute_metrics(equity, [], pd.DataFrame(), 100000.0, DATES[0], DATES[1])
    assert empty["mainline_hit_rate"] == 0.0
    assert empty["one_day_trades"] == 0
    assert empty["one_day_misjudgment_rate"] == 0.0
    assert empty["theme_tier_distribution"] == {}
    assert empty["lifecycle_attribution"] == {}

    legacy_trades = [{"ret": 0.01, "hold_days": 1}]
    assert compute_metrics(equity, legacy_trades, pd.DataFrame(), 100000.0)["mainline_hit_rate"] == 0.0


def test_layered_splits_by_setup_identity_and_exit_reason():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    trades = [
        {"ret": 0.06, "hold_days": 3, "setup": "先于", "identities": '["总龙", "先于"]',
         "reason": "爆天量减半"},
        {"ret": -0.02, "hold_days": 2, "setup": "启动最强", "identities": '["前排"]',
         "reason": "止损"},
        {"ret": 0.03, "hold_days": 4, "setup": "先于", "identities": '["总龙"]',
         "reason": "爆天量减半"},
        {"ret": 0.01, "hold_days": 1, "setup": "", "identities": "",
         "reason": "阶段转退潮清仓"},
    ]
    metrics = compute_metrics(equity, trades, pd.DataFrame(), 100000.0, DATES[0], DATES[1])

    split = metrics["setup_split"]
    assert list(split) == ["启动最强", "先于", "未标注"]
    assert split["先于"]["trades"] == 2
    assert split["先于"]["expectancy"] == 0.045
    assert split["先于"]["avg_return"] == 0.045
    assert split["先于"]["win_rate"] == 1.0
    assert split["先于"]["avg_hold"] == 3.5
    assert split["未标注"]["trades"] == 1

    identity = metrics["identity_split"]
    assert identity["总龙"]["trades"] == 2
    assert identity["其他"]["trades"] == 2

    reasons = metrics["exit_reason_split"]
    assert reasons["爆天量减半"]["trades"] == 2
    assert reasons["爆天量减半"]["expectancy"] == 0.045
    assert reasons["止损"]["trades"] == 1
    assert metrics["ended_theme_trades"] == 0

    empty = compute_metrics(equity, [], pd.DataFrame(), 100000.0)
    assert empty["setup_split"] == {}
    assert empty["identity_split"] == {}
    assert empty["exit_reason_split"] == {}
    assert empty["ended_theme_trades"] == 0


def test_attach_ended_check_counts_buys_inside_exit_only_window(tmp_db):
    tmp_db.upsert(
        "theme_end_daily",
        pd.DataFrame(
            [{"date": DATES[1], "theme_id": THEME_ID, "theme_name": THEME_NAME,
              "end_date": DATES[1], "end_reason": "龙头双跌停", "leader_code": CODE,
              "leader_name": "测试股", "exit_only_until": DATES[2], "evidence_json": "{}"}]
        ),
        THEME_END_COLS,
    )
    trades = [
        {"theme": THEME_NAME, "buy_date": DATES[1]},   # 终结当日不属窗口（end_date < buy_date）
        {"theme": THEME_NAME, "buy_date": DATES[2]},   # 终结后 10 日内禁买
        {"theme": THEME_ID, "buy_date": DATES[2]},     # theme_id 亦可命中
        {"theme": "其他题材", "buy_date": DATES[2]},
    ]
    assert attach_ended_check(tmp_db, trades) == 2
    assert attach_ended_check(tmp_db, []) == 0
    assert attach_ended_check(tmp_db, [{"theme": "其他题材", "buy_date": DATES[2]}]) == 0


REGULATION_COLS = ["date", "code", "reg_state", "is_black_room", "trade_forbidden"]


def test_market_data_reads_regulation_as_of(tmp_db):
    _seed_base(tmp_db)
    tmp_db.upsert(
        "stock_regulation_daily",
        pd.DataFrame(
            [{"date": DATES[1], "code": CODE, "reg_state": "重点监控",
              "is_black_room": True, "trade_forbidden": True}]
        ),
        REGULATION_COLS,
    )

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    # 只读当日监管行：前一日与后一日都不受未来数据影响
    assert md.is_trade_forbidden(DATES[0], CODE) is False
    assert md.is_trade_forbidden(DATES[1], CODE) is True
    assert md.is_trade_forbidden(DATES[2], CODE) is False
    ctx = md.context(DATES[1], load_config())
    assert not ctx.regulation.empty
    assert ctx.is_trade_forbidden(CODE) is True


def test_market_data_falls_back_to_identity_trade_forbidden(tmp_db):
    _seed_base(tmp_db)
    tmp_db.upsert(
        "stock_identity_daily",
        pd.DataFrame(
            [{"date": DATES[2], "code": CODE, "theme_id": THEME_ID,
              "theme_name": THEME_NAME, "identities": "[]", "primary_identity": "",
              "reg_state": "严重异常", "is_black_room": True, "trade_forbidden": True}]
        ),
        ["date", "code", "theme_id", "theme_name", "identities", "primary_identity",
         "reg_state", "is_black_room", "trade_forbidden"],
    )

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert md.regulation_by_date == {}
    assert md.is_trade_forbidden(DATES[2], CODE) is True
    assert md.is_trade_forbidden(DATES[1], CODE) is False


def test_attach_regulated_check_counts_forbidden_buy_days(tmp_db):
    tmp_db.upsert(
        "stock_regulation_daily",
        pd.DataFrame(
            [{"date": DATES[1], "code": CODE, "reg_state": "严重异常",
              "is_black_room": True, "trade_forbidden": True},
             {"date": DATES[2], "code": "600001", "reg_state": "正常",
              "is_black_room": False, "trade_forbidden": False}]
        ),
        REGULATION_COLS,
    )
    trades = [
        {"code": CODE, "buy_date": DATES[1]},      # 监管禁买日
        {"code": CODE, "buy_date": DATES[2]},      # 已解除
        {"code": "600001", "buy_date": DATES[2]},  # 非监管股
        {"code": "600002", "buy_date": DATES[1]},  # 当日无监管行
    ]

    assert attach_regulated_check(tmp_db, trades) == 1
    assert attach_regulated_check(tmp_db, []) == 0
    assert attach_regulated_check(tmp_db, [{"code": CODE, "buy_date": DATES[0]}]) == 0


def test_compute_metrics_outputs_zero_regulated_buy_count_by_default():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    metrics = compute_metrics(equity, [{"ret": 0.01, "hold_days": 1}], pd.DataFrame(),
                              100000.0, DATES[0], DATES[1])
    assert metrics["regulated_buy_count"] == 0

    metrics = compute_metrics(equity, [], pd.DataFrame(), 100000.0, DATES[0], DATES[1],
                              regulated_buy_count=3)
    assert metrics["regulated_buy_count"] == 3


def test_identity_split_uses_priority_groups():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    trades = [
        {"ret": 0.05, "hold_days": 2, "identities": '["总龙", "题材龙", "情绪龙"]'},
        {"ret": 0.02, "hold_days": 1, "identities": '["板块龙"]'},
        {"ret": 0.01, "hold_days": 1, "identities": '["情绪龙"]'},
        {"ret": -0.01, "hold_days": 1, "identities": '["趋势龙"]'},
        {"ret": 0.03, "hold_days": 1, "identities": '["补涨龙"]'},
        {"ret": 0.00, "hold_days": 1, "identities": '["高波动套利"]'},
        {"ret": 0.01, "hold_days": 1, "identities": '["前排"]'},
        {"ret": 0.01, "hold_days": 1, "identities": ""},
    ]
    identity = compute_metrics(equity, trades, pd.DataFrame(), 100000.0,
                               DATES[0], DATES[1])["identity_split"]

    assert list(identity) == ["总龙", "题材龙", "情绪龙", "趋势龙", "补涨龙", "套利", "其他"]
    assert identity["总龙"]["trades"] == 1          # 多标签按优先级只归一组
    assert identity["题材龙"]["trades"] == 1        # 板块龙归入题材龙
    assert identity["情绪龙"]["trades"] == 1
    assert identity["趋势龙"]["trades"] == 1
    assert identity["补涨龙"]["trades"] == 1
    assert identity["套利"]["trades"] == 1
    assert identity["其他"]["trades"] == 2


def test_compute_dragon_premium_beats_theme_median(tmp_db):
    _seed_base(tmp_db)
    dragons = pd.DataFrame(
        [{"date": DATES[0], "theme_id": THEME_ID, "theme_name": THEME_NAME,
          "dragon_type": "总龙", "code": CODE, "name": "测试股", "leader_state": "确认"}]
    )
    tmp_db.upsert("theme_dragon_daily", dragons,
                  ["date", "theme_id", "theme_name", "dragon_type", "code", "name",
                   "leader_state"])
    others = [("600001", 0.0, True), ("600002", -2.0, True), ("600003", 1.0, False)]
    rows = []
    for code, pct, zt in others:
        for date, value in ((DATES[0], 0.0), (DATES[1], pct)):
            rows.append(
                {"date": date, "code": code, "name": "测试股", "close": 10.0, "open": 10.0,
                 "high": 10.2, "low": 9.8, "preclose": 10.0, "pct_chg": value,
                 "amount": 1e8, "turnover": 1.0, "boards": 1 if zt else 0,
                 "is_zt": zt if date == DATES[0] else False, "is_dt": False,
                 "is_broken": False, "is_one_word": False, "seal_quality": 0.0,
                 "theme": THEME_NAME, "industry": THEME_NAME,
                 "anchor_relation": "none", "anchor_risk": 0.0, "is_st": False}
            )
    tmp_db.upsert("stock_daily_features", pd.DataFrame(rows), FEATURE_COLS)
    # 总龙 D 日涨停、D+1 涨 8%，同题材 D 日涨停股 D+1 中位数 0%
    tmp_db.execute(
        "UPDATE stock_daily_features SET is_zt = TRUE WHERE date = ? AND code = ?",
        (DATES[0], CODE),
    )
    tmp_db.execute(
        "UPDATE stock_daily_features SET pct_chg = 8.0 WHERE date = ? AND code = ?",
        (DATES[1], CODE),
    )
    tmp_db.upsert(
        "theme_role_daily",
        pd.DataFrame(
            [{"date": DATES[0], "theme_id": THEME_ID, "code": code, "name": "测试股",
              "role": "前排/空间龙", "role_rank": 1, "proxy": False, "metrics_json": "{}"}
             for code in (CODE, "600001", "600002")]
        ),
        ROLE_COLS,
    )

    out = compute_dragon_premium(tmp_db, DATES[0], DATES[1])

    assert out["samples"] == 1
    assert out["days"] == 1
    assert out["dragon_premium"] == 8.0
    assert out["hit_rate"] == 1.0


class _FakeCtx:
    def identity_row(self, code: str, theme: str = "") -> dict:
        return {"leader_state": "确认"}

    def exit_hint(self, theme: str) -> str:
        return "题材已终结，反抽即离场"


def test_fill_identity_meta_carries_setup_labels_and_state():
    cand = Candidate(
        code=CODE, name="测试股", strategy="second_wave", score=80.0, grade="核心",
        stage="启动", theme=THEME_NAME, anchor_relation="none", buy_condition="",
        ref_price=10.0, stop_price=9.5, target_price=11.0, max_hold=5,
        setup="绕异动二波", identity_labels=["总龙", "绕异动"],
    )
    engine._fill_identity_meta([cand], _FakeCtx())

    assert cand.meta["setup"] == "绕异动二波"
    assert json.loads(cand.meta["identities"]) == ["总龙", "绕异动"]
    assert cand.meta["dragon_state"] == "确认"
    assert cand.meta["exit_hint"] == "题材已终结，反抽即离场"


def test_mainline_hit_rate_uses_core_roles_and_confidence_split():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    trades = [
        {"ret": 0.05, "hold_days": 2, "theme_tier": "主线",
         "role": "前排/空间龙", "theme_confidence": "exact"},
        {"ret": -0.02, "hold_days": 2, "theme_tier": "轮动",
         "role": "中军/容量核心", "theme_confidence": "low"},
        {"ret": 0.03, "hold_days": 1, "theme_tier": "主线",
         "role": "补涨", "theme_confidence": "exact"},
    ]
    metrics = compute_metrics(equity, trades, pd.DataFrame(), 100000.0, DATES[0], DATES[1])
    assert metrics["mainline_core_trades"] == 2
    assert metrics["mainline_hit_rate"] == 0.5  # 核心票 2 只，1 只落在主线
    assert metrics["confidence_split"]["exact"]["trades"] == 2
    assert metrics["confidence_split"]["low"]["trades"] == 1
