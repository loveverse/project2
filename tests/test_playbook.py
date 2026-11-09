"""短线知识库：配置加载、结构校验与 API 返回。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.features import playbook as playbook_module
from qd.features.playbook import (
    REQUIRED_SECTIONS,
    all_sections,
    leader_rules,
    load_playbook,
    position_caps,
    regulation_rules,
    thresholds,
)


@pytest.fixture(autouse=True)
def _reset_playbook_cache():
    """知识库有进程内缓存，逐用例重置，避免临时配置互相污染。"""
    playbook_module.reset_cache()
    yield
    playbook_module.reset_cache()


def _minimal_data() -> dict:
    """构造可校验通过的最小知识库。"""
    data: dict = {"version": "test.1", "updated_at": "2026-11-06"}
    for section in REQUIRED_SECTIONS:
        data[section] = [{
            "id": f"{section}_rule",
            "name": section,
            "definition": "测试规则",
            "applies_to": "manual",
        }]
    return data


def _write_yaml(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "playbook.yaml"
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# 正常加载
# ---------------------------------------------------------------------------
def test_load_default_playbook_has_all_sections():
    data = load_playbook()

    assert isinstance(data["version"], str) and data["version"]
    assert isinstance(data["updated_at"], str) and data["updated_at"]
    for section in REQUIRED_SECTIONS:
        assert section in data
        assert isinstance(data[section], list)
        assert data[section], f"分区 {section} 不应为空"


def test_rule_fields_and_readonly_accessors():
    sections = all_sections()
    assert set(sections) == set(REQUIRED_SECTIONS)

    seen_ids: set[str] = set()
    for section in REQUIRED_SECTIONS:
        for rule in sections[section]:
            for field in ("id", "name", "definition", "applies_to"):
                assert rule.get(field), f"{section} 规则缺少 {field}"
            assert rule["applies_to"] in ("code", "manual")
            assert rule["id"] not in seen_ids
            seen_ids.add(rule["id"])

    leader_names = {rule["name"] for rule in leader_rules()}
    for name in (
        "总龙", "周期龙", "空间龙", "题材龙", "情绪龙", "趋势龙", "分支龙",
        "补涨龙", "补涨", "穿越龙", "先于龙", "卡位龙", "抱团龙", "节点龙", "强度龙",
    ):
        assert name in leader_names

    caps = position_caps()
    assert caps["position_main_uptrend"] == pytest.approx(0.70)
    assert caps["position_chaos"] == pytest.approx(0.20)
    assert caps["position_retreat"] == pytest.approx(0.00)
    assert caps["position_regulation_watch"] == pytest.approx(0.10)

    regulation_names = {rule["name"] for rule in regulation_rules()}
    assert {"异常波动", "严重异常", "停牌核查", "重点监控", "解除"} <= regulation_names


def test_keywords_available_for_frontend_search():
    text = json.dumps(all_sections(), ensure_ascii=False)
    for keyword in ("总龙", "补涨", "重点监控", "分歧低吸"):
        assert keyword in text


def test_thresholds_returns_numeric_values():
    values = thresholds()

    assert values["launch_window"] == pytest.approx(3.0)
    assert values["emotion_max_cap"] == pytest.approx(150e8)
    assert values["emotion_min_turnover"] == pytest.approx(8.0)
    assert values["trend_max_drawdown"] == pytest.approx(0.18)
    assert values["trend_min_amount_5d"] == pytest.approx(3e8)
    assert values["strong_theme_zt"] == pytest.approx(5.0)
    assert all(isinstance(value, float) for value in values.values())


def test_thresholds_missing_returns_empty(tmp_path):
    path = _write_yaml(tmp_path, _minimal_data())

    assert thresholds(path) == {}


# ---------------------------------------------------------------------------
# 校验失败
# ---------------------------------------------------------------------------
def test_missing_section_fails(tmp_path):
    data = _minimal_data()
    data.pop("regulation")
    path = _write_yaml(tmp_path, data)

    with pytest.raises(ValueError, match="regulation"):
        load_playbook(path)


def test_duplicate_rule_id_fails(tmp_path):
    data = _minimal_data()
    data["leader_types"].append(copy.deepcopy(data["leader_types"][0]))
    path = _write_yaml(tmp_path, data)

    with pytest.raises(ValueError, match="重复"):
        load_playbook(path)


def test_unknown_applies_to_fails(tmp_path):
    data = _minimal_data()
    data["regulation"][0]["applies_to"] = "bot"
    path = _write_yaml(tmp_path, data)

    with pytest.raises(ValueError, match="applies_to"):
        load_playbook(path)


def test_missing_version_fails(tmp_path):
    data = _minimal_data()
    data.pop("version")
    path = _write_yaml(tmp_path, data)

    with pytest.raises(ValueError, match="version"):
        load_playbook(path)


# ---------------------------------------------------------------------------
# 临时 YAML 与缓存重置
# ---------------------------------------------------------------------------
def test_temp_yaml_load_and_cache_reset(tmp_path):
    data = _minimal_data()
    path = _write_yaml(tmp_path, data)

    loaded = load_playbook(path)
    assert loaded["version"] == "test.1"
    assert set(all_sections(path)) == set(REQUIRED_SECTIONS)

    # 修改文件后仍命中缓存
    data["version"] = "test.2"
    _write_yaml(tmp_path, data)
    assert load_playbook(path)["version"] == "test.1"

    # 重置缓存后读取新版本
    playbook_module.reset_cache()
    assert load_playbook(path)["version"] == "test.2"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def test_playbook_api_returns_all_sections():
    client = TestClient(create_app())
    resp = client.get("/api/research/playbook")

    assert resp.status_code == 200
    body = resp.json()
    assert body["version"]
    for section in REQUIRED_SECTIONS:
        assert isinstance(body[section], list)
        assert body[section]
