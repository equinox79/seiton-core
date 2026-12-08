"""自然言語ルール（config の rules_text。#19）：システムプロンプトの末尾に足し、版に含め、クラウドには送らない。"""
import json

import pytest

from dlorg import api, llm, messages


def test_no_rules_leaves_the_prompt_and_version_unchanged(cfg):
    before = api.prompt_version(cfg)
    for empty in ([], [" ", ""], None):
        c = dict(cfg, rules_text=empty)
        assert api.prompt_version(c) == before
        assert llm.with_rules("SYS\n", llm.user_rules(c), "ja") == "SYS\n"


def test_rules_are_appended_to_the_system_prompt(cfg):
    c = dict(cfg, rules_text=["  管理組合の書類は「住まい・管理組合」にする ", "", "領収書の日付は支払日"])
    client = llm.Ollama("ollama", {"type": "ollama"}, "m", c, False, "http://127.0.0.1:11434")
    plain = llm.Ollama("ollama", {"type": "ollama"}, "m", cfg, False, "http://127.0.0.1:11434")
    assert client.sysmsg == (plain.sysmsg.rstrip("\n") + "\n\n" + messages.tr_in("ja", "llm.rules_heading")
                             + "\n- 管理組合の書類は「住まい・管理組合」にする\n- 領収書の日付は支払日\n")
    assert api.prompt_version(c) != api.prompt_version(cfg)
    assert api.prompt_version(dict(c, rules_text=["別のルール"])) != api.prompt_version(c)


def test_a_single_string_is_one_rule(cfg):
    assert llm.user_rules(dict(cfg, rules_text="ひとつだけ")) == ["ひとつだけ"]


def test_english_heading():
    s = llm.with_rules("SYS", ["Bills go to Money"], "en")
    assert s == "SYS\n\n" + messages.tr_in("en", "llm.rules_heading") + "\n- Bills go to Money\n"
    assert not any("぀" <= ch <= "ヿ" for ch in s)


def test_rules_are_not_sent_to_the_cloud(cfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    c = dict(cfg, rules_text=["社外秘のルール"])
    c["providers"] = dict(cfg.get("providers") or {}, claude={"type": "anthropic", "enabled": True,
                                                              "api_key_env": "ANTHROPIC_API_KEY",
                                                              "models": ["claude-haiku-5-5"]})
    client = llm.make_client(c, "claude")
    assert client.is_cloud and "社外秘のルール" not in client.sysmsg
    assert api.prompt_version(c, public=True) == api.prompt_version(cfg, public=True)
    assert llm.user_rules(c, public=True) == []
    assert "社外秘のルール" not in json.dumps(client.describe(), ensure_ascii=False)
