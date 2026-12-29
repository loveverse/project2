"""首板打板：主升周期龙头级核心的 T 日未涨停候选，等待 T+1 封首板。

口径（对齐 spec「三类镜头白名单 / 首板打板」）：
- T 日非 ST、非跌停、非一字、非炸板、``is_zt=False``、``boards=0``；
- 题材属于锁定父题材下的当前周期子题材；
- 具备龙头级核心资格（复用 ``dragon_reflux.core_qualification``）；
- 收盘不破 MA10 容差，近 5 日涨幅不超过上限，成交额与日线承接达标；
- 题材无中军负反馈。

本模块只做资格与结构判断，不输出买卖评分；成交与止损由选强/回测负责。
"""

from __future__ import annotations

import pandas as pd

from qd.strategies.base import StrategyContext, _flag, _num, _text
from qd.strategies.dragon_reflux import core_qualification
from qd.strategies.scoring import ret_over
from qd.utils.symbols import is_st_name

DEFAULTS: dict[str, object] = {
    "min_amount": 50_000_000.0,
    "max_ret5": 0.30,
    "ma10_tolerance": 0.97,
    "min_support": 50.0,
}


def _merged_params(ctx: StrategyContext, params: dict | None) -> dict:
    """配置默认值 ← ``strategies.first_board_seal`` ← 调用方显式参数。"""
    merged = dict(DEFAULTS)
    config = getattr(ctx, "config", None) or {}
    strategies = config.get("strategies") if isinstance(config, dict) else None
    cfg = (strategies or {}).get("first_board_seal") if isinstance(strategies, dict) else None
    if isinstance(cfg, dict):
        merged.update(cfg)
    if isinstance(params, dict):
        merged.update(params)
    return merged


def detect_first_board_seal(
    ctx: StrategyContext,
    row,
    code: str | None = None,
    theme: str | None = None,
    params: dict | None = None,
) -> dict | None:
    """返回首板打板结构；T 日不满足硬条件时返回 None。"""
    p = _merged_params(ctx, params)
    code = str(code or (row.get("code") if row is not None else "") or "")
    theme = str(theme if theme is not None else (row.get("theme") if row is not None else "") or "")
    if not code or not theme:
        return None

    # 1. 题材 / 监管 / 交易禁买
    if ctx.is_exit_only(theme) or ctx.is_trade_forbidden(code, theme):
        return None
    if not ctx.is_theme_in_mainline(theme):
        return None

    # 2. T 日不能已经涨停/一字/炸板/跌停，且必须是 0 板
    name = _text(row.get("name"))
    if _flag(row, "is_st") or is_st_name(name):
        return None
    if _flag(row, "is_zt") or _flag(row, "is_dt"):
        return None
    if _flag(row, "is_one_word") or _flag(row, "is_broken"):
        return None
    if int(_num(row, "boards")) != 0:
        return None

    # 3. 真正的龙头级核心资格（首板打板只做周期龙头，不做中军/前排）
    qualification = core_qualification(ctx, code, theme, strict_leader=True)
    if not qualification["is_core"]:
        return None

    # 4. MA10 与近 5 日涨幅
    hist = ctx.hist(code)
    if hist is None or hist.empty or "close" not in hist.columns:
        return None
    closes = pd.to_numeric(hist["close"], errors="coerce").dropna()
    if closes.empty:
        return None
    close = _num(row, "close") or float(closes.iloc[-1])
    if close <= 0:
        return None
    ma10 = float(closes.tail(10).mean())
    if ma10 > 0 and close < ma10 * float(p["ma10_tolerance"]):
        return None
    ret5 = ret_over(hist, 5)
    if ret5 > float(p["max_ret5"]):
        return None

    # 5. 成交额与日线承接
    amount = _num(row, "amount")
    if amount < float(p["min_amount"]):
        return None
    support = ctx.support_score(code, theme)
    if support < float(p["min_support"]):
        return None

    # 6. 题材健康：中军负反馈直接禁入
    health = ctx.theme_health(theme)
    if health.get("negative_feedback"):
        return None

    reasons = [
        f"主升题材「{theme}」龙头级核心，T 日未涨停（{int(_num(row, 'boards'))} 板）",
        f"收盘 {close:.2f} ≥ MA10×{float(p['ma10_tolerance']):.2f}（MA10={ma10:.2f}），"
        f"近5日涨幅 {ret5:.1%}",
        f"成交额 {amount / 1e8:.2f} 亿，日线承接 {support:.0f}",
        "等待 T+1 盘中封首板时按涨停价成交；一字板/未触板/非首板放弃",
    ]
    risks = [
        "首板未封或封板失败则不成交，候选作废",
        "T+1 开盘即涨停的一字板不追",
    ]
    if ret5 > float(p["max_ret5"]) * 0.8:
        risks.append(f"近5日涨幅 {ret5:.1%} 接近上限，注意高位首板风险")

    return {
        "mode": "首板打板",
        "setup_family": "首板打板",
        "ma10": round(ma10, 3),
        "ret5": round(ret5, 4),
        "support": round(support, 2),
        "amount": amount,
        "reasons": reasons,
        "risks": risks,
    }
