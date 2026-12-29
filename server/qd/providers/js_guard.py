"""py_mini_racer/V8 进程级串行锁。

AkShare 的新浪日线等接口会创建 ``py_mini_racer.MiniRacer`` 执行 JS。V8 的
partition allocator 不是线程安全的，多线程同时创建/调用 MiniRacer 会触发
``[FATAL:partition_address_space.cc] Check failed: !IsConfigurablePoolInitialized()``
直接杀死整个进程。这里把 MiniRacer 包一层进程级 RLock，保证同一时刻只有一个
V8 实例在初始化或执行；普通 HTTP 请求仍然可以并发。
"""

from __future__ import annotations

import threading
from typing import Any

_LOCK = threading.RLock()
_INSTALLED = False


class _LockedMiniRacer:
    """MiniRacer 代理：构造、eval、call、execute 全部串行。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        with _LOCK:
            self._inner = _ORIGINAL(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if not callable(attr):
            return attr

        def _locked(*args: Any, **kwargs: Any) -> Any:
            with _LOCK:
                return attr(*args, **kwargs)

        return _locked


_ORIGINAL = None


def install() -> bool:
    """幂等安装 MiniRacer 串行代理；未安装 py_mini_racer 时返回 False。"""
    global _INSTALLED, _ORIGINAL
    if _INSTALLED:
        return True
    try:
        import py_mini_racer
    except Exception:  # noqa: BLE001 - 未安装时不影响其它数据源
        return False
    _ORIGINAL = py_mini_racer.MiniRacer
    py_mini_racer.MiniRacer = _LockedMiniRacer
    _INSTALLED = True
    return True
