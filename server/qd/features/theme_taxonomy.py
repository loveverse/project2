"""三层题材分类、标签归一化与唯一主因选择。

口径：
- L1 为大方向（宽泛，不与 L2 同榜比较）；
- L2 为炒作题材，是唯一计数单位；
- L3 为个股催化标签，只做解释，不参与板块家数计数；
- 风格 / 指数 / 资金属性（``HS300_``、``融资融券``、``基金重仓`` 等）只作为
  个股属性展示，不进入 L2 题材池。

本模块为纯计算，不联网、不写库；配置来自 ``server/config/theme_taxonomy.yaml``。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from qd.config import CONFIG_DIR

DEFAULT_PATH = CONFIG_DIR / "theme_taxonomy.yaml"

UNCLASSIFIED = "未归类"
LEVEL_PRIORITY = {"L2": 3, "L1": 1, "L3": 0}
PRIMARY_COLS = [
    "date", "code", "primary_theme_id", "primary_theme_name", "primary_level",
    "primary_specificity", "primary_known", "primary_reason", "matched_themes_json",
]
THEME_ROW_COLS = [
    "theme_id", "theme_name", "level", "parent_id",
    "is_style", "specificity", "aliases", "updated_at",
]

_SEPARATORS = re.compile(r"[+＋、/／|｜;；,，]")
_PAREN = re.compile(r"[（(][^）)]*[）)]")


# ---------------------------------------------------------------------------
# 文本工具
# ---------------------------------------------------------------------------
def _is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        return False
    try:
        return bool(missing)
    except (TypeError, ValueError):
        # list / ndarray 等返回数组，说明不是标量缺失值
        return False


def _to_halfwidth(text: str) -> str:
    """全角字符转半角：保留原有中文字符，只转换 ASCII 区与全角空格。"""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        elif code == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _clean_text(value) -> str:
    if _is_missing(value):
        return ""
    text = _to_halfwidth(str(value))
    return re.sub(r"\s+", " ", text).strip()


def _key(text: str) -> str:
    """查表键：去空白 + 小写，中文不受影响。"""
    return re.sub(r"\s+", "", text).casefold()


def _strip_parenthetical(text: str) -> str:
    """去掉括号（含嵌套）及其内容，用于 ``光模块(CPO)`` 之类的回退匹配。"""
    previous = text
    while True:
        current = _PAREN.sub("", previous)
        if current == previous:
            break
        previous = current
    return re.sub(r"\s+", " ", previous).strip()


def _tag_candidates(text: str) -> list[str]:
    """按优先级给出精确匹配候选：原文 → 括号前 → 括号内 → 去括号。"""
    candidates = [text]
    match = re.search(r"[（(]([^）)]*)[）)]", text)
    if match:
        before = text[: match.start()].strip()
        inside = match.group(1).strip()
        after = text[match.end():].strip()
        if before:
            candidates.append(before)
        if inside:
            candidates.append(inside)
        if before and after:
            candidates.append(before + after)
    stripped = _strip_parenthetical(text)
    if stripped:
        candidates.append(stripped)
    seen: set[str] = set()
    out: list[str] = []
    for item in candidates:
        k = _key(item)
        if k and k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _containable(term_key: str) -> bool:
    """短英文标签（如 AI）只走精确匹配，避免 ``paint`` 命中 ``AI``。"""
    if any(ord(ch) > 127 for ch in term_key):
        return len(term_key) >= 2
    return len(term_key) >= 3


def _hash_id(name: str) -> str:
    return "R_" + hashlib.sha1(_key(_clean_text(name)).encode("utf-8")).hexdigest()[:10]


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def split_reason_tags(text) -> list[str]:
    """拆分涨停原因标签，保留原始词并按首次出现顺序去重。

    支持 ``+``、``、``、``/``、``|``、``｜``、``;``、``；``、``,``、``，``；
    输入可为 ``list``、JSON 数组字符串或原始字符串。
    """
    if _is_missing(text):
        return []
    if isinstance(text, str):
        text = text.strip()
        if not text:
            return []
        if text[0] in "[{":
            try:
                loaded = json.loads(text)
            except (TypeError, ValueError, json.JSONDecodeError):
                loaded = None
            if isinstance(loaded, (list, dict)):
                if isinstance(loaded, dict):
                    loaded = list(loaded.values())
                return split_reason_tags(loaded)
        parts = _SEPARATORS.split(text)
    elif isinstance(text, (list, tuple, set)) or (
        hasattr(text, "tolist") and not isinstance(text, (str, bytes))
    ):
        parts = []
        for item in list(text):
            parts.extend(split_reason_tags(item))
    else:
        parts = [str(text)]

    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        word = str(part).strip()
        if not word:
            continue
        marker = word.casefold()
        if marker in seen:
            continue
        seen.add(marker)
        out.append(word)
    return out


# ---------------------------------------------------------------------------
# 分类规则
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ThemeRule:
    name: str
    level: str
    aliases: tuple[str, ...] = ()
    specificity: float = 0.5
    is_style: bool = False
    is_event: bool = False
    parent: str = ""
    index_code: str = ""

    @property
    def terms(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


def _l2_specificity(name: str, has_index: bool = False) -> float:
    """L2 细分度 0.80–1.00：有板块代码更像细分概念，名称越长越具体的。"""
    base = 0.80 + (0.05 if has_index else 0.0)
    bonus = min(0.15, max(0.0, 0.03 * (len(name) - 2)))
    return round(min(1.0, base + bonus), 2)


def _parse_entry(item) -> tuple[str, list[str], Any, str, str]:
    if isinstance(item, str):
        return _clean_text(item), [], None, "", ""
    if not isinstance(item, dict):
        return "", [], None, "", ""
    name = _clean_text(item.get("name") or item.get("theme") or "")
    aliases: list[str] = []
    for alias in _as_list(item.get("aliases")):
        text = _clean_text(alias)
        if text and text != name and text not in aliases:
            aliases.append(text)
    return (
        name,
        aliases,
        item.get("specificity"),
        _clean_text(item.get("parent") or ""),
        _clean_text(item.get("index_code") or ""),
    )


class Taxonomy:
    """已加载的题材分类表，暴露 ``resolve`` 与 ``theme_id_for``。"""

    def __init__(self, data: dict[str, Any] | None = None):
        data = data or {}
        self.version = str(data.get("version") or "0")
        self.updated_at = str(data.get("updated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        rules: list[ThemeRule] = []
        style_keywords: list[str] = []
        for item in _as_list(data.get("style_keywords")):
            term = _clean_text(item)
            if term and term not in style_keywords:
                style_keywords.append(term)
                rules.append(ThemeRule(name=term, level="STYLE", specificity=0.0, is_style=True))
        self.style_keywords = tuple(style_keywords)

        for item in _as_list(data.get("l1")):
            name, aliases, _spec, parent, _index = _parse_entry(item)
            if name:
                rules.append(
                    ThemeRule(
                        name=name, level="L1", aliases=tuple(aliases),
                        specificity=0.3, parent=parent,
                    )
                )

        for item in _as_list(data.get("l2")):
            name, aliases, spec, parent, index_code = _parse_entry(item)
            if not name:
                continue
            try:
                specificity = (
                    round(float(spec), 2) if spec is not None
                    else _l2_specificity(name, bool(index_code))
                )
            except (TypeError, ValueError):
                specificity = _l2_specificity(name, bool(index_code))
            is_event = bool(item.get("event")) if isinstance(item, dict) else False
            rules.append(
                ThemeRule(
                    name=name, level="L2", aliases=tuple(aliases), specificity=specificity,
                    is_event=is_event, parent=parent, index_code=index_code,
                )
            )

        for item in _as_list(data.get("l3_keywords")):
            name = _clean_text(item)
            if name:
                rules.append(ThemeRule(name=name, level="L3", specificity=0.2, is_event=True))

        # 去重（同名以先定义者为准），并合并顶层 aliases 映射
        unique: list[ThemeRule] = []
        seen_names: set[str] = set()
        for rule in rules:
            if rule.name in seen_names:
                continue
            seen_names.add(rule.name)
            unique.append(rule)

        extra = data.get("aliases")
        if isinstance(extra, dict):
            by_name = {rule.name: rule for rule in unique}
            patched: dict[str, ThemeRule] = {}
            for alias, target in extra.items():
                alias_text = _clean_text(alias)
                rule = by_name.get(_clean_text(target))
                if not alias_text or rule is None:
                    continue
                self._add_alias(patched, rule, alias_text)
            if patched:
                unique = [patched.get(rule.name, rule) for rule in unique]

        self.rules = tuple(unique)
        self.by_name: dict[str, ThemeRule] = {rule.name: rule for rule in unique}
        self.by_level: dict[str, list[ThemeRule]] = {}
        for rule in unique:
            self.by_level.setdefault(rule.level, []).append(rule)

        # 精确查表：L2 → L1 → L3 → STYLE，越细分优先级越高
        self.lookup: dict[str, ThemeRule] = {}
        for level in ("L2", "L1", "L3", "STYLE"):
            for rule in self.by_level.get(level, []):
                for term in rule.terms:
                    k = _key(term)
                    if k:
                        self.lookup.setdefault(k, rule)

        # 风格标签单独查表，命中即剔除
        self.style_lookup: dict[str, str] = {}
        self._style_terms: list[tuple[str, str]] = []
        for rule in self.by_level.get("STYLE", []):
            for term in rule.terms:
                k = _key(term)
                if not k:
                    continue
                self.style_lookup.setdefault(k, rule.name)
                if _containable(k):
                    self._style_terms.append((k, rule.name))
        self._style_terms.sort(key=lambda x: (-len(x[0]), x[1], x[0]))

        # 包含匹配候选：长标签优先，保证「半导体设备」优先于「半导体」
        self._containment: dict[str, list[tuple[str, ThemeRule]]] = {}
        for level in ("L2", "L1", "L3"):
            terms: list[tuple[str, ThemeRule]] = []
            for rule in self.by_level.get(level, []):
                for term in rule.terms:
                    k = _key(term)
                    if k and _containable(k):
                        terms.append((k, rule))
            terms.sort(key=lambda x: (-len(x[0]), x[1].name, x[0]))
            self._containment[level] = terms

    @staticmethod
    def _add_alias(patched: dict[str, ThemeRule], rule: ThemeRule, alias: str) -> None:
        existing = {_key(item) for item in rule.terms}
        if _key(alias) in existing:
            return
        current = patched.get(rule.name, rule)
        patched[rule.name] = replace(current, aliases=(*current.aliases, alias))

    def _match_style(self, text: str) -> str | None:
        for candidate in (text, _strip_parenthetical(text)):
            if not candidate:
                continue
            k = _key(candidate)
            if k in self.style_lookup:
                return self.style_lookup[k]
            for term_key, name in self._style_terms:
                if term_key in k:
                    return name
        return None

    def _match_rule(self, text: str) -> ThemeRule | None:
        for candidate in _tag_candidates(text):
            rule = self.lookup.get(_key(candidate))
            if rule is not None:
                return rule
        stripped = _strip_parenthetical(text)
        for level in ("L2", "L1", "L3"):
            for candidate in (stripped, text):
                k = _key(candidate)
                if not k:
                    continue
                for term_key, rule in self._containment.get(level, []):
                    if term_key in k:
                        return rule
        return None

    def normalize(self, tag) -> str:
        """去空白、全角转半角，优先按别名表归并，再回退到去括号文本。"""
        text = _clean_text(tag)
        if not text:
            return ""
        style = self._match_style(text)
        if style:
            return style
        rule = self._match_rule(text)
        if rule is not None:
            return rule.name
        return _strip_parenthetical(text) or text

    def theme_id_for(self, name) -> str:
        canonical = self.normalize(name)
        return _hash_id(canonical or UNCLASSIFIED)

    def resolve(self, tag) -> dict:
        """返回 ``theme_name/theme_id/level/specificity/is_style/is_event/known``。"""
        text = _clean_text(tag)
        if not text:
            return {
                "theme_name": UNCLASSIFIED, "theme_id": _hash_id(UNCLASSIFIED),
                "level": "L2", "specificity": 0.4,
                "is_style": False, "is_event": False, "known": False,
            }
        style = self._match_style(text)
        if style:
            rule = self.by_name.get(style)
            if rule is not None:
                return self._rule_dict(rule)
        rule = self._match_rule(text)
        if rule is not None:
            return self._rule_dict(rule)

        name = _strip_parenthetical(text) or text
        return {
            "theme_name": name, "theme_id": _hash_id(name),
            "level": "L2", "specificity": 0.5,
            "is_style": False, "is_event": False, "known": False,
        }

    @staticmethod
    def _rule_dict(rule: ThemeRule) -> dict:
        return {
            "theme_name": rule.name,
            "theme_id": _hash_id(rule.name),
            "level": rule.level,
            "specificity": rule.specificity,
            "is_style": rule.is_style,
            "is_event": rule.is_event,
            "known": True,
        }

    def rows(self) -> list[dict]:
        """供 ``theme_taxonomy`` 表写入的扁平行。"""
        order = {"L1": 0, "L2": 1, "L3": 2, "STYLE": 3}
        out: list[dict] = []
        for rule in sorted(self.rules, key=lambda r: (order.get(r.level, 9), r.name)):
            parent = self.by_name.get(rule.parent) if rule.parent else None
            out.append(
                {
                    "theme_id": _hash_id(rule.name),
                    "theme_name": rule.name,
                    "level": rule.level,
                    "parent_id": _hash_id(parent.name) if parent else "",
                    "is_style": rule.is_style,
                    "specificity": rule.specificity,
                    "aliases": ",".join(rule.aliases),
                    "updated_at": self.updated_at,
                }
            )
        return out


# ---------------------------------------------------------------------------
# 模块级入口（默认读取 server/config/theme_taxonomy.yaml）
# ---------------------------------------------------------------------------
def load_taxonomy(path: str | Path | None = None) -> Taxonomy:
    file = Path(path) if path is not None else DEFAULT_PATH
    data: dict[str, Any] = {}
    if file.exists():
        try:
            with file.open("r", encoding="utf-8") as handle:
                loaded = yaml.safe_load(handle) or {}
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, yaml.YAMLError):
            data = {}
    return Taxonomy(data)


_DEFAULT_TAXONOMY: Taxonomy | None = None


def _default_taxonomy() -> Taxonomy:
    global _DEFAULT_TAXONOMY
    if _DEFAULT_TAXONOMY is None:
        _DEFAULT_TAXONOMY = load_taxonomy()
    return _DEFAULT_TAXONOMY


def normalize_tag(tag) -> str:
    return _default_taxonomy().normalize(tag)


def theme_id_for(name) -> str:
    return _default_taxonomy().theme_id_for(name)


def taxonomy_version() -> str:
    """与 select_primary 使用同一份已加载的分类表。"""
    return _default_taxonomy().version


def resolve(tag, tax: Taxonomy | None = None) -> dict:
    return (tax or _default_taxonomy()).resolve(tag)


def theme_rows(tax: Taxonomy | None = None) -> pd.DataFrame:
    taxonomy = tax or _default_taxonomy()
    return pd.DataFrame(taxonomy.rows(), columns=THEME_ROW_COLS)


# ---------------------------------------------------------------------------
# 唯一主因选择
# ---------------------------------------------------------------------------
def _norm_code(value) -> str:
    text = _clean_text(value)
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and text:
        return text.zfill(6)
    return text


def _date_text(value) -> str:
    if _is_missing(value):
        return ""
    return str(value)[:10]


def _matched_json(items: list[tuple[str, dict]]) -> str:
    payload = [
        {
            "tag": raw,
            "theme_name": item["theme_name"],
            "theme_id": item["theme_id"],
            "level": item["level"],
            "specificity": item["specificity"],
            "known": bool(item["known"]),
            "is_style": bool(item["is_style"]),
            "is_event": bool(item["is_event"]),
        }
        for raw, item in items
    ]
    return json.dumps(payload, ensure_ascii=False)


def select_primary(reasons: pd.DataFrame, tax: Taxonomy | None = None) -> pd.DataFrame:
    """为每只股票每日选出唯一主因。

    口径：
    - 事件标签（业绩预增/并购重组/摘帽/复牌/终止减持等）只做催化加分，
      不参与主因竞争；
    - 只在 L2 产业题材中选主因；
    - 优先选当日同题材 ≥2 家的“成簇”题材，多簇时取原串出现最早者；
    - 没有成簇时取原串第一个 L2 产业标签；没有产业标签则回落到行业。
    """
    taxonomy = tax or _default_taxonomy()
    if reasons is None or reasons.empty:
        return pd.DataFrame(columns=PRIMARY_COLS)
    if not {"date", "code", "reason_tags"}.issubset(reasons.columns):
        return pd.DataFrame(columns=PRIMARY_COLS)

    frame = reasons.copy()
    has_industry = "industry" in frame.columns
    industries = frame["industry"] if has_industry else pd.Series("", index=frame.index)

    groups: dict[tuple[str, str], dict] = {}
    for date, code, tags, industry in zip(
        frame["date"], frame["code"], frame["reason_tags"], industries
    ):
        date_text, code_text = _date_text(date), _norm_code(code)
        key = (date_text, code_text)
        group = groups.get(key)
        if group is None:
            group = {"date": date_text, "code": code_text, "tags": [], "industry": ""}
            groups[key] = group
        if not group["industry"]:
            group["industry"] = _clean_text(industry)
        seen = {item.casefold() for item in group["tags"]}
        for tag in split_reason_tags(tags):
            if tag.casefold() not in seen:
                seen.add(tag.casefold())
                group["tags"].append(tag)

    for group in groups.values():
        resolved: list[tuple[str, dict]] = []
        seen_names: set[str] = set()
        for raw in group["tags"]:
            # 行业只是兜底，同一行业多票涨停不能挤掉共现的具体产业题材。
            if raw == group["industry"] or re.match(r"^[A-Z]\d{2}[^0-9]", raw):
                continue
            item = taxonomy.resolve(raw)
            if item["theme_name"] in seen_names:
                continue
            seen_names.add(item["theme_name"])
            resolved.append((raw, item))
        group["resolved"] = resolved

    counts: dict[str, dict[str, int]] = {}
    for group in groups.values():
        bucket = counts.setdefault(group["date"], {})
        for _raw, item in group["resolved"]:
            if item["is_style"] or item["is_event"] or item["level"] != "L2":
                continue
            if not item["theme_name"]:
                continue
            bucket[item["theme_name"]] = bucket.get(item["theme_name"], 0) + 1

    rows: list[dict] = []
    for group in groups.values():
        day_counts = counts.get(group["date"], {})
        candidates = [
            (raw, item)
            for raw, item in group["resolved"]
            if not item["is_style"] and not item["is_event"] and item["level"] == "L2"
        ]
        if candidates:
            # 保持原串顺序：先找成簇题材，多簇取出现最早者；否则取第一个 L2 标签
            clusters = [
                pair for pair in candidates if day_counts.get(pair[1]["theme_name"], 0) >= 2
            ]
            reason, selected = (clusters[0] if clusters else candidates[0])
            matched = group["resolved"]
        else:
            industry = group["industry"]
            if industry:
                reason = industry
                selected = {
                    "theme_name": industry, "theme_id": taxonomy.theme_id_for(industry),
                    "level": "L2", "specificity": 0.4,
                    "is_style": False, "is_event": False, "known": False,
                }
            else:
                reason = UNCLASSIFIED
                selected = {
                    "theme_name": UNCLASSIFIED, "theme_id": _hash_id(UNCLASSIFIED),
                    "level": "L2", "specificity": 0.4,
                    "is_style": False, "is_event": False, "known": False,
                }
            matched = [*group["resolved"], (reason, selected)]

        rows.append(
            {
                "date": group["date"],
                "code": group["code"],
                "primary_theme_id": selected["theme_id"],
                "primary_theme_name": selected["theme_name"],
                "primary_level": selected["level"],
                "primary_specificity": float(selected["specificity"]),
                "primary_known": bool(selected["known"]),
                "primary_reason": reason,
                "matched_themes_json": _matched_json(matched),
            }
        )

    out = pd.DataFrame(rows, columns=PRIMARY_COLS)
    out["primary_known"] = out["primary_known"].astype(bool)
    out["primary_specificity"] = pd.to_numeric(out["primary_specificity"], errors="coerce").astype(float)
    return out.sort_values(["date", "code"], kind="stable").reset_index(drop=True)
