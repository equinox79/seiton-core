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


def _static_part(page):
    """HTML のうち、ファイルや理由などの「データ」（JSON）を除いた、レポート自身の文言。"""
    return re.sub(r"const DATA=.*?;const COLS=", "const COLS=", page, flags=re.S)


def test_english_plan_html_and_csv_headers(folder, tmp_path, monkeypatch, capsys):
    out = str(tmp_path / "out")
    code, o, e = run(["plan", "--model", "mock", "--target", folder, "--out", out], monkeypatch, tmp_path, "en", capsys)
    assert code == 0
    htmls = [os.path.join(out, f) for f in os.listdir(out) if f.endswith(".html")]
    csvs = [os.path.join(out, f) for f in os.listdir(out) if f.endswith(".csv")]
    page = _static_part(open(htmls[0], encoding="utf-8").read())
    assert 'lang="en"' in page and "Organize report" in page and "Possibly sensitive" in page
    # 並べ替え・絞り込みに使う内部の名前（判定 など）は JS の中にだけ残る。見出し・説明・ラベルは英語
    assert ">Verdict</th>" in page and 'placeholder="Search names and reasons"' in page and "Verdict: all" in page
    head = open(csvs[0], encoding="utf-8-sig").readline()
    assert head.startswith("Verdict,Theme,Year,Current path") and not JP.search(head)


def test_japanese_plan_html_is_unchanged(folder, tmp_path, monkeypatch, capsys):
    out = str(tmp_path / "out")
    run(["plan", "--model", "mock", "--target", folder, "--out", out], monkeypatch, tmp_path, "ja", capsys)
    htmls = [os.path.join(out, f) for f in os.listdir(out) if f.endswith(".html")]
    page = open(htmls[0], encoding="utf-8").read()
    assert 'lang="ja"' in page and "整理レポート" in page and "判定：すべて" in page and "名前・理由で検索" in page
    csvs = [os.path.join(out, f) for f in os.listdir(out) if f.endswith(".csv")]
    assert open(csvs[0], encoding="utf-8-sig").readline().startswith("判定,テーマ,年,現在のパス")


def test_english_run_and_compare_html_have_no_japanese(folder, tmp_path, monkeypatch, capsys):
    from dlorg import report
    messages.set_language("en")
    rec = {"status": "ok", "reason": "", "started_at": "2026-01-01 03:00", "model": "mock",
           "targets": [{"label": "dl", "target": folder, "profile": "default", "status": "skipped", "reason": "busy"}]}
    p = str(tmp_path / "run.html")
    report.write_run_html(rec, {}, p)
    page = re.sub(r"<style>.*?</style>", "", open(p, encoding="utf-8").read(), flags=re.S)      # CSS のセレクタは内部の名前
    assert "Scheduled run result" in page and "Not run: busy" in page and not JP.search(page), page
    summary = {"m": {"theme": .5, "date": .5, "title": .5, "sensitive_recall": 1, "json_ok": 1, "errors": 2, "sec": 1.0, "n": 3}}
    details = [{"gold": {"path": "a.txt", "theme": "Other", "date": "", "title": "t"},
                "by_model": {"m": {"theme": "Other", "theme_ok": True, "date_ok": True, "doc_date": "", "title": "t", "title_sim": 1}}}]
    c = str(tmp_path / "compare.html")
    report.write_compare_html(summary, details, ["m"], c, {})
    page = re.sub(r"<style>.*?</style>", "", open(c, encoding="utf-8").read(), flags=re.S)
    assert "Model comparison" in page and "(no date)" in page and "2 errors" in page and not JP.search(page), page


def test_english_plan_reasons_have_no_japanese(tmp_path, monkeypatch, capsys, make_file):
    d = tmp_path / "dl"
    make_file("dl/report.txt", "same body", age_days=30)
    make_file("dl/report (1).txt", "same body", age_days=30)           # 完全重複・ブラウザ連番
    make_file("dl/movie.crdownload", "x", age_days=30)                  # ダウンロード途中
    make_file("dl/20240105_memo.txt", "memo", age_days=30)              # 先頭日付の統一
    (d / "empty").mkdir()                                               # 空フォルダ
    (d / "New folder").mkdir()                                          # 仮名フォルダ
    make_file("dl/New folder/a.txt", "a", age_days=30)
    out = str(tmp_path / "out")
    code, o, e = run(["plan", "--model", "mock", "--target", str(d), "--out", out, "--json", str(tmp_path / "p.json")],
                     monkeypatch, tmp_path, "en", capsys)
    assert code == 0
    plan = json.load(open(tmp_path / "p.json", encoding="utf-8"))
    reasons = [r for en in plan["entries"] for r in en["reasons"]]
    joined = "\n".join(reasons)
    assert "Exact duplicate" in joined and "Unfinished download" in joined and "Empty folder" in joined
    assert not JP.search(joined), joined


def test_japanese_plan_reasons_are_unchanged(tmp_path, monkeypatch, capsys, make_file):
    make_file("dl/a.txt", "same", age_days=30)
    make_file("dl/b.txt", "same", age_days=30)
    out = str(tmp_path / "out")
    run(["plan", "--model", "mock", "--target", str(tmp_path / "dl"), "--out", out, "--json", str(tmp_path / "p.json")],
        monkeypatch, tmp_path, "ja", capsys)
    plan = json.load(open(tmp_path / "p.json", encoding="utf-8"))
    assert any("完全重複（残す側:" in r for en in plan["entries"] for r in en["reasons"])


def test_prompt_framing_japanese_is_byte_for_byte_the_old_text():
    from dlorg import llm
    assert llm.user_message("a.pdf", "2024-01-05", "pdf", "本文です", False, "ja") == \
        "ファイル名: a.pdf\n更新日: 2024-01-05\n種類: pdf\n本文（冒頭）:\n本文です"
    assert llm.user_message("a.png", "2024-01-05", "image", "", True).endswith("本文: （テキストなし。添付画像を見て判断）")
    assert llm.user_message("a.pdf", "2024-01-05", "pdf", "", False).endswith("本文: （取得できず。ファイル名から判断）")
    s = llm.schema(["x"])
    assert s["properties"]["doc_date"]["description"] == "文書に書かれた日付 YYYY-MM-DD / YYYY-MM。無ければ空文字"
    assert s["properties"]["title"]["description"] == "日付と拡張子を含まない短い名前（40文字以内、区切りは _）"


def test_prompt_framing_in_english_has_no_japanese():
    from dlorg import llm
    msgs = [llm.user_message("invoice.pdf", "2024-01-05", "pdf", "Total due", False, "en"),
            llm.user_message("a.png", "2024-01-05", "image", "", True, "en"),
            llm.user_message("a.pdf", "2024-01-05", "pdf", "", False, "en")]
    assert msgs[0].startswith("File name: invoice.pdf\nModified: 2024-01-05\nType: pdf\nContent (beginning):\nTotal due")
    schema = llm.schema(["Other"], kinds=["Document"], lang="en")
    texts = msgs + [p.get("description", "") for p in schema["properties"].values()] + [messages.tr_in("en", "prompt.tool_desc")]
    assert not any(JP.search(t) for t in texts), texts


def test_client_uses_the_language_of_its_config_not_the_global_one(cfg):
    from dlorg import llm
    en_cfg = dict(cfg, language="en", themes=["Other"], kinds=["Document"])
    messages.set_language("ja")                              # グローバルが ja でも、cfg が en なら英語の枠組み
    c = llm.make_client(en_cfg, "qwen3.5:4b")
    assert c.lang == "en" and "Date written" in c.schema["properties"]["doc_date"]["description"]


def test_prompt_version_changes_with_english_framing_but_not_with_japanese(cfg, monkeypatch):
    from dlorg import api
    ja_before = api.prompt_version(cfg)
    en_cfg = dict(cfg, language="en")
    en_before = api.prompt_version(en_cfg)
    monkeypatch.setitem(messages.EN, "prompt.name", "Name: {v}")          # 英語の枠組みが変われば、キャッシュの版も変わる
    assert api.prompt_version(en_cfg) != en_before
    assert api.prompt_version(cfg) == ja_before                            # ja は従来のまま（既存のキャッシュを使い続ける）


def test_english_disclosure_and_skip_reasons(cfg):
    messages.set_language("en")
    d = {"provider": "claude", "type": "anthropic", "host": "api.anthropic.com", "model": "m", "text_chars": 900,
         "prompts": "public only", "allow_images": False, "files": 3, "images": 0, "blocked_sensitive": 1,
         "api_key_env": ""}
    s = api.format_disclosure(d)
    assert "Confirm sending to a cloud LLM" in s and "(none)" in s and not JP.search(s)
