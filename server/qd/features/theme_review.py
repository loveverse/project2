"""同花顺涨停复盘风格的动态题材分类器（纯计算，不联网、不写库）。

口径：
- 每只涨停股按 ``reason_raw`` 的标签从左到右归因，名称炒作 > 并购重组 > 普通题材；
- 细题材经 ``server/config/theme_review_category.yaml`` 的 ``aliases`` / ``keywords`` 归并；
- 未配置的标签保留原文作为「当日新题材」候选，按当日家数动态成组；
- 当日家数低于 ``min_zt`` 的分类并入 ``fallback``（其他概念）。

配置缺失或解析失败时，所有个股统一返回「其他概念」，不抛异常。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from qd.config import CONFIG_DIR
from qd.sync.reason_sync import split_reason_tags

CONFIG_PATH = CONFIG_DIR / "theme_review_category.yaml"

FALLBACK = "其他概念"
NAME_PLAY = "名称炒作"
ACQUISITION = "并购重组"

DEFAULT_MIN_ZT = 2

# 证监会行业代码（如 C39计算机、Q84卫生）；行业字段只做兜底，不得单独成组。
_INDUSTRY_CODE_RE = re.compile(r"^[A-Z]\d{2}")
# 行业名尾缀；同花顺涨停原因里的行业标签（含被 、 拆开的后半段）一律不参与题材归因。
# 不使用泛化的「业 / 服务」尾缀，避免把「算力服务」这类真实题材误判为行业。
_INDUSTRY_SUFFIXES = (
    "制造业", "加工业", "制品业", "供应业", "批发业", "零售业", "运输业", "仓储业",
    "修理业", "建筑业", "房地产业", "文化艺术业", "出版业", "制作业", "专业技术服务业",
    "商务服务业", "软件和信息技术服务业", "互联网和相关服务", "卫星传输服务",
    "教育", "卫生",
)

_CONFIG_CACHE: dict[str, dict[str, Any]] = {}


def _empty_config() -> dict[str, Any]:
    return {
        "_loaded": False,
        "min_zt": DEFAULT_MIN_ZT,
        "fallback": FALLBACK,
        "name_play": {
            "name": NAME_PLAY, "name_prefixes": [], "name_contains": [], "keywords": [],
        },
        "aliases": {},
        "keywords": {},
        "ignore_tags": [],
        "acquisition": {"name": ACQUISITION, "keywords": []},
    }


def _as_text_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def load_review_config() -> dict[str, Any]:
    """读取并缓存复盘分类配置；读取失败返回未加载配置（全部归入其他概念）。"""
    key = str(CONFIG_PATH)
    cached = _CONFIG_CACHE.get(key)
    if cached is not None:
        return cached
    config = _empty_config()
    try:
        data = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = None
    if isinstance(data, dict):
        config["_loaded"] = True
        config["min_zt"] = _int_value(data.get("min_zt"), DEFAULT_MIN_ZT)
        config["fallback"] = str(data.get("fallback") or FALLBACK).strip() or FALLBACK
        name_play = data.get("name_play") if isinstance(data.get("name_play"), dict) else {}
        config["name_play"] = {
            "name": str(name_play.get("name") or NAME_PLAY).strip() or NAME_PLAY,
            "name_prefixes": _as_text_list(name_play.get("name_prefixes")),
            "name_contains": _as_text_list(name_play.get("name_contains")),
            "keywords": _as_text_list(name_play.get("keywords")),
        }
        config["aliases"] = {
            str(k).strip(): str(v).strip()
            for k, v in (data.get("aliases") or {}).items()
            if str(k).strip() and str(v).strip()
        }
        keywords: dict[str, list[str]] = {}
        for name, words in (data.get("keywords") or {}).items():
            category = str(name).strip()
            values = _as_text_list(words)
            if category and values:
                keywords[category] = values
        config["keywords"] = keywords
        config["ignore_tags"] = set(_as_text_list(data.get("ignore_tags")))
        acquisition = data.get("acquisition") if isinstance(data.get("acquisition"), dict) else {}
        config["acquisition"] = {
            "name": str(acquisition.get("name") or ACQUISITION).strip() or ACQUISITION,
            "keywords": _as_text_list(acquisition.get("keywords")),
        }
    _CONFIG_CACHE[key] = config
    return config


def reset_config_cache() -> None:
    """清空配置缓存，便于测试或调整配置后立即生效。"""
    _CONFIG_CACHE.clear()


def _int_value(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _truthy(value: Any) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "t")
    return bool(value)


def _is_industry_tag(tag: str) -> bool:
    """是否为行业代码/行业名标签（如 C39计算机、通信和其他电子设备制造业）。"""
    if not tag:
        return False
    if _INDUSTRY_CODE_RE.match(tag):
        return True
    return tag.endswith(_INDUSTRY_SUFFIXES)


def _match_keyword(tag: str, keywords: dict[str, list[str]]) -> str:
    """标签包含某分类关键词时返回分类名（按配置顺序）。"""
    for category, words in keywords.items():
        if any(word in tag for word in words):
            return category
    return ""


def _is_ignored(tag: str, config: dict[str, Any]) -> bool:
    return tag in (config.get("ignore_tags") or ())


def _is_name_play(name: str, tags: list[str], config: dict[str, Any]) -> bool:
    rule = config.get("name_play") or {}
    prefixes = rule.get("name_prefixes") or []
    if name and any(prefix and name.startswith(prefix) for prefix in prefixes):
        return True
    contains = rule.get("name_contains") or []
    if name and any(word and word in name for word in contains):
        return True
    words = rule.get("keywords") or []
    return any(word in tag for tag in tags for word in words)


def _is_acquisition(tags: list[str], primary_theme: str, config: dict[str, Any]) -> bool:
    """并购重组：以同花顺主因（primary_theme_name）为准判定事件类归因。

    - 同花顺涨停原因按重要性排列，主因之后的「拟收购 / 合作重组」多为蹭概念，
      不抢当日真实主因（例如锂电池、光通信、天然气）；
    - 主因缺失时退回扫描全部标签；
    - 「燃气并购」这类复合标签同时命中普通题材关键词时，按普通题材归因。
    """
    rule = config.get("acquisition") or {}
    words = rule.get("keywords") or []
    keywords = config.get("keywords") or {}
    if not words:
        return False
    candidates = [tag for tag in tags if tag == primary_theme] if primary_theme else []
    if not candidates:
        candidates = [primary_theme] if primary_theme else list(tags)
    for tag in candidates:
        if _is_industry_tag(tag):
            continue
        if _match_keyword(tag, keywords):
            continue
        if any(word in tag for word in words):
            return True
    return False


def classify_row(
    name: Any,
    tags: list[str] | tuple[str, ...] | None,
    primary_theme: str = "",
    industry_fallback: bool = False,
) -> str:
    """单只涨停股的复盘分类。"""
    config = load_review_config()
    fallback = config.get("fallback") or FALLBACK
    if not config.get("_loaded"):
        return fallback

    stock_name = _text(name)
    primary = _text(primary_theme)
    raw_tags = [_text(tag) for tag in (tags or [])]
    clean_tags = [tag for tag in raw_tags if tag]

    if _is_name_play(stock_name, clean_tags, config):
        return NAME_PLAY
    if _is_acquisition(clean_tags, primary, config):
        return (config.get("acquisition") or {}).get("name") or ACQUISITION

    aliases = config.get("aliases") or {}
    keywords = config.get("keywords") or {}
    for tag in clean_tags:
        if _is_industry_tag(tag) or _is_ignored(tag, config):
            continue
        if tag in aliases:
            return aliases[tag]
        matched = _match_keyword(tag, keywords)
        if matched:
            return matched
        # 未配置的新题材：保留原文，按当日家数决定是否成组。
        return tag

    # 没有可用标签：行业兜底一律归其他概念，不生成 Q84卫生 之类分组。
    if industry_fallback:
        return fallback
    if clean_tags and all(_is_industry_tag(tag) for tag in clean_tags):
        return fallback
    if primary and not _is_industry_tag(primary) and not _is_ignored(primary, config):
        if primary in aliases:
            return aliases[primary]
        matched = _match_keyword(primary, keywords)
        if matched:
            return matched
        return primary
    return fallback


def _known_categories(config: dict[str, Any]) -> set[str]:
    """配置中已知的复盘分类集合。"""
    known = {NAME_PLAY, ACQUISITION, config.get("fallback") or FALLBACK}
    known.update(config.get("keywords") or {})
    known.update((config.get("aliases") or {}).values())
    name_play = config.get("name_play") or {}
    if name_play.get("name"):
        known.add(str(name_play["name"]))
    return known


def _match_configured_tags(
    tags: list[str], primary: str, config: dict[str, Any]
) -> str:
    """按顺序查找首个命中 aliases 或 keywords 的已配置分类；未命中返回空串。"""
    aliases = config.get("aliases") or {}
    keywords = config.get("keywords") or {}
    for tag in tags:
        clean = _text(tag)
        if not clean or _is_industry_tag(clean) or _is_ignored(clean, config):
            continue
        if clean in aliases:
            return aliases[clean]
        matched = _match_keyword(clean, keywords)
        if matched:
            return matched
    if primary and not _is_industry_tag(primary) and not _is_ignored(primary, config):
        if primary in aliases:
            return aliases[primary]
        matched = _match_keyword(primary, keywords)
        if matched:
            return matched
    return ""


def classify_frame(frame: pd.DataFrame) -> pd.Series:
    """按列 ``name`` / ``reason_raw`` / ``primary_theme_name`` 批量分类。

    可选列 ``industry_fallback``；缺失原因时使用 ``primary_theme_name`` 兜底。
    第二阶段会对未配置且当日家数低于 ``min_zt`` 的孤立首标签尝试用后续已配置标签挽救；
    当日已成组（>= ``min_zt``）的新题材不会被次标签劫持。
    """
    config = load_review_config()
    fallback = config.get("fallback") or FALLBACK
    if frame is None or len(frame) == 0:
        return pd.Series(dtype="object")

    def _column(name: str) -> pd.Series:
        if name in frame.columns:
            return frame[name]
        return pd.Series("", index=frame.index)

    names = _column("name")
    reasons = _column("reason_raw")
    primaries = _column("primary_theme_name")
    flags = _column("industry_fallback")

    out: list[str] = []
    rows_meta: list[tuple[list[str], str]] = []
    for name, raw, primary, flag in zip(names, reasons, primaries, flags):
        tags = split_reason_tags(raw)
        primary_text = _text(primary)
        if not tags and primary_text:
            tags = [primary_text]
        is_fallback = _truthy(flag)
        out.append(classify_row(name, tags, primary_text, is_fallback))
        rows_meta.append((tags, primary_text))

    min_zt = _int_value(config.get("min_zt"), DEFAULT_MIN_ZT)
    if config.get("_loaded") and min_zt > 1:
        known = _known_categories(config)
        counts = pd.Series(out, dtype="object").value_counts()
        for idx, category in enumerate(out):
            if category in known or counts.get(category, 0) >= min_zt:
                continue
            tags, primary_text = rows_meta[idx]
            rescued = _match_configured_tags(tags, primary_text, config)
            if rescued:
                out[idx] = rescued

    return pd.Series(out, index=frame.index, dtype="object").fillna(fallback)


def fold_categories(categories: pd.Series, min_zt: int | None = None) -> pd.Series:
    """当日涨停家数低于阈值的分类并入 fallback；fallback 本身不参与阈值。"""
    config = load_review_config()
    fallback = config.get("fallback") or FALLBACK
    if categories is None:
        return pd.Series(dtype="object")
    if len(categories) == 0:
        return categories.fillna(fallback).astype(str).copy()
    threshold = _int_value(min_zt, _int_value(config.get("min_zt"), DEFAULT_MIN_ZT))
    if threshold <= 1:
        return categories.fillna(fallback).astype(str).copy()

    series = categories.fillna(fallback).astype(str)
    counted = series[series.ne(fallback)]
    small = {category for category, count in counted.value_counts().items() if count < threshold}
    if not small:
        return series.copy()
    return series.where(~series.isin(small), fallback)


def is_review_category(name: Any) -> bool:
    """是否为已知复盘分类（配置分类名或名称炒作/并购重组/其他概念）。"""
    config = load_review_config()
    if not config.get("_loaded"):
        return False
    text = _text(name)
    if not text:
        return False
    return text in _known_categories(config)
