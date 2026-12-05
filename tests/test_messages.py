"""CLI メッセージの日本語／英語（dlorg/messages.py）。"""
import json
import os
import re
import string

import pytest

import organize
from dlorg import api, messages, paths

JP = re.compile(r"[ぁ-んァ-ヶ一-龥]")
DESCRIPTION = "cli.description"          # 日本語は organize.py の docstring が正本


def fields(s):
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


def test_catalogs_have_the_same_keys():
    assert set(messages.JA) == set(messages.EN) - {DESCRIPTION}


def test_catalogs_use_the_same_placeholders():
    for k, ja in messages.JA.items():
        assert fields(ja) == fields(messages.EN[k]), k


def test_english_catalog_has_no_japanese():
    assert [k for k, v in messages.EN.items() if JP.search(v)] == []


def test_language_falls_back(monkeypatch):
    messages.set_language("fr")                       # 未知の言語は英語
    assert messages.tr("cli.stopped") == "Stopped"
    messages.set_language("ja")
    assert messages.tr("cli.stopped") == "終了しました"


def test_values_are_only_formatted_when_given():
    messages.set_language("en")
    assert "{" in messages.tr(DESCRIPTION)            # 波かっこを含む説明文をそのまま返す


@pytest.fixture
def folder(tmp_path, make_file):
    d = tmp_path / "dl"
    d.mkdir()
    make_file("dl/invoice_2024.txt", "Invoice 2024-01-05 total due", age_days=30)
    return str(d)


def run(args, monkeypatch, tmp_path, lang, capsys):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "local_bases", lambda: [str(tmp_path / "home")])      # 手元の *.local.* を読まない
    monkeypatch.setenv("SEITON_LANGUAGE", lang)
    code = organize.main(args)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_english_plan_and_apply_messages_have_no_japanese(folder, tmp_path, monkeypatch, capsys):
    out = str(tmp_path / "out")
    code, o, e = run(["plan", "--model", "mock", "--target", folder, "--out", out, "--json", str(tmp_path / "p.json")],
                     monkeypatch, tmp_path, "en", capsys)
    shown = o + e                                      # --json - でないとき、人向けの表示は標準出力に出る
    assert code == 0 and "[1/4] Scanning" in shown and "[3/4] Querying the LLM (mock)" in shown
    assert not JP.search(shown), shown
    code, o, e = run(["apply", str(tmp_path / "p.json"), "--out", out], monkeypatch, tmp_path, "en", capsys)
    assert code == 0 and "dry run: nothing was moved" in o + e
    assert not JP.search(o + e), o + e


def test_japanese_messages_are_unchanged(folder, tmp_path, monkeypatch, capsys):
    out = str(tmp_path / "out")
    code, o, e = run(["plan", "--model", "mock", "--target", folder, "--out", out], monkeypatch, tmp_path, "ja", capsys)
    assert "[1/4] 走査中" in o + e and "[3/4] LLM(mock) に問い合わせ" in o + e


def test_english_run_messages_have_no_japanese(folder, tmp_path, monkeypatch, capsys):
    code, o, e = run(["run", "--model", "mock", "--target", folder, "--out", str(tmp_path / "ro")], monkeypatch, tmp_path, "en", capsys)
    assert code == 0 and "Result: ok" in o + e and "=== dl (" in o + e
    assert not JP.search(o + e), o + e


def test_english_errors_and_json_error_message(tmp_path, monkeypatch, capsys):
    missing = str(tmp_path / "nope")
    code, o, e = run(["plan", "--model", "mock", "--target", missing, "--json", "-"], monkeypatch, tmp_path, "en", capsys)
    assert code == organize.EXIT_INPUT
    assert e.startswith("Error: Target folder not found") and not JP.search(e)
    assert json.loads(o)["error"]["message"].startswith("Target folder not found")


def test_english_help_has_no_japanese(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "local_bases", lambda: [str(tmp_path / "home")])
    monkeypatch.setenv("SEITON_LANGUAGE", "en")
    for args in (["--help"], ["plan", "--help"], ["apply", "--help"], ["gold-suggest", "--help"], ["serve", "--help"]):
        with pytest.raises(SystemExit):
            organize.main(args)
        assert not JP.search(capsys.readouterr().out), args


def test_english_provider_errors(tmp_path, monkeypatch, cfg):
    messages.set_language("en")
    from dlorg import llm
    bad = dict(cfg, providers={"x": {"type": "nope"}})
    with pytest.raises(llm.ProviderError) as ex:
        llm.make_client(bad, "x/m")
    assert "is invalid" in str(ex.value) and not JP.search(str(ex.value))


def test_english_disclosure_and_skip_reasons(cfg):
    messages.set_language("en")
    d = {"provider": "claude", "type": "anthropic", "host": "api.anthropic.com", "model": "m", "text_chars": 900,
         "prompts": "public only", "allow_images": False, "files": 3, "images": 0, "blocked_sensitive": 1,
         "api_key_env": ""}
    s = api.format_disclosure(d)
    assert "Confirm sending to a cloud LLM" in s and "(none)" in s and not JP.search(s)
