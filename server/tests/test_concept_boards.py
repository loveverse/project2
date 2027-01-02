"""概念板块数据源与题材同步：注入假 akshare，不依赖真实网络。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pandas as pd
import pytest
from typer.testing import CliRunner

from qd.providers import concept_boards
from qd.sync.theme_sync import (
    sync_theme_index,
    sync_theme_members,
    sync_theme_registry,
)

BOARD_COLS = ["theme_code", "theme_name", "source", "member_count"]
MEMBER_COLS = ["code", "name", "theme_code", "theme_name", "source"]
INDEX_COLS = [
    "theme_code", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "turnover", "source", "quality",
]


class FakeAk:
    """最小 akshare 替身：记录调用次数，可指定失败板块。"""

    def __init__(self, boards, members, history, fail_members=(), fail_history=()):
        self._boards = boards
        self._members = members
        self._history = history
        self.fail_members = set(fail_members)
        self.fail_history = set(fail_history)
        self.calls = {"list": 0, "members": 0, "history": 0}

    def stock_board_concept_name_em(self):
        self.calls["list"] += 1
        return self._boards

    def stock_board_concept_cons_em(self, symbol):
        self.calls["members"] += 1
        if symbol in self.fail_members:
            raise RuntimeError(f"成分接口失败: {symbol}")
        return self._members.get(symbol, pd.DataFrame())

    def stock_board_concept_hist_em(self, symbol, period, start_date, end_date, adjust):
        self.calls["history"] += 1
        if symbol in self.fail_history:
            raise RuntimeError(f"指数接口失败: {symbol}")
        return self._history.get(symbol, pd.DataFrame())


def _boards() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"排名": 1, "板块名称": "机器人概念", "板块代码": "BK0490", "上涨家数": 30, "下跌家数": 10},
            {"排名": 2, "板块名称": "", "板块代码": "BK1234", "上涨家数": 5, "下跌家数": 5},
            {"排名": 3, "板块名称": "芯片概念", "板块代码": "", "上涨家数": 8, "下跌家数": 2},
            {"排名": 4, "板块名称": "人工智能", "板块代码": "BK0800", "上涨家数": 20, "下跌家数": 6},
        ]
    )


def _members() -> dict[str, pd.DataFrame]:
    return {
        "机器人概念": pd.DataFrame(
            [
                {"代码": "600001", "名称": "甲公司", "最新价": 10.0, "涨跌幅": 1.2},
                {"代码": "1", "名称": "乙公司", "最新价": 5.0, "涨跌幅": 0.5},
            ]
        ),
        "人工智能": pd.DataFrame(
            [
                {"代码": "000001", "名称": "丙公司", "最新价": 8.0, "涨跌幅": 2.0},
                {"代码": "ABC", "名称": "非法一", "最新价": 3.0, "涨跌幅": 1.0},
                {"代码": "1234567", "名称": "非法二", "最新价": 4.0, "涨跌幅": 1.0},
                {"代码": None, "名称": "非法三", "最新价": 4.0, "涨跌幅": 1.0},
            ]
        ),
    }


def _history() -> dict[str, pd.DataFrame]:
    return {
        "机器人概念": pd.DataFrame(
            [
                {
                    "日期": "2023-01-03", "开盘": 1.0, "收盘": 1.02, "最高": 1.03,
                    "最低": 0.99, "涨跌幅": 2.0, "成交量": 123, "成交额": 1e8,
                    "振幅": 1.5, "换手率": 3.2,
                },
                {
                    "日期": "2023-01-04", "开盘": 1.02, "收盘": 1.05, "最高": 1.06,
                    "最低": 1.01, "涨跌幅": 3.0, "成交量": 200, "成交额": 2e8,
                    "振幅": 2.0, "换手率": 4.0,
                },
            ]
        ),
        "人工智能": pd.DataFrame(
            [
                {
                    "日期": "2023-01-03", "开盘": 2.0, "收盘": 2.1, "最高": 2.2,
                    "最低": 1.95, "涨跌幅": 5.0, "成交量": 300, "成交额": 3e8,
                    "振幅": 3.0, "换手率": 5.0,
                }
            ]
        ),
    }


def _cfg(tmp_path) -> dict:
    return {
        "concept": {
            "enabled": True,
            "history_start": "2023-01-01",
            "max_boards": 0,
            "request_interval": 0.0,
            "retries": 3,
            "cache_dir": str(tmp_path / "concept_cache"),
        }
    }


@pytest.fixture(autouse=True)
def _fast_retry(monkeypatch):
    """重试退避不影响测试时长。"""
    monkeypatch.setattr("qd.providers.base.time.sleep", lambda *_: None)


def _f10_row(code="600001", board="BK0490", name="机器人概念", kind=None):
    return {
        "SECURITY_CODE": code, "SECURITY_NAME_ABBR": "公司",
        "NEW_BOARD_CODE": board, "BOARD_NAME": name, "BOARD_TYPE": kind,
        "SELECTED_BOARD_REASON": "公告披露相关业务",
    }


@pytest.fixture
def f10(monkeypatch):
    pages = [
        [_f10_row(kind="行业"), _f10_row(kind="板块"), _f10_row()],
        [_f10_row("000002", "BK0800", "人工智能"), _f10_row("000003", "BK9999", "失败板块")],
    ]
    calls = []

    def get(client, url, *, params):
        assert params["filter"] == '(IS_HIDE="0")'
        page = params["pageNumber"]
        calls.append(page)
        return httpx.Response(200, request=httpx.Request("GET", url), json={
            "result": {"data": pages[page - 1], "pages": 2, "count": 5},
        })

    monkeypatch.setattr(httpx.Client, "get", get)
    return pages, calls


# ---------------------------------------------------------------------------
# provider
# ---------------------------------------------------------------------------
def test_f10_snapshot_shares_pages_with_member_queries(tmp_path, f10):
    pages, calls = f10
    boards = concept_boards.concept_list(cache_dir=tmp_path)
    assert boards["theme_code"].tolist() == ["BK0490", "BK0800", "BK9999"]
    assert boards["member_count"].tolist() == [1, 1, 1]
    members = concept_boards.concept_members("人工智能", "BK0800", cache_dir=tmp_path)
    assert members["code"].tolist() == ["000002"]
    assert members["reason"].tolist() == ["公告披露相关业务"]
    assert calls == [1, 2]


def test_f10_snapshot_rejects_repeated_or_incomplete_pages(tmp_path, f10):
    pages, calls = f10
    pages[1][1] = pages[0][2]
    with pytest.raises(ValueError, match="重复"):
        concept_boards.concept_snapshot(cache_dir=tmp_path)
    pages[1].pop()
    with pytest.raises(ValueError, match="不完整"):
        concept_boards.concept_snapshot(cache_dir=tmp_path)
    assert not list(tmp_path.glob("*.parquet"))


def test_f10_snapshot_skips_non_trading_identifiers(tmp_path, f10):
    pages, calls = f10
    pages[1][0] = _f10_row("A19082")
    frame = concept_boards.concept_snapshot(cache_dir=tmp_path)
    assert frame["code"].tolist() == ["600001", "000003"]


def test_concept_list_normalize_and_filter(tmp_path):
    ak = FakeAk(_boards(), {}, {})
    frame = concept_boards.concept_list(ak=ak, cache_dir=tmp_path)

    assert list(frame.columns) == BOARD_COLS
    assert len(frame) == 2
    assert frame["theme_code"].tolist() == ["BK0490", "BK0800"]
    assert frame["theme_name"].tolist() == ["机器人概念", "人工智能"]
    assert frame["source"].tolist() == ["eastmoney", "eastmoney"]
    assert frame["member_count"].tolist() == [40, 26]


def test_concept_list_empty(tmp_path):
    ak = FakeAk(pd.DataFrame(), {}, {})
    frame = concept_boards.concept_list(ak=ak, cache_dir=tmp_path)
    assert frame.empty
    assert list(frame.columns) == BOARD_COLS


def test_concept_members_filter_codes(tmp_path):
    ak = FakeAk(_boards(), _members(), {})
    frame = concept_boards.concept_members(
        "人工智能", theme_code="BK0800", ak=ak, cache_dir=tmp_path
    )

    assert list(frame.columns) == MEMBER_COLS
    assert frame["code"].tolist() == ["000001"]
    assert frame["theme_code"].tolist() == ["BK0800"]
    assert frame["theme_name"].tolist() == ["人工智能"]
    assert frame["source"].tolist() == ["eastmoney"]


def test_concept_members_zfill(tmp_path):
    ak = FakeAk(_boards(), _members(), {})
    frame = concept_boards.concept_members(
        "机器人概念", theme_code="BK0490", ak=ak, cache_dir=tmp_path
    )
    assert frame["code"].tolist() == ["600001", "000001"]


def test_concept_members_empty(tmp_path):
    ak = FakeAk(_boards(), {}, {})
    frame = concept_boards.concept_members(
        "不存在的板块", theme_code="BK9999", ak=ak, cache_dir=tmp_path
    )
    assert frame.empty
    assert list(frame.columns) == MEMBER_COLS


def test_concept_history_normalize(tmp_path):
    ak = FakeAk(_boards(), {}, _history())
    frame = concept_boards.concept_history(
        "机器人概念", "2023-01-01", "2023-01-31", theme_code="BK0490",
        ak=ak, cache_dir=tmp_path,
    )

    assert list(frame.columns) == INDEX_COLS
    assert frame["date"].tolist() == ["2023-01-03", "2023-01-04"]
    assert frame["close"].tolist() == [1.02, 1.05]
    assert frame["pct_chg"].tolist() == [2.0, 3.0]
    assert frame["amount"].tolist() == [1e8, 2e8]
    assert frame["turnover"].tolist() == [3.2, 4.0]
    assert frame["theme_code"].tolist() == ["BK0490", "BK0490"]
    assert frame["source"].tolist() == ["eastmoney", "eastmoney"]
    assert frame["quality"].tolist() == ["official", "official"]


def test_concept_history_accepts_dash_free_dates(tmp_path):
    raw = pd.DataFrame(
        [
            {
                "日期": "20230103", "开盘": 1.0, "收盘": 1.1, "最高": 1.2,
                "最低": 0.9, "涨跌幅": 1.0, "成交额": 1e7, "换手率": 1.0,
            }
        ]
    )
    ak = FakeAk(_boards(), {}, {"机器人概念": raw})
    frame = concept_boards.concept_history(
        "机器人概念", "2023-01-01", "2023-01-31", theme_code="BK0490",
        ak=ak, cache_dir=tmp_path,
    )
    assert frame["date"].tolist() == ["2023-01-03"]


def test_concept_history_empty(tmp_path):
    ak = FakeAk(_boards(), {}, {})
    frame = concept_boards.concept_history(
        "机器人概念", "2023-01-01", "2023-01-31", theme_code="BK0490",
        ak=ak, cache_dir=tmp_path,
    )
    assert frame.empty
    assert list(frame.columns) == INDEX_COLS


def test_concept_members_cache_hit(tmp_path):
    ak = FakeAk(_boards(), _members(), {})
    first = concept_boards.concept_members(
        "机器人概念", theme_code="BK0490", ak=ak, cache_dir=tmp_path
    )
    second = concept_boards.concept_members(
        "机器人概念", theme_code="BK0490", ak=ak, cache_dir=tmp_path
    )
    assert ak.calls["members"] == 1
    assert first.equals(second)


# ---------------------------------------------------------------------------
# sync
# ---------------------------------------------------------------------------
def _fake_ak() -> FakeAk:
    boards = pd.DataFrame(
        [
            {"板块名称": "机器人概念", "板块代码": "BK0490", "上涨家数": 30, "下跌家数": 1},
            {"板块名称": "人工智能", "板块代码": "BK0800", "上涨家数": 20, "下跌家数": 2},
            {"板块名称": "失败板块", "板块代码": "BK9999", "上涨家数": 8, "下跌家数": 0},
        ]
    )
    members = {
        "机器人概念": pd.DataFrame(
            [{"代码": "600001", "名称": "甲公司"}, {"代码": "000002", "名称": "乙公司"}]
        ),
        "人工智能": pd.DataFrame([{"代码": "000003", "名称": "丙公司"}]),
    }
    history = {
        "机器人概念": pd.DataFrame(
            [
                {"日期": "2023-01-03", "开盘": 1.0, "收盘": 1.02, "最高": 1.03,
                 "最低": 0.99, "涨跌幅": 2.0, "成交额": 1e8, "换手率": 3.2},
                {"日期": "2023-01-04", "开盘": 1.02, "收盘": 1.05, "最高": 1.06,
                 "最低": 1.01, "涨跌幅": 3.0, "成交额": 2e8, "换手率": 4.0},
            ]
        ),
        "人工智能": pd.DataFrame(
            [
                {"日期": "2023-01-03", "开盘": 2.0, "收盘": 2.1, "最高": 2.2,
                 "最低": 1.95, "涨跌幅": 5.0, "成交额": 3e8, "换手率": 5.0},
            ]
        ),
    }
    return FakeAk(
        boards, members, history,
        fail_members={"失败板块"}, fail_history={"失败板块"},
    )


def test_sync_theme_registry_idempotent(tmp_db, tmp_path):
    cfg = _cfg(tmp_path)
    ak = _fake_ak()

    assert sync_theme_registry(tmp_db, cfg, ak=ak) == 3
    assert tmp_db.count("theme_registry") == 3
    # 同日缓存命中，不再请求网络
    assert sync_theme_registry(tmp_db, cfg, ak=ak) == 3
    assert ak.calls["list"] == 1
    assert tmp_db.count("theme_registry") == 3

    rows = tmp_db.query("SELECT theme_code, is_active FROM theme_registry ORDER BY theme_code")
    assert rows["theme_code"].tolist() == ["BK0490", "BK0800", "BK9999"]
    assert rows["is_active"].tolist() == [True, True, True]


def test_sync_theme_registry_filters_broad_boards(tmp_db, tmp_path):
    cfg = _cfg(tmp_path)
    cfg["concept"].update(
        {
            "min_members": 8,
            "max_members": 1000,
            "exclude_keywords": ["融资融券", "深股通", "机构", "基金", "小盘", "ST", "昨日"],
        }
    )
    boards = pd.DataFrame(
        [
            {"板块名称": "机器人概念", "板块代码": "BK0500", "上涨家数": 30, "下跌家数": 10},
            {"板块名称": "边界概念", "板块代码": "BK0501", "上涨家数": 950, "下跌家数": 50},
            {"板块名称": "融资融券", "板块代码": "BK0502", "上涨家数": 3800, "下跌家数": 90},
            {"板块名称": "深股通", "板块代码": "BK0503", "上涨家数": 1800, "下跌家数": 93},
            {"板块名称": "小盘股", "板块代码": "BK0504", "上涨家数": 900, "下跌家数": 100},
            {"板块名称": "机构重仓", "板块代码": "BK0505", "上涨家数": 900, "下跌家数": 600},
            {"板块名称": "冷门概念", "板块代码": "BK0506", "上涨家数": 3, "下跌家数": 2},
            {"板块名称": "ST板块", "板块代码": "BK0507", "上涨家数": 12, "下跌家数": 2},
            {"板块名称": "昨日高振幅", "板块代码": "BK0508", "上涨家数": 700, "下跌家数": 385},
            {"板块名称": "超界概念", "板块代码": "BK0509", "上涨家数": 951, "下跌家数": 50},
        ]
    )
    ak = FakeAk(boards, {}, {})

    assert sync_theme_registry(tmp_db, cfg, ak=ak) == 10
    rows = tmp_db.query("SELECT theme_code, is_active FROM theme_registry ORDER BY theme_code")
    active = rows[rows["is_active"]]["theme_code"].tolist()
    assert active == ["BK0500", "BK0501"]
    assert rows["is_active"].sum() == 2


def test_sync_theme_members_idempotent_and_continue_on_failure(tmp_db, tmp_path):
    cfg = _cfg(tmp_path)
    ak = _fake_ak()
    sync_theme_registry(tmp_db, cfg, ak=ak)

    assert sync_theme_members(tmp_db, cfg, ak=ak) == 3
    assert tmp_db.count("stock_theme_membership") == 3

    rows = tmp_db.query(
        "SELECT code, theme_code, is_primary, quality FROM stock_theme_membership"
    )
    assert set(rows["code"].tolist()) == {"600001", "000002", "000003"}
    assert rows["is_primary"].tolist() == [False, False, False]
    assert set(rows["quality"].tolist()) == {"snapshot"}
    from qd.utils.calendar import now_cn

    as_of = tmp_db.query("SELECT DISTINCT as_of FROM stock_theme_membership")
    assert as_of["as_of"].tolist() == [now_cn().date().isoformat()]
    # 失败板块的 code 未被写入，其余板块正常继续
    assert "BK9999" not in rows["theme_code"].tolist()

    assert sync_theme_members(tmp_db, cfg, ak=ak) == 3
    assert tmp_db.count("stock_theme_membership") == 3


def test_sync_theme_members_limit(tmp_db, tmp_path):
    cfg = _cfg(tmp_path)
    ak = _fake_ak()
    sync_theme_registry(tmp_db, cfg, ak=ak)

    assert sync_theme_members(tmp_db, cfg, ak=ak, limit=1) == 2
    assert tmp_db.count("stock_theme_membership") == 2


def test_sync_all_members_replaces_only_successful_snapshots(tmp_db, tmp_path, f10):
    cfg = _cfg(tmp_path)
    sync_theme_registry(tmp_db, cfg)
    assert sync_theme_members(tmp_db, cfg) == 0  # 每块仅 1 只，默认过滤
    tmp_db.execute(
        "INSERT INTO stock_theme_membership (code, theme_code, source) VALUES "
        "('600099', 'BK0490', 'eastmoney'), ('600089', 'BK0800', 'eastmoney'), "
        "('000002', 'BK0800', 'custom')"
    )
    # BK0800 写入和另一数据源主键冲突，须回滚此前的删除且继续后续板块。
    progress = []
    assert sync_theme_members(tmp_db, cfg, include_inactive=True, progress=progress.append) == 2
    assert progress[-1] == {"done": 3, "total": 3, "failed": 1}
    rows = tmp_db.query("SELECT * FROM stock_theme_membership ORDER BY theme_code, code")
    assert rows["code"].tolist() == ["600001", "000002", "600089", "000003"]
    assert rows.iloc[0]["concept_reason"] == "公告披露相关业务"


def test_sync_theme_index_idempotent_and_collect_failed(tmp_db, tmp_path):
    cfg = _cfg(tmp_path)
    ak = _fake_ak()
    sync_theme_registry(tmp_db, cfg, ak=ak)

    result = sync_theme_index(
        tmp_db, cfg, start="2023-01-01", end="2023-01-31", ak=ak
    )
    assert result["written"] == 3
    assert result["boards"] == 3
    assert result["failed"] == ["失败板块"]
    assert tmp_db.count("theme_index_daily") == 3

    again = sync_theme_index(
        tmp_db, cfg, start="2023-01-01", end="2023-01-31", ak=ak
    )
    # 命中同日/同区间缓存，仍返回同样的写入行数且表行数不变
    assert again["written"] == 3
    assert tmp_db.count("theme_index_daily") == 3

    rows = tmp_db.query(
        "SELECT theme_code, date, close, source, quality FROM theme_index_daily ORDER BY theme_code, date"
    )
    assert rows["theme_code"].tolist() == ["BK0490", "BK0490", "BK0800"]
    assert rows["date"].tolist() == ["2023-01-03", "2023-01-04", "2023-01-03"]
    assert rows["source"].tolist() == ["eastmoney"] * 3
    assert rows["quality"].tolist() == ["official"] * 3


def test_sync_theme_index_only_active_and_max_boards(tmp_db, tmp_path):
    cfg = _cfg(tmp_path)
    cfg["concept"]["max_boards"] = 1
    ak = _fake_ak()
    sync_theme_registry(tmp_db, cfg, ak=ak)

    result = sync_theme_index(tmp_db, cfg, start="2023-01-01", end="2023-01-31", ak=ak)
    assert result["boards"] == 1
    assert result["written"] == 2

    tmp_db.execute("UPDATE theme_registry SET is_active = FALSE WHERE theme_code = 'BK0800'")
    cfg["concept"]["max_boards"] = 0
    result = sync_theme_index(
        tmp_db, cfg, start="2023-01-01", end="2023-01-31",
        max_boards=0, only_active=True, ak=ak,
    )
    assert result["boards"] == 2
    assert "BK9999" in tmp_db.query(
        "SELECT theme_code FROM theme_registry WHERE is_active = TRUE"
    )["theme_code"].tolist()


# ---------------------------------------------------------------------------
# CLI（不实际联网）
# ---------------------------------------------------------------------------
def test_cli_sync_themes_offline(tmp_db, tmp_path, monkeypatch, f10):
    from qd import cli

    cfg = _cfg(tmp_path)
    cfg["concept"]["min_members"] = 1
    monkeypatch.setattr(cli, "_db", lambda: (cfg, tmp_db))

    runner = CliRunner()
    result = runner.invoke(cli.app, ["sync-themes"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload == {"registry": 3, "members": 3}
    assert tmp_db.count("stock_theme_membership") == 3


def test_cli_sync_theme_index_offline(tmp_db, tmp_path, monkeypatch, f10):
    from qd import cli

    cfg = _cfg(tmp_path)
    cfg["concept"]["min_members"] = 1
    monkeypatch.setattr(cli, "_db", lambda: (cfg, tmp_db))
    monkeypatch.setattr(concept_boards, "_ak_module", lambda ak=None: _fake_ak())

    runner = CliRunner()
    assert runner.invoke(cli.app, ["sync-themes"]).exit_code == 0
    result = runner.invoke(
        cli.app,
        ["sync-theme-index", "--start", "2023-01-01", "--end", "2023-01-31"],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["written"] == 3
    assert payload["boards"] == 3
    assert payload["failed"] == ["失败板块"]


def test_cli_sync_theme_index_defaults_only_active(tmp_db, tmp_path, monkeypatch):
    from qd import cli
    from qd.sync import theme_sync

    captured: dict = {}

    def fake_run(db, cfg, **kwargs):
        captured.update(kwargs)
        return {"written": 0, "boards": 0, "failed": []}

    monkeypatch.setattr(cli, "_db", lambda: (_cfg(tmp_path), tmp_db))
    monkeypatch.setattr(theme_sync, "sync_theme_index", fake_run)

    runner = CliRunner()
    result = runner.invoke(cli.app, ["sync-theme-index"])
    assert result.exit_code == 0, result.output
    assert captured["only_active"] is True


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def test_concept_config_defaults_and_absolutized(monkeypatch):
    from qd.config import load_config

    monkeypatch.delenv("QD_DB_PATH", raising=False)
    cfg = load_config()
    assert cfg["concept"]["enabled"] is True
    assert cfg["concept"]["history_start"] == "2023-01-01"
    assert cfg["concept"]["max_boards"] == 0
    assert cfg["concept"]["min_members"] == 8
    assert cfg["concept"]["max_members"] == 1000
    assert "融资融券" in cfg["concept"]["exclude_keywords"]
    assert Path(cfg["concept"]["cache_dir"]).is_absolute()
    assert Path(cfg["concept"]["cache_dir"]).name == "concept_boards"
