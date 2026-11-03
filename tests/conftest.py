"""测试公共构造：合成日线、基础信息、临时数据库。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.store.db import Database


def make_bar(date: str, code: str, name: str, preclose: float, close: float, industry: str = "半导体", amount: float = 1e8) -> dict:
    return {
        "date": date,
        "code": code,
        "name": name,
        "industry": industry,
        "preclose": preclose,
        "open": preclose,
        "high": max(preclose, close),
        "low": min(preclose, close),
        "close": close,
        "volume": 1e6,
        "amount": amount,
        "turnover": 1.0,
        "pct_chg": round((close / preclose - 1) * 100, 4) if preclose else 0.0,
        "is_st": False,
        "trade_status": "normal",
        "source": "test",
    }


def basic_frame(codes_industries: dict[str, tuple[str, str]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "code": code,
                "name": name,
                "board": "sh" if code.startswith("6") else "cy",
                "industry": industry,
                "list_date": "2020-01-01",
                "out_date": "",
                "is_st": False,
                "source": "test",
            }
            for code, (name, industry) in codes_industries.items()
        ]
    )


@pytest.fixture()
def tmp_db(tmp_path) -> Database:
    db = Database(str(tmp_path / "test.duckdb"))
    db.init_schema()
    return db
