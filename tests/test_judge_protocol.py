"""判定器の契約（Judge Protocol）と能力フラグ、崩れた出力の修復パースのテスト。ネットワークは使わない。"""
import copy

import pytest

from dlorg import llm


@pytest.fixture
def pcfg(cfg):
    c = copy.deepcopy(cfg)
    c["providers"]["claude"]["enabled"] = True
    c["providers"].setdefault("lmstudio", {"type": "openai", "base_url": "http://127.0.0.1:1234/v1", "default_model": "m"})
    return c


def test_all_providers_satisfy_the_judge_protocol(pcfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    for spec in ("qwen3.5:4b", "lmstudio/m", "claude"):
        assert isinstance(llm.make_client(pcfg, spec), llm.Judge), spec
    assert isinstance(llm.Mock(pcfg), llm.Judge)


def test_capabilities_per_provider(pcfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert llm.make_client(pcfg, "qwen3.5:4b").capabilities().structured_output == "json_schema"
    assert llm.make_client(pcfg, "claude").capabilities().structured_output == "tool"
    cap = llm.make_client(pcfg, "claude").capabilities()
    assert cap.images is False                       # クラウドの画像は別スイッチ（既定は送らない）
    assert cap.repair_parse is True and cap.timeout_sec > 0
    assert llm.make_client(pcfg, "qwen3.5:4b").capabilities().images is True
    assert llm.Mock(pcfg).capabilities().structured_output == "none"
    assert set(cap.as_dict()) == {"structured_output", "images", "timeout_sec", "repair_parse"}


def test_openai_capability_weakens_when_server_rejects_formats(pcfg):
    c = llm.make_client(pcfg, "lmstudio/m")
    assert c.capabilities().structured_output == "json_schema"
    c._rf.pop(0)                                     # json_schema を断られた
    assert c.capabilities().structured_output == "json_object"
    c._rf.pop(0)                                     # json_object も断られた → 修復パースに頼る
    assert c.capabilities().structured_output == "none"


@pytest.mark.parametrize("raw,ok,theme", [
    ({"theme": "A"}, True, "A"),
    ('{"theme": "A"}', True, "A"),
    ('はい、結果です:\n```json\n{"theme": "A", "title": "x"}\n```\n以上', True, "A"),
    ('{"theme": "A", "title": ', False, None),        # 途中で切れた
    ("分類できません", False, None),
    ("", False, None),
    (None, False, None),
    ("[1, 2]", False, None),                           # dict ではない
])
def test_parse_judgement_repairs_or_gives_up_without_raising(raw, ok, theme):
    out, good = llm.parse_judgement(raw)
    assert good is ok
    assert out.get("theme") == theme


def test_broken_output_falls_back_to_other_theme(pcfg):
    c = llm.make_client(pcfg, "qwen3.5:4b")
    out = c._finish("ぐちゃぐちゃ", 0.1)
    assert out["_json_ok"] is False
    assert out["theme"] == llm.rules_roles(pcfg)["other"]
