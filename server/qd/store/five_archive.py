"""只读的沪深五分钟历史分区。每次回测固定一份清单，至多缓存一个交易日。"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
from collections import defaultdict
from functools import cached_property
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from qd.config import load_config
from qd.store.daily_archive import _path
from qd.utils.symbols import normalize_code


class ArchiveError(ValueError):
    """数据未就绪或校验失败，不能作为空交易日参与回测。"""


def archive_root(config=None) -> Path | None:
    app = (config or {}).get("app", {})
    if not app.get("reports_dir") and "five_root" not in app:
        app = load_config()["app"]
    root = app.get("five_root")
    if root is False:
        return None
    if root:
        return Path(root)
    return Path(app["reports_dir"]) / "hs-5m" / "backfill-2026"


def _checked(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ArchiveError(f"校验不通过 {path.name}，请重新运行 five-backfill 和 five-review")
    return data


class FiveArchive:
    def __init__(self, root: Path):
        self.root = root
        self._cached = None

    @cached_property
    def _snapshot(self):
        try:
            check = json.loads((self.root / "cross-check.json").read_bytes())
            meta = json.loads(_checked(self.root / "candidate.json", check["candidate_sha256"]))
            if (
                meta["version"] != 1
                or meta["frequency"] != 5
                or meta["timezone"] != "Asia/Shanghai"
                or not meta["summary"]["coverage_complete"]
            ):
                raise ArchiveError("五分钟归档格式或交易时段覆盖异常")
            raw = _checked(self.root / "unresolved.csv", check["unresolved_sha256"])
            excluded = defaultdict(set)
            for row in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
                code, day = row["code"], row["date"]
                if day not in meta["partitions"] or normalize_code(code) != code or not code:
                    raise ArchiveError("五分钟异常清单的股票或日期无效")
                excluded[day].add(code)
            count = sum(check["exceptions"].get(k, 0) for k in ("unresolved", "missing_reference"))
            if sum(map(len, excluded.values())) != count:
                raise ArchiveError("五分钟异常清单数量不符")
            return meta, dict(excluded)
        except ArchiveError:
            raise
        except (OSError, KeyError, TypeError, ValueError, csv.Error) as exc:
            raise ArchiveError("五分钟归档未完成复核，请运行 five-review --offline") from exc

    @cached_property
    def dates(self):
        return tuple(sorted(self._snapshot[0]["partitions"]))

    def excluded(self, day):
        return frozenset(self._snapshot[1].get(day, ()))

    def _day(self, day: str, code: str | None = None) -> pa.Table:
        if self._cached is not None and self._cached[0] == (day, code):
            return self._cached[1]
        if day not in self.dates:
            raise ArchiveError(f"五分钟归档未覆盖 {day}")
        self._cached = None
        try:
            part = self._snapshot[0]["partitions"][day]["candidate"]
            path = self.root / part["path"]
            if (
                part["path"] != _path("candidate", day, part["sha256"])
                or path.is_symlink()
                or path.parent.is_symlink()
                or path.stat().st_size != part["bytes"]
            ):
                raise ArchiveError(f"五分钟分区无效 {day}")
            data = _checked(path, part["sha256"])
            table = pq.ParquetFile(pa.BufferReader(data)).read()
            if len(table) != part["rows"] or pc.unique(table["date"]).to_pylist() != [day]:
                raise ArchiveError(f"五分钟分区日期或行数不符 {day}")
            # 单股查询先过滤再做十进制价格转换，避免为每页转换全市场价格。
            if code is not None:
                table = table.filter(pc.equal(table["code"], code))
            blocked = self.excluded(day)
            if blocked:
                table = table.filter(pc.invert(pc.is_in(table["code"], value_set=pa.array(sorted(blocked)))))
            for name in ("open", "high", "low", "close"):
                idx = table.schema.get_field_index(name)
                table = table.set_column(idx, name, pc.round(pc.cast(table[name], pa.float64()), ndigits=6))
        except ArchiveError:
            raise
        except (OSError, KeyError, TypeError, ValueError, pa.ArrowException) as exc:
            raise ArchiveError(f"无法读取五分钟分区 {day}") from exc
        self._cached = ((day, code), table)
        return table

    def read(self, day: str, as_of: str, code: str | None = None) -> pd.DataFrame:
        """按上海时间读取当天已关闭的区间，保留零量标记。返回副本，不共享可变数据。"""
        try:
            clock = dt.time.fromisoformat(as_of)
            if clock.tzinfo is not None:
                raise ValueError
            cutoff = dt.datetime.combine(dt.date.fromisoformat(day), clock)
        except (ValueError, TypeError) as exc:
            raise ValueError("需要交易日期和上海本地时间，例如 10:02") from exc
        table = self._day(day, normalize_code(code) if code is not None else None)
        if clock < dt.time(15):
            table = table.filter(pc.less_equal(table["ts"], cutoff))
        frame = table.to_pandas()
        frame["has_volume"] = frame.volume.gt(0)
        return frame


def resample_stock(bars: pd.DataFrame, period: int) -> pd.DataFrame:
    """单股单日聚合。各周期整除半天，午休前后的分钟不会落入同一根。"""
    if period not in (5, 15, 30, 60):
        raise ValueError("历史分钟周期仅支持 5/15/30/60")
    if bars.empty:
        return bars
    if len(bars) != 48:
        raise ArchiveError("单股五分钟交易时段不完整")
    frame = bars.copy()
    if period != 5:
        for col in ("open", "high", "low"):
            frame[col] = frame[col].where(frame.has_volume)
        frame = frame.groupby(frame.index // (period // 5), sort=True).agg(
            ts=("ts", "last"),
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            amount=("amount", "sum"),
        )
        for col in ("open", "high", "low"):
            frame[col] = frame[col].fillna(frame.close)
        frame["high"] = frame[["high", "close"]].max(axis=1)
        frame["low"] = frame[["low", "close"]].min(axis=1)
    volume = frame.volume.cumsum()
    frame["avg_price"] = (frame.amount.cumsum() / volume.where(volume.gt(0))).fillna(0)
    frame["ts"] = frame.ts.dt.strftime("%Y-%m-%d %H:%M:%S")
    return frame


def archive_status(config=None) -> dict:
    root = archive_root(config)
    if not root or not (root / "candidate.json").is_file():
        return {"available": False, "reason": "未配置本地 5 分钟归档"}
    try:
        archive = FiveArchive(root)
        dates = archive.dates
        meta, excluded = archive._snapshot
        total = sum(record["candidate"]["rows"] for record in meta["partitions"].values())
        skipped = sum(map(len, excluded.values()))
        if not dates or len(dates) != meta["days"] or total != meta["summary"]["rows"]:
            raise ArchiveError("五分钟归档清单不完整")
        for day in dates:
            part = meta["partitions"][day]["candidate"]
            path = root / _path("candidate", day, part["sha256"])
            if (
                part["path"] != path.relative_to(root).as_posix()
                or path.is_symlink()
                or path.parent.is_symlink()
                or not path.is_file()
                or path.stat().st_size != part["bytes"]
            ):
                raise ArchiveError(f"缺少或损坏的五分钟分区 {day}")
        return {
            "available": True,
            "start": dates[0],
            "end": dates[-1],
            "days": len(dates),
            "codes": meta["summary"]["codes"],
            "rows": total,
            "excluded_stock_days": skipped,
            "usable_rows": total - skipped * 48,
        }
    except (ArchiveError, KeyError, OSError, TypeError) as exc:
        return {"available": False, "reason": str(exc)}
