"""日频事件驱动回测引擎（T 收盘决策 → T+1 开盘成交）。"""

from qd.backtest.engine import run_backtest
from qd.backtest.report import save_report

__all__ = ["run_backtest", "save_report"]
