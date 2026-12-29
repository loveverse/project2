"""一体化工作台快照接口：一次返回全部区块，单块失败独立降级。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from qd.api.deps import get_database, resolve_live_date
from qd.api.routes_intraday import intraday_status
from qd.api.routes_market import market_cycle
from qd.api.routes_plan import plan as plan_view
from qd.api.routes_trading import account as account_view
from qd.features.core_roles import build_core_matrix
from qd.features.market_style import compute_style
from qd.features.theme_cluster import build_theme_tree
from qd.utils.calendar import now_cn

router = APIRouter(prefix="/api", tags=["workbench"])

MODES = ("auto", "intraday", "review", "plan")


def _auto_mode(target: str) -> str:
    now = now_cn()
    today = now.date().isoformat()
    if target != today:
        return "review"
    minutes = now.hour * 60 + now.minute
    if 9 * 60 + 15 <= minutes <= 15 * 60:
        return "intraday"
    if minutes < 9 * 60 + 15:
        return "plan"
    return "review"


def _trading_status(db) -> str:
    try:
        from qd.sync.intraday_sync import market_status

        return market_status(db)
    except Exception:  # noqa: BLE001 - 状态失败不影响快照
        return "未知"


def _safe(blocks: dict, key: str, loader) -> dict:
    try:
        data = loader()
        if isinstance(data, dict):
            available = bool(data.get("available", bool(data)))
            reason = "" if available else str(data.get("data_note") or data.get("reason") or "")
        else:
            available = bool(data)
            reason = ""
        blocks[key] = {"available": available, "reason": reason}
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001 - 单区块失败不阻塞整页
        blocks[key] = {"available": False, "reason": str(exc) or "加载失败"}
        return {}


def _alerts(db, target: str, style: dict, tree: dict, intraday: dict) -> list[dict]:
    out: list[dict] = []
    if style.get("data_note"):
        out.append({"level": "info", "text": str(style["data_note"])})
    if tree.get("data_note"):
        out.append({"level": "info", "text": str(tree["data_note"])})
    try:
        frame = db.query(
            "SELECT COUNT(*) AS n FROM stock_regulation_daily WHERE date = ? AND trade_forbidden",
            (target,),
        )
        count = int(frame.iloc[0]["n"]) if frame is not None and not frame.empty else 0
        if count:
            out.append({"level": "warn", "text": f"今日 {count} 只标的处于监管禁买"})
    except Exception:  # noqa: BLE001 - 缺表降级
        pass
    if not intraday.get("available"):
        out.append({"level": "info", "text": "盘中数据不可用，展示日线口径"})
    return out


@router.get("/workbench/core")
def core(
    date: str | None = Query(default=None),
    theme: str = Query(default=""),
) -> dict:
    """只刷新核心个股矩阵，避免切换题材时重算整张快照。"""
    db = get_database()
    target = resolve_live_date(db, date)
    return build_core_matrix(db, target, theme)


@router.get("/workbench/groups")
def groups(date: str | None = Query(default=None)) -> dict:
    """轻量主线分组：只返回风格、题材树与首个分组的核心个股。"""
    db = get_database()
    target = resolve_live_date(db, date)
    style = compute_style(db, target)
    tree = build_theme_tree(db, target)
    nodes = tree.get("nodes") or []
    selected = str(nodes[0].get("theme") or "") if nodes else ""
    core = build_core_matrix(db, target, selected) if selected else {}
    return {
        "date": target,
        "style": style,
        "theme_tree": tree,
        "selected_theme": selected,
        "core": core,
        "live": bool(tree.get("live")),
        "data_time": str(tree.get("data_time") or ""),
        "trading_status": _trading_status(db),
    }


@router.get("/workbench/snapshot")
def snapshot(
    date: str | None = Query(default=None),
    mode: str = Query(default="auto"),
    theme: str | None = Query(default=None),
) -> dict:
    db = get_database()
    target = resolve_live_date(db, date)
    chosen_mode = mode if mode in MODES and mode != "auto" else _auto_mode(target)
    blocks: dict[str, dict] = {}

    market = _safe(blocks, "market", lambda: market_cycle(date=target))
    style = _safe(blocks, "style", lambda: compute_style(db, target))
    tree = _safe(blocks, "theme_tree", lambda: build_theme_tree(db, target))
    nodes = tree.get("nodes") or []
    selected = str(theme or "").strip()
    if not selected and nodes:
        selected = str(nodes[0].get("theme") or "")
    core = _safe(blocks, "core", lambda: build_core_matrix(db, target, selected))
    plan = _safe(blocks, "plan", lambda: plan_view(date=target))
    portfolio = _safe(blocks, "portfolio", lambda: account_view())
    intraday = _safe(blocks, "intraday", lambda: intraday_status(date=target))

    return {
        "date": target,
        "mode": chosen_mode,
        "generated_at": now_cn().strftime("%Y-%m-%d %H:%M:%S"),
        "trading_status": _trading_status(db),
        "live": bool(tree.get("live")),
        "data_time": str(tree.get("data_time") or ""),
        "selected_theme": selected,
        "market": market,
        "style": style,
        "theme_tree": tree,
        "radar": tree.get("radar") or [],
        "core": core,
        "plan": plan,
        "portfolio": portfolio,
        "intraday": intraday,
        "alerts": _alerts(db, target, style, tree, intraday),
        "blocks": blocks,
    }
