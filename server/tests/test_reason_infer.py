"""历史涨停原因规则回填测试：概念共现、主因回填与幂等（不依赖网络）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.reason_infer import (
    REASON_COLS,
    apply_primary_themes,
    backfill_reasons,
    event_bonus_series,
    infer_reason_rows,
)
from qd.features.theme_taxonomy import load_taxonomy

TAX = load_taxonomy()


def _features(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _membership(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _member(code: str, name: str, code_text: str = "") -> dict:
    return {
        "code": code,
        "theme_code": code_text,
        "theme_name": name,
        "source": "eastmoney",
        "is_primary": False,
    }


def _infer_frame() -> tuple[pd.DataFrame, pd.DataFrame]:
    features = _features(
        [
            {
                "date": "2024-01-02", "code": "600001", "name": "甲", "is_zt": True,
                "industry": "通信设备", "theme": "光模块", "boards": 1,
            },
            {
                "date": "2024-01-02", "code": "600002", "name": "乙", "is_zt": True,
                "industry": "通信设备", "theme": "光模块", "boards": 1,
            },
            {
                "date": "2024-01-02", "code": "600003", "name": "丙", "is_zt": True,
                "industry": "半导体", "theme": "创新药", "boards": 2,
            },
        ]
    )
    membership = _membership(
        [
            _member("600001", "光模块", "BK1128"),
            _member("600001", "液冷", "BK1138"),
            _member("600002", "光模块", "BK1128"),
            _member("600003", "创新药", "BK1046"),
        ]
    )
    return features, membership


def _reason_row(
    date: str,
    code: str,
    name: str,
    raw: str,
    tags: list[str],
    source: str = "ths",
    confidence: str = "exact",
) -> dict:
    return {
        "date": date, "code": code, "name": name, "reason_raw": raw,
        "reason_tags": json.dumps(tags, ensure_ascii=False),
        "primary_theme_id": "", "primary_theme_name": "",
        "source": source, "confidence": confidence,
        "seal_amount": 0.0, "first_seal_time": "", "last_seal_time": "",
        "open_count": 0, "boards": 1, "boards_desc": "", "limit_type": "",
        "seal_success_rate": 0.0, "float_market_cap": 0.0, "turnover_rate": 0.0,
        "fetched_at": "2024-01-02 15:30:00", "event_bonus": 0,
    }


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------
def test_infer_uses_cooccurring_concept_and_unique_primary():
    features, membership = _infer_frame()
    out = infer_reason_rows(features, membership, TAX)

    assert list(out.columns) == REASON_COLS
    assert len(out) == 3
    assert not out.duplicated(["date", "code"]).any()
    assert out["date"].eq("2024-01-02").all()

    by_code = out.set_index("code")
    # 同概念当日出现 2 次才进入候选；单票独有的液冷不参与
    assert by_code.loc["600001", "reason_raw"] == "通信设备+光模块"
    assert json.loads(by_code.loc["600001", "reason_tags"]) == ["通信设备", "光模块"]
    assert "液冷" not in json.loads(by_code.loc["600002", "reason_tags"])
    # 600003 的「创新药」当日只有自己，不得作为主因证据，回落行业
    assert by_code.loc["600003", "reason_raw"] == "半导体"
    assert by_code.loc["600003", "primary_theme_name"] == "半导体"
    # 共现概念优先于行业（L2 优先于 L1）
    assert by_code.loc["600001", "primary_theme_name"] == "光模块"
    assert by_code.loc["600002", "primary_theme_name"] == "光模块"
    assert out["primary_theme_id"].astype(str).str.len().gt(0).all()
    assert set(out["confidence"]) == {"low"}
    assert set(out["source"]) == {"inferred"}
    assert list(out["boards"]) == [1, 1, 2]

    # 每只股票只进入一个主因
    counts = out.groupby("primary_theme_name")["code"].nunique()
    assert int(counts.sum()) == len(out)
    assert int(counts.max()) == 2


def test_single_limit_up_concept_is_not_primary_evidence():
    features = _features(
        [
            {
                "date": "2024-01-03", "code": "600004", "name": "丁", "is_zt": True,
                "industry": "银行", "theme": "液冷", "boards": 1,
            },
            {
                "date": "2024-01-03", "code": "600005", "name": "戊", "is_zt": True,
                "industry": "化工", "theme": "存储芯片", "boards": 1,
            },
        ]
    )
    membership = _membership(
        [_member("600004", "液冷", "BK1138"), _member("600005", "存储芯片", "BK1017")]
    )
    out = infer_reason_rows(features, membership, TAX)
    by_code = out.set_index("code")

    assert json.loads(by_code.loc["600004", "reason_tags"]) == ["银行"]
    assert json.loads(by_code.loc["600005", "reason_tags"]) == ["化工"]
    # 只有 L1 宽泛标签时不再作为主因，回落到行业（银行）
    assert by_code.loc["600004", "primary_theme_name"] == "银行"
    assert by_code.loc["600005", "primary_theme_name"] == "化工"
    assert not out["reason_raw"].str.contains("液冷|存储芯片").any()


# ---------------------------------------------------------------------------
# 临时 DuckDB
# ---------------------------------------------------------------------------
def _write_features(db, rows: list[dict]) -> None:
    frame = _features(rows)
    columns = ["date", "code", "name", "is_zt", "industry", "theme", "boards"]
    db.upsert("stock_daily_features", frame, columns)


def _write_membership(db, rows: list[dict]) -> None:
    frame = _membership(rows)
    columns = ["code", "theme_code", "theme_name", "source", "is_primary"]
    db.upsert("stock_theme_membership", frame, columns)


def test_apply_primary_themes_backfills_exact_rows(tmp_db):
    _write_features(
        tmp_db,
        [
            {
                "date": "2024-01-02", "code": "600001", "name": "甲", "is_zt": True,
                "industry": "通信设备", "theme": "光模块", "boards": 1,
            }
        ],
    )
    row = _reason_row("2024-01-02", "600001", "甲", "光模块", ["光模块"])
    assert tmp_db.upsert("stock_limit_reason", pd.DataFrame([row]), REASON_COLS) == 1

    assert apply_primary_themes(tmp_db, "2024-01-02", "2024-01-02") == 1

    saved = tmp_db.query(
        "SELECT reason_raw, reason_tags, primary_theme_id, primary_theme_name, "
        "source, confidence FROM stock_limit_reason WHERE date = '2024-01-02'"
    ).iloc[0]
    assert saved["primary_theme_id"] != ""
    assert saved["primary_theme_name"] == "光模块"
    # 原有列保留
    assert saved["reason_raw"] == "光模块"
    assert saved["source"] == "ths"
    assert saved["confidence"] == "exact"


def test_backfill_skips_exact_dates_and_is_idempotent(tmp_db):
    _write_features(
        tmp_db,
        [
            {
                "date": "2024-01-02", "code": "600001", "name": "甲", "is_zt": True,
                "industry": "通信设备", "theme": "光模块", "boards": 1,
            },
            {
                "date": "2024-01-03", "code": "600002", "name": "乙", "is_zt": True,
                "industry": "通信设备", "theme": "光模块", "boards": 1,
            },
            {
                "date": "2024-01-03", "code": "600003", "name": "丙", "is_zt": True,
                "industry": "通信设备", "theme": "光模块", "boards": 2,
            },
        ],
    )
    _write_membership(
        tmp_db,
        [_member("600002", "光模块", "BK1128"), _member("600003", "光模块", "BK1128")],
    )
    exact = _reason_row("2024-01-02", "600001", "甲", "光模块", ["光模块"])
    tmp_db.upsert("stock_limit_reason", pd.DataFrame([exact]), REASON_COLS)

    result = backfill_reasons(tmp_db, {}, "2024-01-02", "2024-01-03")
    assert result["errors"] == []
    assert result["dates"] == ["2024-01-03"]
    assert result["written"] == 2
    assert result["missing_reason"] == 0
    assert tmp_db.count("stock_limit_reason") == 3

    inferred = tmp_db.query(
        "SELECT confidence, primary_theme_name FROM stock_limit_reason "
        "WHERE date = '2024-01-03' ORDER BY code"
    )
    assert set(inferred["confidence"]) == {"low"}
    assert list(inferred["primary_theme_name"]) == ["光模块", "光模块"]
    # exact 日期一行未动
    kept = tmp_db.query(
        "SELECT confidence FROM stock_limit_reason WHERE date = '2024-01-02'"
    )
    assert list(kept["confidence"]) == ["exact"]

    # 重复回填：默认跳过已有推断行，行数不变
    again = backfill_reasons(tmp_db, {}, "2024-01-02", "2024-01-03")
    assert again["dates"] == []
    assert again["written"] == 0
    assert tmp_db.count("stock_limit_reason") == 3

    # force 只重算非 exact 日期，仍不覆盖同花顺真实原因
    forced = backfill_reasons(tmp_db, {}, "2024-01-02", "2024-01-03", force=True)
    assert forced["dates"] == ["2024-01-03"]
    assert forced["written"] == 2
    assert tmp_db.count("stock_limit_reason") == 3
    kept = tmp_db.query(
        "SELECT confidence FROM stock_limit_reason WHERE date = '2024-01-02'"
    )
    assert list(kept["confidence"]) == ["exact"]


def test_event_bonus_zero_for_lone_wolf_and_scales_with_stage():
    lone = pd.DataFrame(
        [{"date": "2024-01-04", "code": "600010", "reason_tags": ["并购重组"]}]
    )
    assert event_bonus_series(lone, TAX, {"2024-01-04": "高潮"}).tolist() == [0]

    cluster = pd.DataFrame(
        [
            {"date": "2024-01-04", "code": code, "reason_tags": ["并购重组"]}
            for code in ("600010", "600011", "600012")
        ]
    )
    for stage, expected in (("启动", 5), ("发酵", 8), ("高潮", 10), ("分歧", 0)):
        bonus = event_bonus_series(cluster, TAX, {"2024-01-04": stage})
        assert bonus.tolist() == [expected] * 3


def test_apply_primary_themes_writes_event_bonus(tmp_db):
    rows = [
        {
            "date": "2024-01-04", "code": code, "name": name, "is_zt": True,
            "industry": "银行", "theme": "并购重组", "boards": 1,
        }
        for code, name in (("600010", "甲"), ("600011", "乙"), ("600012", "丙"))
    ]
    _write_features(tmp_db, rows)
    reasons = pd.DataFrame(
        [
            _reason_row("2024-01-04", code, name, "并购重组", ["并购重组"])
            for code, name in (("600010", "甲"), ("600011", "乙"), ("600012", "丙"))
        ]
    )
    tmp_db.upsert("stock_limit_reason", reasons, REASON_COLS)
    tmp_db.upsert(
        "market_daily", pd.DataFrame([{"date": "2024-01-04", "stage": "高潮"}]),
        ["date", "stage"],
    )

    apply_primary_themes(tmp_db, "2024-01-04", "2024-01-04")

    saved = tmp_db.query(
        "SELECT code, event_bonus FROM stock_limit_reason "
        "WHERE date = '2024-01-04' ORDER BY code"
    )
    assert saved["event_bonus"].tolist() == [10, 10, 10]
