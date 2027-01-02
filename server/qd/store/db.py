"""DuckDB 连接、迁移与批量写入。"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb
import pandas as pd

_SCHEMA = Path(__file__).with_name("schema.sql")

# 旧库升级用：CREATE TABLE IF NOT EXISTS 不会补列，需按 duckdb_columns() 逐列迁移
_COLUMN_MIGRATIONS: dict[str, dict[str, str]] = {
    "stock_theme_membership": {"concept_reason": "VARCHAR"},
    "signals": {
        "entry_mode": "VARCHAR",
        "trigger_low": "DOUBLE",
        "trigger_high": "DOUBLE",
        "shares": "INTEGER",
        "risk_amount": "DOUBLE",
        "invalidation_json": "VARCHAR",
        "capital_source": "VARCHAR",
        "position_hint": "DOUBLE",
        "boards": "INTEGER",
        "theme_state": "VARCHAR",
        "fallback_json": "VARCHAR",
        "setup": "VARCHAR",
        "identities": "VARCHAR",
        "primary_identity": "VARCHAR",
        "dragon_state": "VARCHAR",
        "exit_hint": "VARCHAR",
        "take_profit_mode": "VARCHAR",
        "reg_state": "VARCHAR",
        "is_black_room": "BOOLEAN",
        "anchor_warning": "VARCHAR",
        "anchor_health": "VARCHAR",
        "score_json": "VARCHAR",
    },
    "auction_decisions": {
        "fallback_json": "VARCHAR",
    },
    "stock_limit_reason": {
        "event_bonus": "INTEGER",
    },
    "theme_strength_daily": {
        "zt_20cm": "INTEGER",
        "leader_mode": "VARCHAR",
        "cycle_leader_code": "VARCHAR",
        "cycle_leader_name": "VARCHAR",
        "cycle_leader_peak_boards": "INTEGER",
        "leader_reg_state": "VARCHAR",
        "anchor_health": "VARCHAR",
    },
    "theme_role_daily": {
        "cycle_id": "VARCHAR",
        "cycle_start_date": "VARCHAR",
        "role_event": "VARCHAR",
        "theme_launch_date": "VARCHAR",
        "appear_date": "VARCHAR",
        "appear_lag": "INTEGER",
        "appear_phase": "VARCHAR",
        "leader_divergence_date": "VARCHAR",
        "is_launch_leader": "BOOLEAN",
        "is_supplement": "BOOLEAN",
        "height_exceeds_incumbent": "BOOLEAN",
        "cycle_peak_boards": "INTEGER",
        "cycle_zt_count": "INTEGER",
        "cycle_dt_count": "INTEGER",
        "cycle_dt_pre_reg": "INTEGER",
        "cycle_first_zt_date": "VARCHAR",
        "cycle_max_drawdown": "DOUBLE",
        "is_arbitrage": "BOOLEAN",
        "incumbent_code": "VARCHAR",
        "incumbent_peak_boards": "INTEGER",
    },
    "theme_dragon_daily": {
        "score": "DOUBLE",
        "leader_state": "VARCHAR",
        "score_json": "VARCHAR",
        "appear_date": "VARCHAR",
        "appear_phase": "VARCHAR",
        "cycle_peak_boards": "INTEGER",
        "cycle_zt_count": "INTEGER",
        "cycle_dt_pre_reg": "INTEGER",
        "reg_state": "VARCHAR",
        "is_black_room": "BOOLEAN",
        "trade_forbidden": "BOOLEAN",
    },
    "stock_identity_daily": {
        "reg_state": "VARCHAR",
        "is_black_room": "BOOLEAN",
        "black_room_until": "VARCHAR",
        "trade_forbidden": "BOOLEAN",
        "cycle_peak_boards": "INTEGER",
        "cycle_zt_count": "INTEGER",
        "cycle_dt_count": "INTEGER",
        "cycle_dt_pre_reg": "INTEGER",
        "is_arbitrage": "BOOLEAN",
        "appear_date": "VARCHAR",
        "appear_phase": "VARCHAR",
        "is_supplement": "BOOLEAN",
        "is_launch_leader": "BOOLEAN",
        "leader_divergence_date": "VARCHAR",
        "anchor_health": "VARCHAR",
        "next_zt_severe": "BOOLEAN",
        "next_zt_reason": "VARCHAR",
    },
    "stock_regulation_daily": {
        "is_severe_down": "BOOLEAN",
        "severe_direction": "VARCHAR",
        "is_watch": "BOOLEAN",
        "reg_reason": "VARCHAR",
        "reg_source": "VARCHAR",
        "next_zt_severe": "BOOLEAN",
        "next_zt_reason": "VARCHAR",
        "next_zt_dev10": "DOUBLE",
        "next_zt_dev30": "DOUBLE",
        "next_zt_abn_count": "INTEGER",
    },
    "leader_lifecycle_daily": {
        "identities": "VARCHAR",
        "dragon_state": "VARCHAR",
        "theme_ended": "BOOLEAN",
        "exit_hint": "VARCHAR",
    },
    "backtest_trades": {
        "theme_tier": "VARCHAR",
        "role": "VARCHAR",
        "theme_confidence": "VARCHAR",
        "setup": "VARCHAR",
        "setup_family": "VARCHAR",
        "mainline_locked": "BOOLEAN",
        "identities": "VARCHAR",
        "dragon_state": "VARCHAR",
        "exit_hint": "VARCHAR",
        "fills_json": "VARCHAR",
        "buy_reason": "VARCHAR",
    },
    "theme_daily": {
        "zt_1_ratio": "DOUBLE",
        "theme_days": "INTEGER",
        "theme_state": "VARCHAR",
        "breadth_score": "DOUBLE",
        "persistence_score": "DOUBLE",
        "theme_code": "VARCHAR",
        "theme_source": "VARCHAR",
        "quality": "VARCHAR",
        "cycle_stage": "VARCHAR",
        "cycle_score": "DOUBLE",
        "cycle_days": "INTEGER",
        "heat_pct": "DOUBLE",
        "rs_5d": "DOUBLE",
        "rs_10d": "DOUBLE",
        "rs_20d": "DOUBLE",
        "leader_state": "VARCHAR",
        "catch_up_count": "INTEGER",
        "theme_amount": "DOUBLE",
        "breadth_up": "INTEGER",
        "breadth_down": "INTEGER",
        "index_close": "DOUBLE",
        "index_pct": "DOUBLE",
        "confidence": "DOUBLE",
        "evidence_json": "VARCHAR",
    },
    "market_daily": {
        "theme_regime": "VARCHAR",
        "mainline_theme": "VARCHAR",
        "mainline_state": "VARCHAR",
        "first_board_ratio": "DOUBLE",
        "rotation_flag": "BOOLEAN",
        "concept_regime": "VARCHAR",
        "concept_mainline_theme": "VARCHAR",
        "concept_rotation_flag": "BOOLEAN",
        "reason_mainline_theme": "VARCHAR",
        "reason_regime": "VARCHAR",
        "reason_confidence": "VARCHAR",
    },
    "stock_daily_features": {
        "official_seal_amount": "DOUBLE",
        "official_first_seal": "VARCHAR",
        "official_boards": "INTEGER",
        "official_broken_times": "INTEGER",
        "pool_quality": "VARCHAR",
        "theme_primary": "VARCHAR",
    },
    "zb_pool": {"quality": "VARCHAR"},
    "dt_pool": {"quality": "VARCHAR"},
    "prev_zt_pool": {"quality": "VARCHAR"},
    "strong_pool": {"quality": "VARCHAR"},
    "intraday_market": {
        "source": "VARCHAR", "expected": "INTEGER", "repaired": "INTEGER",
        "missing": "INTEGER", "quote_count": "INTEGER",
    },
    "intraday_quotes": {key: "DOUBLE" for key in ("open", "high", "low", "preclose", "volume")},
    "intraday_theme": {
        "intraday_estimate": "BOOLEAN",
        "confidence": "VARCHAR",
    },
    "backtest_runs": {
        "strategy_profile": "VARCHAR",
        "strategy_version": "VARCHAR",
    },
}


class Database:
    def __init__(self, path: str):
        self.path = str(path)
        self._lock = threading.RLock()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    def connect(self, read_only: bool = False) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(self.path, read_only=read_only)

    @contextmanager
    def transaction(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """多表原子写入。事务内所有读写须使用同一连接。"""
        with self._lock, self.connect() as conn:
            conn.begin()
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()

    def init_schema(self) -> None:
        with self._lock, self.connect() as conn:
            conn.execute(_SCHEMA.read_text(encoding="utf-8"))
            self._migrate_columns(conn)
            # 派生表 anchor_history 后期补充了主键；旧库自动重建（可由特征流水线重算）
            try:
                cons = conn.execute(
                    "SELECT constraint_type FROM duckdb_constraints() WHERE table_name = 'anchor_history'"
                ).df()
                if cons.empty or "PRIMARY KEY" not in set(cons["constraint_type"].astype(str)):
                    conn.execute("DROP TABLE anchor_history")
                    conn.execute(_SCHEMA.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 迁移失败不阻塞启动
                pass

    @staticmethod
    def _migrate_columns(conn: duckdb.DuckDBPyConnection) -> None:
        """幂等补列：旧库升级后 signals 可直接写入新增的可执行字段。"""
        for table, columns in _COLUMN_MIGRATIONS.items():
            try:
                existing = conn.execute(
                    "SELECT column_name FROM duckdb_columns() WHERE table_name = ?", (table,)
                ).df()
            except Exception:  # noqa: BLE001 - 表尚未存在时交给 schema 创建
                continue
            names = set(existing["column_name"].astype(str)) if not existing.empty else set()
            for name, dtype in columns.items():
                if name in names:
                    continue
                conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {dtype}")

    def execute(self, sql: str, params: Iterable | None = None) -> None:
        with self._lock, self.connect() as conn:
            conn.execute(sql, list(params) if params else None)

    def query(self, sql: str, params: Iterable | None = None) -> pd.DataFrame:
        # 同一进程内 DuckDB 不允许读写连接同时存在不同配置，读查询与写入共用锁串行
        with self._lock, self.connect(read_only=True) as conn:
            return conn.execute(sql, list(params) if params else None).df()

    def upsert(self, table: str, df: pd.DataFrame, columns: list[str] | None = None) -> int:
        if df is None or df.empty:
            return 0
        cols = columns or list(df.columns)
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise ValueError(f"{table} 缺少列: {missing}")
        frame = df[cols].copy()
        frame = frame.where(pd.notna(frame), None)
        with self._lock, self.connect() as conn:
            conn.register("_upsert_df", frame)
            placeholders = ", ".join(cols)
            conn.execute(f"INSERT OR REPLACE INTO {table} ({placeholders}) SELECT {placeholders} FROM _upsert_df")
            conn.unregister("_upsert_df")
        return len(frame)

    def insert(self, table: str, df: pd.DataFrame, columns: list[str] | None = None) -> int:
        """无主键表（如 auction_snapshots）的批量插入；重复由调用方先清理。"""
        if df is None or df.empty:
            return 0
        cols = columns or list(df.columns)
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise ValueError(f"{table} 缺少列: {missing}")
        frame = df[cols].copy()
        frame = frame.where(pd.notna(frame), None)
        with self._lock, self.connect() as conn:
            conn.register("_insert_df", frame)
            placeholders = ", ".join(cols)
            conn.execute(f"INSERT INTO {table} ({placeholders}) SELECT {placeholders} FROM _insert_df")
            conn.unregister("_insert_df")
        return len(frame)

    def count(self, table: str) -> int:
        try:
            return int(self.query(f"SELECT COUNT(*) AS n FROM {table}").iloc[0]["n"])
        except Exception:
            return 0

    def set_state(self, key: str, value: str, updated_at: str) -> None:
        self.execute(
            "INSERT OR REPLACE INTO sync_state (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, updated_at),
        )

    def get_state(self, key: str) -> str | None:
        try:
            df = self.query("SELECT value FROM sync_state WHERE key = ?", (key,))
            return None if df.empty else str(df.iloc[0]["value"])
        except Exception:
            return None


_DB: Database | None = None
_DB_LOCK = threading.Lock()


def get_db(path: str | None = None) -> Database:
    global _DB
    if _DB is None or (path and path != _DB.path):
        with _DB_LOCK:
            if _DB is None or (path and path != _DB.path):
                from qd.config import load_config

                cfg = load_config()
                _DB = Database(path or cfg["app"]["db_path"])
    return _DB
