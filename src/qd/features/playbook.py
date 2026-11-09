"""短线知识库：加载、校验与只读访问。

知识库以 ``config/short_term_playbook.yaml`` 为单一事实源，
供接口、前端知识页与后续代码规则读取，避免阈值散落在代码常量中。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / "config" / "short_term_playbook.yaml"

# 知识库必需的内容分区（version / updated_at 单独校验）
REQUIRED_SECTIONS = (
    "leader_types",
    "emotion_cycle",
    "nodes",
    "ladder",
    "board_types",
    "entry_patterns",
    "exit_patterns",
    "position_rules",
    "regulation",
    "anti_patterns",
)

ALLOWED_APPLIES_TO = ("code", "manual")

# 简单进程内缓存：按文件路径缓存，测试可调用 reset_cache() 重置
_CACHE: dict[str, dict[str, Any]] = {}


def _fail(message: str) -> None:
    raise ValueError(message)


def validate_playbook(data: dict[str, Any]) -> None:
    """校验知识库结构：必需分区、版本号、规则 ID 唯一与 applies_to 取值。"""
    if not isinstance(data, dict):
        _fail("知识库根节点必须是映射")

    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        _fail("知识库缺少 version 版本号")

    seen_ids: set[str] = set()
    for section in REQUIRED_SECTIONS:
        rules = data.get(section)
        if rules is None:
            _fail(f"知识库缺少必需分区: {section}")
        if not isinstance(rules, list) or not rules:
            _fail(f"知识库分区 {section} 必须是非空列表")

        for index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                _fail(f"知识库分区 {section} 第 {index + 1} 条规则必须是映射")

            rule_id = rule.get("id")
            if not isinstance(rule_id, str) or not rule_id.strip():
                _fail(f"知识库分区 {section} 第 {index + 1} 条规则缺少 id")
            if rule_id in seen_ids:
                _fail(f"知识库规则 ID 重复: {rule_id}")
            seen_ids.add(rule_id)

            applies_to = rule.get("applies_to")
            if applies_to not in ALLOWED_APPLIES_TO:
                _fail(
                    f"知识库规则 {rule_id} 的 applies_to 非法: {applies_to!r}，"
                    f"只允许 {', '.join(ALLOWED_APPLIES_TO)}"
                )


def _cache_key(file: Path) -> str:
    try:
        return str(file.resolve())
    except OSError:
        return str(file)


def reset_cache() -> None:
    """清空加载缓存；测试或热更新配置后调用。"""
    _CACHE.clear()


def load_playbook(path: str | Path | None = None) -> dict[str, Any]:
    """读取并校验知识库；文件缺失或校验失败时抛错，不静默降级。"""
    file = Path(path) if path is not None else DEFAULT_PATH
    key = _cache_key(file)
    cached = _CACHE.get(key)
    if cached is not None:
        return copy.deepcopy(cached)

    if not file.exists():
        _fail(f"未找到短线知识库配置: {file}")

    try:
        with file.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError) as exc:
        _fail(f"知识库 YAML 解析失败: {file}: {exc}")

    validate_playbook(data)
    _CACHE[key] = copy.deepcopy(data)
    return copy.deepcopy(data)


def all_sections(path: str | Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """返回全部必需分区的只读副本。"""
    data = load_playbook(path)
    return {section: copy.deepcopy(data[section]) for section in REQUIRED_SECTIONS}


def leader_rules(path: str | Path | None = None) -> list[dict[str, Any]]:
    """龙头类型规则。"""
    return copy.deepcopy(load_playbook(path)["leader_types"])


def position_caps(path: str | Path | None = None) -> dict[str, float]:
    """仓位规则：规则 ID -> 仓位上限（0 到 1）。"""
    return {
        str(rule["id"]): float(rule.get("position_cap", 0.0))
        for rule in load_playbook(path)["position_rules"]
    }


def regulation_rules(path: str | Path | None = None) -> list[dict[str, Any]]:
    """监管类型规则。"""
    return copy.deepcopy(load_playbook(path)["regulation"])


def thresholds(path: str | Path | None = None) -> dict[str, float]:
    """龙头/监管阈值：只保留数值项并转 float；缺失 thresholds 时返回空字典。"""
    raw = load_playbook(path).get("thresholds") or {}
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): float(value)
        for key, value in raw.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }
