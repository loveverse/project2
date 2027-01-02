"""东财概念板块数据源：板块列表、当前成分、板块指数日线（带本地 parquet 缓存）。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import httpx
import pandas as pd

from qd.logging import get_logger
from qd.providers.base import retry, to_float, to_int
from qd.utils.calendar import now_cn

log = get_logger("providers.concept_boards")

LIST_COLS = ["theme_code", "theme_name", "source", "member_count"]
MEMBER_COLS = ["code", "name", "theme_code", "theme_name", "source"]
INDEX_COLS = [
    "theme_code", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "turnover", "source", "quality",
]

DEFAULT_CACHE_DIR = "data/cache/concept_boards"


def _ak_module(ak=None):
    """允许测试注入假 akshare；默认导入真实模块（不在导入时联网）。"""
    if ak is not None:
        return ak
    import akshare as akshare

    return akshare


def _col(df: pd.DataFrame, *keys: str) -> str | None:
    """先精确匹配列名，再退化到包含匹配，兼容不同 akshare 版本。"""
    for key in keys:
        if key in df.columns:
            return key
    for key in keys:
        for col in df.columns:
            if key in str(col):
                return col
    return None


def _text(series: pd.Series) -> pd.Series:
    return series.map(lambda v: "" if pd.isna(v) else str(v).strip())


def _num(frame: pd.DataFrame, col: str | None, default: float = 0.0) -> pd.Series:
    if col is None:
        return pd.Series(default, index=frame.index, dtype="float64")
    return frame[col].map(to_float)


def _normalize_code(value) -> str:
    """成分代码归一为 6 位数字；非纯数字或超长代码返回空串。"""
    text = "" if pd.isna(value) else str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if not text.isdigit():
        return ""
    text = text.zfill(6)
    return text if len(text) == 6 else ""


def _resolve_cache_dir(cache_dir: str | Path | None) -> Path:
    path = Path(cache_dir or DEFAULT_CACHE_DIR)
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def _safe_key(text: str) -> str:
    """缓存文件名只用 ASCII；中文主题名改用稳定 hash，避免跨平台文件名问题。"""
    cleaned = re.sub(r"[^0-9A-Za-z_-]", "", str(text))
    if cleaned and len(cleaned) <= 40:
        return cleaned
    return "h" + hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:16]


def _cache_file(cache_dir: str | Path | None, name: str) -> Path:
    return _resolve_cache_dir(cache_dir) / f"{name}.parquet"


def _read_cache(path: Path, force: bool) -> pd.DataFrame | None:
    if force or not path.exists():
        return None
    try:
        frame = pd.read_parquet(path)
    except Exception as exc:  # noqa: BLE001 - 缓存损坏时回退到网络
        log.warning("概念板块缓存读取失败 %s: %s", path, exc)
        return None
    return frame if isinstance(frame, pd.DataFrame) and not frame.empty else None


def _write_cache(path: Path, frame: pd.DataFrame) -> None:
    if frame is None or frame.empty:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(path, index=False)
    except Exception as exc:  # noqa: BLE001 - 缓存失败不影响主流程
        log.warning("概念板块缓存写入失败 %s: %s", path, exc)


@retry(times=3, delay=0.5)
def _fetch_page(client: httpx.Client, page: int) -> dict:
    response = client.get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        params={
            "reportName": "RPT_F10_CORETHEME_BOARDTYPE",
            "columns": (
                "SECURITY_CODE,SECURITY_NAME_ABBR,NEW_BOARD_CODE,BOARD_NAME,"
                "BOARD_TYPE,SELECTED_BOARD_REASON"
            ),
            "filter": '(IS_HIDE="0")',
            "sortColumns": "NEW_BOARD_CODE,SECURITY_CODE",
            "sortTypes": "1,1",
            "pageSize": 5000, "pageNumber": page,
        },
    )
    response.raise_for_status()
    result = response.json().get("result") or {}
    if not result.get("data") or not result.get("pages") or not result.get("count"):
        raise ValueError(f"东财所属板块第 {page} 页为空")
    return result


def concept_snapshot(cache_dir: str | Path | None = None, force: bool = False) -> pd.DataFrame:
    """一次拉取东财 F10 所属板块，避免数百次逐板块请求及跨页重复、漏股。"""
    path = _cache_file(cache_dir, f"f10_{now_cn().date():%Y%m%d}")
    cached = _read_cache(path, force)
    columns = MEMBER_COLS + ["reason"]
    if cached is not None and set(columns).issubset(cached):
        return cached[columns]

    with httpx.Client(timeout=12) as client:
        first = _fetch_page(client, 1)
        rows = list(first["data"])
        for page in range(2, first["pages"] + 1):
            result = _fetch_page(client, page)
            if result["count"] != first["count"] or result["pages"] != first["pages"]:
                raise ValueError("东财所属板块分页期间总数变化，请稍后重试")
            rows.extend(result["data"])

    frame = pd.DataFrame(rows)
    if len(frame) != first["count"]:
        raise ValueError("东财所属板块数据不完整")
    # 东财 F10 的行业和地域分别标作“行业”和“板块”，概念的 BOARD_TYPE 为空。
    frame = frame.loc[frame["BOARD_TYPE"].isna()].rename(columns={
        "SECURITY_CODE": "code", "SECURITY_NAME_ABBR": "name",
        "NEW_BOARD_CODE": "theme_code", "BOARD_NAME": "theme_name",
        "SELECTED_BOARD_REASON": "reason",
    })
    # F10 偶尔包含 A19082 这类非交易代码，不能当成 A 股行情代码。
    frame = frame.loc[~frame["code"].str.fullmatch(r"A[0-9]{5}", na=False)].copy()
    frame["theme_name"] = _text(frame["theme_name"])
    if frame.empty or frame.duplicated(["theme_code", "code"]).any():
        raise ValueError("东财概念成分为空或重复")
    if (
        not frame["code"].str.fullmatch(r"[0-9]{6}", na=False).all()
        or not frame["theme_code"].str.fullmatch(r"BK[0-9]+", na=False).all()
        or frame["theme_name"].eq("").any()
        or frame.groupby("theme_code")["theme_name"].nunique().gt(1).any()
    ):
        raise ValueError("东财板块代码与名称缺失或不一致")
    frame["source"] = "eastmoney"
    if "reason" not in frame:
        frame["reason"] = None
    frame = frame[columns].reset_index(drop=True)
    _write_cache(path, frame)
    return frame


@retry(times=3, delay=0.5)
def _fetch_list(ak) -> pd.DataFrame:
    return ak.stock_board_concept_name_em()


@retry(times=3, delay=0.5)
def _fetch_members(ak, symbol: str) -> pd.DataFrame:
    return ak.stock_board_concept_cons_em(symbol=symbol)


@retry(times=3, delay=0.5)
def _fetch_history(ak, symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    return ak.stock_board_concept_hist_em(
        symbol=symbol,
        period="daily",
        start_date=start_date,
        end_date=end_date,
        adjust="",
    )


def concept_list(
    ak=None,
    cache_dir: str | Path | None = None,
    force: bool = False,
) -> pd.DataFrame:
    """概念板块列表：theme_code(BKxxxx) / theme_name / source / member_count。"""
    if ak is None:
        snapshot = concept_snapshot(cache_dir, force)
        return snapshot.groupby(["theme_code", "theme_name", "source"]).size().reset_index(name="member_count")

    path = _cache_file(cache_dir, f"boards_{now_cn().date():%Y%m%d}")
    cached = _read_cache(path, force)
    if cached is not None:
        return cached[LIST_COLS]

    raw = _fetch_list(_ak_module(ak))
    empty = pd.DataFrame(columns=LIST_COLS)
    if raw is None or raw.empty:
        return empty

    code_col = _col(raw, "板块代码", "代码")
    name_col = _col(raw, "板块名称", "名称")
    if code_col is None or name_col is None:
        return empty

    out = pd.DataFrame(index=raw.index)
    out["theme_code"] = _text(raw[code_col])
    out["theme_name"] = _text(raw[name_col])
    up_col = _col(raw, "上涨家数")
    down_col = _col(raw, "下跌家数")
    if up_col is not None and down_col is not None:
        out["member_count"] = raw[up_col].map(to_int) + raw[down_col].map(to_int)
    else:
        out["member_count"] = 0
    out["source"] = "eastmoney"

    out = out[(out["theme_code"] != "") & (out["theme_name"] != "")]
    out = out.drop_duplicates("theme_code").reset_index(drop=True)[LIST_COLS]
    if not out.empty:
        _write_cache(path, out)
    return out


def concept_members(
    theme_name: str,
    theme_code: str = "",
    ak=None,
    cache_dir: str | Path | None = None,
    force: bool = False,
) -> pd.DataFrame:
    """板块当前成分：code / name / theme_code / theme_name / source。"""
    if ak is None:
        snapshot = concept_snapshot(cache_dir, force)
        mask = snapshot["theme_code"].eq(theme_code) if theme_code else snapshot["theme_name"].eq(theme_name)
        return snapshot.loc[mask].reset_index(drop=True)

    empty = pd.DataFrame(columns=MEMBER_COLS)
    key = _safe_key(theme_code or theme_name)
    path = _cache_file(cache_dir, f"members_{key}_{now_cn().date():%Y%m%d}")
    cached = _read_cache(path, force)
    if cached is not None:
        return cached[MEMBER_COLS]

    raw = _fetch_members(_ak_module(ak), theme_name)
    if raw is None or raw.empty:
        return empty

    code_col = _col(raw, "代码", "code")
    name_col = _col(raw, "名称", "name")
    if code_col is None or name_col is None:
        return empty

    out = pd.DataFrame(index=raw.index)
    out["code"] = raw[code_col].map(_normalize_code)
    out["name"] = _text(raw[name_col])
    out["theme_code"] = str(theme_code or "")
    out["theme_name"] = str(theme_name)
    out["source"] = "eastmoney"

    out = out[(out["code"] != "") & (out["name"] != "")]
    out = out.drop_duplicates("code").reset_index(drop=True)[MEMBER_COLS]
    if not out.empty:
        _write_cache(path, out)
    return out


def concept_history(
    theme_name: str,
    start: str,
    end: str,
    theme_code: str = "",
    ak=None,
    cache_dir: str | Path | None = None,
    force: bool = False,
) -> pd.DataFrame:
    """板块指数日线；start/end 接受 YYYY-MM-DD，内部转 akshare 的 YYYYMMDD。"""
    start_date = str(start)[:10].replace("-", "")
    end_date = str(end)[:10].replace("-", "")
    key = _safe_key(theme_code or theme_name)
    path = _cache_file(cache_dir, f"history_{key}_{start_date}_{end_date}")
    cached = _read_cache(path, force)
    if cached is not None:
        return cached[INDEX_COLS]

    raw = _fetch_history(_ak_module(ak), theme_name, start_date, end_date)
    empty = pd.DataFrame(columns=INDEX_COLS)
    if raw is None or raw.empty:
        return empty

    date_col = _col(raw, "日期", "date")
    if date_col is None:
        return empty

    out = pd.DataFrame(index=raw.index)
    out["date"] = pd.to_datetime(raw[date_col].astype(str).str.strip(), errors="coerce")
    out = out[out["date"].notna()].copy()
    if out.empty:
        return empty
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")

    out["open"] = _num(raw, _col(raw, "开盘"))
    out["high"] = _num(raw, _col(raw, "最高"))
    out["low"] = _num(raw, _col(raw, "最低"))
    out["close"] = _num(raw, _col(raw, "收盘"))
    out["pct_chg"] = _num(raw, _col(raw, "涨跌幅"))
    out["amount"] = _num(raw, _col(raw, "成交额"))
    out["turnover"] = _num(raw, _col(raw, "换手率"))

    out["theme_code"] = str(theme_code or "")
    out["source"] = "eastmoney"
    out["quality"] = "official"

    out = out.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    out = out[INDEX_COLS]
    if not out.empty:
        _write_cache(path, out)
    return out
