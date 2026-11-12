"""策略校准日报：情绪阶段、regime、生效参数、策略表现与最近变更（中文）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from qd.learn.calibrate import strategy_performance
from qd.learn.params import active_params

STAGE_ADVICE = {
    "冰点": "空仓观察，等待首次修复信号，不参与接力。",
    "修复": "轻仓试错，只做首板/二波确认，错了立刻走。",
    "启动": "可正常进攻，优先题材龙头与高度打开的方向。",
    "发酵": "主线扩散，重仓龙头/二波，关注小弟助攻是否持续。",
    "高潮": "兑现为主，不追高，准备高低切与防守。",
    "分歧": "降低仓位，只做高低切新题材，锚断板即撤。",
    "退潮": "空仓或清仓，禁止新开仓，等待冰点后的修复。",
    "混沌": "低仓位，等情绪方向明确后再进攻。",
}


def _fmt_pct(value: Any, digits: int = 1) -> str:
    try:
        return f"{float(value) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "-"


def _latest(db, table: str, date: str, order: str = "date") -> dict[str, Any]:
    df = db.query(f"SELECT * FROM {table} WHERE {order} <= ? ORDER BY {order} DESC LIMIT 1", (str(date)[:10],))
    return {} if df.empty else df.iloc[0].to_dict()


def build_learning_report(db, cfg: dict[str, Any], date: str, write: bool = True) -> dict[str, Any]:
    date = str(date)[:10]
    market = _latest(db, "market_daily", date)
    regime = _latest(db, "regime_daily", date)
    version, params = active_params(db, cfg)

    calib = db.query("SELECT version, mode, created_at, basis, shadow_json FROM calibration_log ORDER BY created_at DESC LIMIT 5")
    shadow_df = db.query("SELECT shadow_id, version, end_date, passed FROM shadow_runs ORDER BY end_date DESC LIMIT 5")
    trade_df = db.query(
        "SELECT code, strategy, stage, ret, sell_date FROM backtest_trades WHERE sell_date <= ?", (date,)
    )
    trades = [] if trade_df.empty else trade_df.to_dict("records")
    perf = strategy_performance(trades, date)
    portfolio = _latest(db, "portfolio_daily", date)
    profile_df = db.query(
        "SELECT stage, samples, metrics_json FROM stage_profile WHERE version = ? ORDER BY stage", (version,)
    )

    lines: list[str] = [f"# 策略校准日报 {date}", ""]
    lines += [
        "## 情绪阶段",
        f"- 阶段：**{market.get('stage', '未知')}**（原始 {market.get('raw_stage', '-')}，置信度 {market.get('confidence', '-')}）",
        f"- 热度 {float(market.get('heat') or 0):.1f}，涨停 {int(market.get('zt_count') or 0)} 家，最高 {int(market.get('max_board') or 0)} 板，"
        f"溢价中位数 {float(market.get('prev_zt_median_ret') or 0):.2f}%",
        f"- 建议仓位上限：{_fmt_pct(market.get('position_suggestion', 0), 0)}；策略：{STAGE_ADVICE.get(str(market.get('stage') or ''), '按计划执行')}",
        "",
        "## 市场 regime",
        f"- 高度：{regime.get('height_state', '中')}（20/60 中枢 {regime.get('height_center_20', '-')}/{regime.get('height_center_60', '-')}，ratio {regime.get('height_ratio', '-')}）",
        f"- 量能：{regime.get('amount_state', '中')}；赚钱效应：{regime.get('premium_state', '中')}",
        f"- EWMA 高度 {regime.get('ewma_height', '-')} / 涨停 {regime.get('ewma_zt', '-')} / 溢价 {regime.get('ewma_premium', '-')}",
        "",
        "## 生效参数",
        f"- 版本：`{version}`；阶段画像样本：{int(profile_df.iloc[0]['samples']) if not profile_df.empty else 0}",
    ]
    for name, p in (params.get("strategies") or {}).items():
        lines.append(
            f"- {name}：{'启用' if p.get('enabled', True) else '停用'}，score_min {p.get('score_min')}，"
            f"止损 {_fmt_pct(p.get('stop'), 1)}，目标 {_fmt_pct(p.get('target'), 1)}，最长持有 {p.get('max_hold')} 日"
        )
    caps = params.get("stage_position_cap") or {}
    if caps:
        lines.append("- 阶段仓位上限：" + "，".join(f"{k} {_fmt_pct(v, 0)}" for k, v in caps.items()))
    lines += ["", "## 策略表现（截至今日已平仓）"]
    if perf.get("strategies"):
        for name, stats in sorted(perf["strategies"].items()):
            lines.append(
                f"- {name}：{stats['trades']} 笔，胜率 {_fmt_pct(stats['win_rate'])}，期望 {_fmt_pct(stats['expectancy'], 2)}，"
                f"最大回撤 {_fmt_pct(stats['max_drawdown'])}，近 10 笔期望 {_fmt_pct(stats['expectancy_last10'], 2)}"
            )
    else:
        lines.append("- 暂无已平仓成交样本，参数保持先验。")
    lines += ["", "## 最近校准与影子"]
    if not calib.empty:
        for _, row in calib.iterrows():
            shadow = {}
            try:
                shadow = json.loads(str(row.get("shadow_json") or "{}"))
            except (TypeError, ValueError):
                shadow = {}
            lines.append(
                f"- {row['created_at']} `{row['version']}` {row['mode']}：{row['basis']}；"
                f"影子 {'通过' if shadow.get('passed') else '未通过'}"
            )
    else:
        lines.append("- 尚无校准记录，等待样本满足后每周校准。")
    if not shadow_df.empty:
        for _, row in shadow_df.iterrows():
            lines.append(
                f"- 影子 {row['shadow_id']}（{row['end_date']}）：{'通过' if bool(row['passed']) else '未通过'}"
            )
    lines += ["", "## 仓位与风险"]
    if portfolio:
        lines.append(
            f"- 实际净值 {portfolio.get('total_equity')}，累计收益 {_fmt_pct(portfolio.get('cum_ret'))}，"
            f"回撤 {_fmt_pct(portfolio.get('drawdown'))}，总暴露 {_fmt_pct(portfolio.get('gross_exposure'), 0)}"
        )
    else:
        lines.append("- 暂无持仓净值记录，请先导入券商持仓。")
    lines.append("- 目标：最大回撤 ≤25%；回撤 10/15/20/25% 逐级降仓，连亏 3 笔减半、5 笔暂停 2 日。")

    text = "\n".join(lines) + "\n"
    result: dict[str, Any] = {
        "date": date,
        "stage": market.get("stage"),
        "active_version": version,
        "samples": perf.get("total", 0),
        "text": text,
    }
    if write:
        reports_dir = Path(cfg.get("app", {}).get("reports_dir", "data/reports"))
        reports_dir.mkdir(parents=True, exist_ok=True)
        path = reports_dir / f"learn_{date.replace('-', '')}.md"
        path.write_text(text, encoding="utf-8")
        result["path"] = str(path)
    return result
