"""FastAPI 应用入口。延迟导入 app，避免子模块（如 routes_backtest）与包初始化互相依赖。"""

from __future__ import annotations

__all__ = ["create_app"]


def create_app():
    from qd.api.app import create_app as factory

    return factory()
