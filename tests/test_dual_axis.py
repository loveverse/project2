"""资金认可 × 板块跟进双轴评分测试（不联网）。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from qd.features.dual_axis import (
    AXIS_COLS,
    MONEY_COLS,
    QUADRANT_FOLLOW,
    QUADRANT_GIVEUP,
    QUADRANT_LEADER,
    QUADRANT_SOLO,
    SECTOR_COLS,
    combine_axes,
    compute_money_scores,
    compute_sector_scores,
    quadrant,
    rebuild_dual_axis,
)

D = "2024-06-28"
D1 = "2024-06-27"
THEME_ID = "BK001"


def _feature(
    date: str,
    code: str,
    *,
    amount: float = 1e8,
    turnover: float = 2.0,
    is_zt: bool = True,
    auction_pct: float = np.nan,
    auction_ratio: float = np.nan,
) -> dict:
    return {
        "date": date, "code": code, "amount": amount, "turnover": turnover,
        "is_zt": is_zt, "auction_pct": auction_pct,
        "auction_amount_ratio": auction_ratio,
    }


def _reason(
    date: str,
    code: str,
    *,
    seal: float = np.nan,
    cap: float = np.nan,
    first: str = "",
    open_count: float = np.nan,
    limit_type: str = "",
    theme_id: str = "",
) -> dict:
    return {
        "date": date, "code": code, "seal_amount": seal,
        "first_seal_time": first, "open_count": open_count,
        "float_market_cap": cap, "limit_type": limit_type,
        "boards_desc": "", "primary_theme_id": theme_id,
    }


# ---------------------------------------------------------------------------
# 资金认可分
# ---------------------------------------------------------------------------
def _money_input() -> tuple[pd.DataFrame, pd.DataFrame]:
    strong = ["600101", "600102", "600103"]
    weak = ["600104", "600105", "600106"]
    features = pd.DataFrame(
        [
            *[
                _feature(
                    D, code, amount=3e8, turnover=2.0,
                    auction_pct=5.0, auction_ratio=2.0,
                )
                for code in strong
            ],
            *[
                _feature(
                    D, code, amount=1e8, turnover=2.0,
                    auction_pct=-2.0, auction_ratio=0.5,
                )
                for code in weak
            ],
        ]
    )
    reasons = pd.DataFrame(
        [
            *[
                _reason(
                    D, code, seal=2e8, cap=2e9, first="09:25:00",
                    open_count=0, limit_type="一字板",
                )
                for code in strong
            ],
            *[
                _reason(
                    D, code, seal=5e6, cap=2e9, first="14:50:00",
                    open_count=4, limit_type="换手板",
                )
                for code in weak
            ],
        ]
    )
    return features, reasons


def test_money_score_rewards_strong_seal_and_early_seal():
    features, reasons = _money_input()
    money = compute_money_scores(features, reasons, D, D)

    assert list(money.columns) == MONEY_COLS
    assert len(money) == 6
    by_code = money.set_index("code")
    strong = by_code.loc[["600101", "600102", "600103"], "money_score"].mean()
    weak = by_code.loc[["600104", "600105", "600106"], "money_score"].mean()
    assert strong > weak + 30
    assert (money["confidence"] == 1.0).all()
    for value in money["evidence_json"]:
        evidence = json.loads(value)
        assert "seal_ratio" in evidence
        assert evidence["missing"] == []


def test_money_score_missing_auction_and_seal_lowers_confidence_only():
    features = pd.DataFrame([_feature(D, "600201", amount=1e8, turnover=2.0)])
    reasons = pd.DataFrame(
        [_reason(D, "600201", first="09:25:00", open_count=0, limit_type="一字板")]
    )
    money = compute_money_scores(features, reasons, D, D)

    assert len(money) == 1
    row = money.iloc[0]
    # 只有首封(20%)、打开(10%)、类型(10%)可用
    assert abs(float(row["confidence"]) - 0.4) < 1e-6
    assert float(row["money_score"]) > 60  # 缺失不等于判弱
    evidence = json.loads(row["evidence_json"])
    assert set(evidence["missing"]) == {"seal_ratio", "seal_to_amount", "auction", "auction_ratio"}


def test_money_score_only_limit_up_rows():
    features = pd.DataFrame(
        [
            _feature(D, "600101", amount=3e8, auction_pct=5.0, auction_ratio=2.0),
            _feature(D, "600301", is_zt=False, amount=1e8),
        ]
    )
    reasons = pd.DataFrame(
        [_reason(D, "600101", seal=2e8, cap=2e9, first="09:25:00", open_count=0,
                 limit_type="一字板")]
    )
    money = compute_money_scores(features, reasons, D, D)
    assert money["code"].tolist() == ["600101"]


# ---------------------------------------------------------------------------
# 板块跟进分
# ---------------------------------------------------------------------------
def _sector_input() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    strong_codes = [f"6009{index:02d}" for index in range(1, 13)]
    weak_codes = ["600921", "600922"]
    reasons = [
        _reason(
            D, strong_codes[0], first="09:30:00", theme_id="BK_STRONG",
            seal=2e8, cap=2e9, open_count=0, limit_type="一字板",
        ),
        *[
            _reason(
                D, code, first="10:00:00", theme_id="BK_STRONG",
                seal=1e8, cap=2e9, open_count=1, limit_type="换手板",
            )
            for code in strong_codes[1:]
        ],
        _reason(
            D, weak_codes[0], first="14:00:00", theme_id="BK_WEAK",
            seal=3e6, cap=2e9, open_count=3, limit_type="换手板",
        ),
        _reason(
            D, weak_codes[1], first="09:30:00", theme_id="BK_WEAK",
            seal=2e6, cap=2e9, open_count=2, limit_type="换手板",
        ),
    ]
    strength = pd.DataFrame(
        [
            {
                "date": D, "theme_id": "BK_STRONG", "zt_count": 12, "broken_count": 1,
                "zt_1": 6, "zt_2": 3, "zt_3": 2, "zt_4plus": 1, "rs_5d": 12.0,
                "theme_amount": 2e9, "leader_code": strong_codes[0],
            },
            {
                "date": D, "theme_id": "BK_WEAK", "zt_count": 2, "broken_count": 4,
                "zt_1": 2, "zt_2": 0, "zt_3": 0, "zt_4plus": 0, "rs_5d": -3.0,
                "theme_amount": 2e8, "leader_code": weak_codes[0],
            },
        ]
    )
    market = pd.DataFrame([{"date": D, "total_amount": 1e10}])
    return strength, market, pd.DataFrame(reasons)


def test_sector_score_rewards_breadth_ladder_rs_and_diffusion():
    strength, market, reasons = _sector_input()
    sector = compute_sector_scores(strength, market, reasons, D, D)

    assert list(sector.columns) == SECTOR_COLS
    assert len(sector) == 2
    by_theme = sector.set_index("theme_id")
    strong = float(by_theme.loc["BK_STRONG", "sector_score"])
    weak = float(by_theme.loc["BK_WEAK", "sector_score"])
    assert strong > weak + 30
    assert by_theme.loc["BK_STRONG", "confidence"] == 1.0
    assert by_theme.loc["BK_WEAK", "confidence"] == 1.0


def test_sector_score_missing_market_and_leader_degrades_confidence():
    strength, _, reasons = _sector_input()
    sector = compute_sector_scores(
        strength[strength["theme_id"] == "BK_STRONG"],
        None,
        reasons[~reasons["code"].eq("600901")],
        D,
        D,
    )
    assert len(sector) == 1
    row = sector.iloc[0]
    # 成交占比与扩散不可用：20% 权重缺失
    assert abs(float(row["confidence"]) - 0.8) < 1e-6
    evidence = json.loads(row["evidence_json"])
    assert "amount_share" in evidence["missing"]
    assert float(row["sector_score"]) > 0


# ---------------------------------------------------------------------------
# 四象限与合并
# ---------------------------------------------------------------------------
def test_quadrant_hits_all_four_combinations():
    expected = {
        (80, 80): QUADRANT_LEADER,
        (80, 40): QUADRANT_SOLO,
        (40, 80): QUADRANT_FOLLOW,
        (40, 40): QUADRANT_GIVEUP,
    }
    for (money, sector), label in expected.items():
        assert quadrant(money, sector) == label


def test_combine_axes_assigns_quadrants_and_keeps_metrics():
    roles = pd.DataFrame(
        [
            {
                "date": D, "theme_id": theme_id, "code": code, "role": "前排/空间龙",
                "metrics_json": json.dumps({"boards": boards, "reason": "seed"},
                                           ensure_ascii=False),
            }
            for theme_id, code, boards in (
                ("T_LEADER", "600401", 3),
                ("T_SOLO", "600402", 2),
                ("T_FOLLOW", "600403", 1),
                ("T_GIVEUP", "600404", 1),
            )
        ]
    )
    money = pd.DataFrame(
        {
            "date": [D] * 4,
            "code": ["600401", "600402", "600403", "600404"],
            "money_score": [80, 80, 40, 40],
            "confidence": [0.9, 0.9, 0.9, 0.9],
            "evidence_json": ["{}"] * 4,
        }
    )
    sector = pd.DataFrame(
        {
            "date": [D] * 4,
            "theme_id": ["T_LEADER", "T_SOLO", "T_FOLLOW", "T_GIVEUP"],
            "sector_score": [80, 40, 80, 40],
            "confidence": [0.8, 0.8, 0.8, 0.8],
            "evidence_json": ["{}"] * 4,
        }
    )
    combined = combine_axes(money, sector, roles)

    assert list(combined.columns) == AXIS_COLS
    assert combined["quadrant"].tolist() == [
        QUADRANT_LEADER, QUADRANT_SOLO, QUADRANT_FOLLOW, QUADRANT_GIVEUP,
    ]
    assert combined["confidence"].tolist() == [0.8, 0.8, 0.8, 0.8]
    # 保留原 metrics_json
    for original, kept in zip(roles["metrics_json"], combined["metrics_json"]):
        assert json.loads(original) == json.loads(kept)


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等
# ---------------------------------------------------------------------------
def _seed_dual_axis_db(db, dates: list[str]) -> None:
    features: list[dict] = []
    reasons: list[dict] = []
    strength: list[dict] = []
    market: list[dict] = []
    roles: list[dict] = []
    codes = [f"6000{index:02d}" for index in range(1, 7)]
    for date in dates:
        for index, code in enumerate(codes):
            features.append(
                _feature(date, code, amount=2e8, auction_pct=3.0, auction_ratio=1.2)
            )
            reasons.append(
                _reason(
                    date, code, seal=1e8, cap=2e9,
                    first="09:30:00" if index == 0 else "10:00:00",
                    open_count=0, limit_type="换手板", theme_id=THEME_ID,
                )
            )
        strength.append(
            {
                "date": date, "theme_id": THEME_ID, "zt_count": 6, "broken_count": 1,
                "zt_1": 3, "zt_2": 2, "zt_3": 1, "zt_4plus": 0, "rs_5d": 6.0,
                "theme_amount": 1e9, "leader_code": codes[0],
            }
        )
        market.append({"date": date, "total_amount": 1e10})
        for code in codes[:3]:
            roles.append(
                {
                    "date": date, "theme_id": THEME_ID, "code": code, "name": code,
                    "role": "前排/空间龙", "role_rank": 1, "proxy": False,
                    "metrics_json": json.dumps(
                        {"boards": 2, "reason": "seed", "ret5": 1.5}, ensure_ascii=False
                    ),
                }
            )

    db.upsert(
        "stock_daily_features",
        pd.DataFrame(features),
        ["date", "code", "amount", "turnover", "is_zt", "auction_pct",
         "auction_amount_ratio"],
    )
    db.upsert(
        "stock_limit_reason",
        pd.DataFrame(reasons),
        ["date", "code", "seal_amount", "first_seal_time", "open_count",
         "float_market_cap", "limit_type", "boards_desc", "primary_theme_id"],
    )
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame(strength),
        ["date", "theme_id", "zt_count", "broken_count", "zt_1", "zt_2", "zt_3",
         "zt_4plus", "rs_5d", "theme_amount", "leader_code"],
    )
    db.upsert("market_daily", pd.DataFrame(market), ["date", "total_amount"])
    db.upsert(
        "theme_role_daily",
        pd.DataFrame(roles),
        ["date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json"],
    )


def test_rebuild_dual_axis_idempotent(tmp_db):
    dates = [D1, D]
    _seed_dual_axis_db(tmp_db, dates)

    first = rebuild_dual_axis(tmp_db, D1, D)
    count_first = tmp_db.count("theme_role_daily")
    second = rebuild_dual_axis(tmp_db, D1, D)
    count_second = tmp_db.count("theme_role_daily")

    assert first == second == {"rows": 6, "dates": 2}
    assert count_first == count_second == 6

    stored = tmp_db.query(
        "SELECT date, code, metrics_json FROM theme_role_daily ORDER BY date, code"
    )
    assert stored["date"].tolist() == [D1, D1, D1, D, D, D]
    for value in stored["metrics_json"]:
        metrics = json.loads(value)
        assert metrics["reason"] == "seed"
        assert metrics["boards"] == 2
        assert metrics["ret5"] == 1.5
        assert 0 <= metrics["money_score"] <= 100
        assert 0 <= metrics["sector_score"] <= 100
        assert metrics["quadrant"] in {
            QUADRANT_LEADER, QUADRANT_SOLO, QUADRANT_FOLLOW, QUADRANT_GIVEUP,
        }
