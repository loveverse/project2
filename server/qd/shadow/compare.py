"""影子回测对比：新参数在近 N 日是否不劣于旧参数。"""

from __future__ import annotations

from typing import Any


def compare_metrics(old_metrics: dict, new_metrics: dict, cfg: dict) -> dict[str, Any]:
    from qd.learn.guardrails import shadow_passed

    passed, reasons, checks = shadow_passed(old_metrics, new_metrics, cfg)
    old = old_metrics or {}
    new = new_metrics or {}
    return {
        "passed": passed,
        "reasons": reasons,
        "checks": checks,
        "delta": {
            "total_return": round(float(new.get("total_return", 0.0)) - float(old.get("total_return", 0.0)), 4),
            "max_drawdown": round(float(new.get("max_drawdown", 0.0)) - float(old.get("max_drawdown", 0.0)), 4),
            "calmar": round(float(new.get("calmar", 0.0)) - float(old.get("calmar", 0.0)), 3),
            "trades": int(new.get("trades", 0)) - int(old.get("trades", 0)),
        },
    }
