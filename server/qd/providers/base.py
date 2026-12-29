"""数据源接口与重试工具。"""

from __future__ import annotations

import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")


def retry(times: int = 3, delay: float = 1.0, backoff: float = 2.0):
    def deco(fn: Callable[..., T]) -> Callable[..., T]:
        def wrapper(*args, **kwargs) -> T:
            last: Exception | None = None
            wait = delay
            for _ in range(times):
                try:
                    return fn(*args, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    last = exc
                    time.sleep(wait)
                    wait *= backoff
            assert last is not None
            raise last

        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper

    return deco


def to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, "", "-", "nan"):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def to_int(value: Any, default: int = 0) -> int:
    try:
        if value in (None, "", "-", "nan"):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default
