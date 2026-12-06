"""言語（language）とテーマ名の設定化のテスト。個人用の *.local.* に左右されないよう、同梱の設定だけを読む。"""
import json
import os

import jsonschema
import pytest

from dlorg import api, llm, paths, rules
from tests.conftest import ROOT


def public_cfg(lang=None, monkeypatch=None):
    if monkeypatch is not None and lang:
        monkeypatch.setenv("SEITON_LANGUAGE", lang)
    return api.load_config(paths.public("config.json"))


@pytest.fixture
def en(monkeypatch):
    return public_cfg("en", monkeypatch)


@pytest.fixture
def ja(monkeypatch):
    monkeypatch.delenv("SEITON_LANGUAGE", raising=False)
    return public_cfg()


def jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip() and not l.startswith("//")]


def item(name, cat="pdf"):
    return rules.Item(name, name, os.path.splitext(name)[1].lower(), cat, 1, 0, 0, name)


# ---------- 設定の読み込み ----------
def test_default_language_is_japanese_and_unchanged(ja):
    assert ja["language"] == "ja" and ja["roles"] == rules.DEFAULT_ROLES        # 既定の役割名がコードの既定とずれない
    assert ja["themes"][0] == "学校・受験" and ja["apply"]["organized_dir"] == "_整理済み"


def test_english_replaces_themes_keywords_roles_and_dirs(en):
    assert en["language"] == "en" and "Other" in en["themes"] and not any("・" in t for t in en["themes"])
    assert en["roles"]["sensitive"] == "Secrets & credentials" and en["apply"]["organized_dir"] == "_organized"
    assert set(en["theme_keywords"]) <= set(en["themes"])                       # 日本語のキーワードが混ざらない
    assert en["llm"] == api.load_config(paths.public("config.json"))["llm"]    # 触れていない項目は共通の既定のまま
    assert "providers" in en and "profiles" in en and "schedule" in en


def test_unknown_language_is_a_settings_error(monkeypatch):
    monkeypatch.setenv("SEITON_LANGUAGE", "xx")
    with pytest.raises(llm.ProviderError, match="xx"):
        public_cfg()


def test_local_config_can_set_language_and_still_overrides(tmp_path, monkeypatch):
    monkeypatch.delenv("SEITON_LANGUAGE", raising=False)
    shutil_cfg = tmp_path / "config.json"
    shutil_cfg.write_text(open(paths.public("config.json"), encoding="utf-8").read(), encoding="utf-8")
    (tmp_path / "config.local.json").write_text(json.dumps({"language": "en", "models": ["my-model"]}), encoding="utf-8")
    c = api.load_config(str(shutil_cfg))
    assert c["language"] == "en" and c["models"] == ["my-model"] and "Other" in c["themes"]


# ---------- 整合性（言語ごとの同梱データ） ----------
@pytest.mark.parametrize("lang", ["ja", "en"])
def test_bundled_language_data_is_consistent(lang, monkeypatch):
    monkeypatch.delenv("SEITON_LANGUAGE", raising=False)
    c = public_cfg(lang, monkeypatch) if lang != "ja" else public_cfg()
    themes, kinds = set(c["themes"]), set(c["kinds"])
    assert len(themes) == len(c["themes"]) == 10
    assert {c["roles"][k] for k in ("photo", "it", "sensitive", "other")} <= themes and c["roles"]["photo_kind"] in kinds
    assert set(c["theme_keywords"]) <= themes and set(c["rules"]["never_delete_themes"]) <= themes
    sysmd = open(paths.public("prompts", "system.md", lang=lang), encoding="utf-8").read()
    assert "{{THEMES}}" in sysmd and all(k in sysmd for k in kinds)               # 種類名がプロンプトに書かれている
    for shot in jsonl(paths.public("prompts", "fewshot.jsonl", lang=lang)):
        a = shot["answer"]
        assert a["theme"] in themes and a["kind"] in kinds, shot["name"]
    for g in jsonl(paths.public("eval", "gold.jsonl", lang=lang)):
        assert g["theme"] in themes, g
    jsonschema.Draft202012Validator.check_schema(llm.schema(c["themes"], kinds=c["kinds"]))


def test_never_delete_themes_are_translated(en):
    assert set(en["rules"]["never_delete_themes"]) == {"Money, insurance & official documents", "Secrets & credentials", "Health & medical", "Work & study"}
    assert en["rules"]["installer_stale_days"] == 90 and en["rules"]["llm_file_types"]       # 他の rules の項目は残る


# ---------- ルール ----------
def test_keyword_theme_uses_english_roles(en):
    assert rules.keyword_theme(en, item("invoice_2024.pdf")) == "Money, insurance & official documents"
    assert rules.keyword_theme(en, item("password-list.txt", "text")) == "Secrets & credentials"
    assert rules.keyword_theme(en, item("a.jpg", "image")) == "Photos & images"
    assert rules.keyword_theme(en, item("setup.exe", "installer")) == "PC, IT & software"
    assert rules.keyword_theme(en, item("Photos-001.zip", "archive")) == "Photos & images"
    assert rules.keyword_theme(en, item("mystery.pdf")) == ""


def test_japanese_keywords_unaffected(ja):
    assert rules.keyword_theme(ja, item("請求書_2024.pdf")) == "お金・保険・公的書類"
    assert rules.keyword_theme(ja, item("a.jpg", "image")) == "写真・画像"


def test_finalize_uses_roles_and_unsure_pattern(en):
    it = item("IMG_1234567890.pdf")
    it.meaningless, it.llm = True, {"theme": "Other", "title": "Unknown_document", "confidence": 0.9, "kind": "document"}
    rules.finalize([it], en)
    assert it.new_name == "" and any("LLM" in r for r in it.reasons)                 # 「不明」の英語版も見分ける
    it2 = item("x.pdf")
    rules.finalize([it2], en)
    assert it2.theme == "Other"                                                       # 決まらなければ「その他」の英語版
    ph = item("a.png", "image")
    ph.theme, ph.llm = "Photos & images", {"theme": "Health & medical", "kind": "photo of a document"}
    rules.finalize([ph], en)
    assert ph.theme == "Health & medical"                                             # 書類の写真は中身のテーマへ
    ph2 = item("b.png", "image")
    ph2.theme, ph2.llm = "Photos & images", {"theme": "Health & medical", "kind": "photo"}
    rules.finalize([ph2], en)
    assert ph2.theme == "Photos & images"                                             # 写真のまま


# ---------- プロンプト ----------
def test_prompt_is_english_with_comma_joined_themes(en):
    sysmsg, shots = llm.load_prompt(en["themes"], public=True, lang="en")
    assert sysmsg.startswith("You organize") and "Family, travel & events, Health & medical" in sysmsg
    assert len(shots) == 8 and shots[0]["answer"]["theme"] == "Home & housing"
    jsys, _ = llm.load_prompt(["a", "b"], public=True)
    assert "a、b" in jsys and jsys.startswith("あなたは")


def test_personal_prompt_wins_over_locale(tmp_path, monkeypatch):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path))
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "system.local.md").write_text("MINE {{THEMES}}", encoding="utf-8")
    assert llm.load_prompt(["x"], public=False, lang="en")[0] == "MINE x"
    assert llm.load_prompt(["x"], public=True, lang="en")[0].startswith("You organize")   # クラウドには個人用を送らない


def test_prompt_version_and_cache_are_separate_per_language(ja, en):
    assert api.prompt_version(ja, True) != api.prompt_version(en, True)


def test_client_builds_with_english_schema(en):
    c = llm.make_client(en, "mock")
    assert c.classify("a.pdf", "2024-01-01", "pdf", "")["theme"] == "Other"           # Mock も英語の「その他」を返す
    from dlorg.llm import Ollama
    cl = Ollama("ollama", {"type": "ollama"}, "m", {**en}, False, "http://127.0.0.1:11434")
    assert cl.schema["properties"]["theme"]["enum"] == en["themes"] and cl.schema["properties"]["kind"]["enum"] == en["kinds"]
    assert cl.sysmsg.startswith("You organize") or cl.sysmsg.startswith("あなた")   # 個人用のプロンプトがあればそちらが優先


# ---------- 計画（エンドツーエンド） ----------
@pytest.fixture
def folder(tmp_path, make_file):
    make_file("Downloads/invoice_2024.txt", "Invoice for services. Total due.")
    make_file("Downloads/notes.txt", "Home Wi-Fi password: hunter2")
    make_file("Downloads/photo.jpg", "jpeg")
    return str(tmp_path / "Downloads")


def test_plan_in_english(en, folder, tmp_path):
    plan = api.plan(folder, "mock", cfg=en, out_dir=str(tmp_path / "out"))
    with open(os.path.join(ROOT, "schema", "plan.schema.json"), encoding="utf-8") as f:
        jsonschema.validate(plan, json.load(f))
    assert plan["language"] == "en" and plan["roles"]["sensitive"] == "Secrets & credentials"
    by = {e["path"]: e for e in plan["entries"]}
    assert by["notes.txt"]["theme"] == "Secrets & credentials" and by["notes.txt"]["sensitive"] is True
    assert by["invoice_2024.txt"]["theme"] == "Money, insurance & official documents"
    assert by["photo.jpg"]["theme"] == "Photos & images"
    assert plan["summary"]["sensitive"] == 1
    assert set(plan["entries"][0]) >= {"path", "theme", "action", "dest_dir"}


def test_folders_made_in_the_other_language_are_not_scanned_again(en, ja, tmp_path, make_file):
    make_file("Downloads/_整理済み/2024/その他/done.txt")            # 日本語設定で作られた
    make_file("Downloads/_organized/2024/Other/done.txt")            # 英語設定で作られた
    make_file("Downloads/_to_delete/old.txt")
    make_file("Downloads/new.txt", age_days=30)
    for cfg_ in (en, ja):                                            # どちらの設定で走査しても、他言語の箱は対象外
        plan = api.plan(os.path.join(str(tmp_path), "Downloads"), "mock", cfg=cfg_, out_dir=str(tmp_path / "out"))
        assert [e["path"] for e in plan["entries"] if e["type"] == "file"] == ["new.txt"]


def test_apply_dry_run_uses_english_organized_dir(en, folder, tmp_path):
    plan = api.plan(folder, "mock", cfg=en, out_dir=str(tmp_path / "out"))
    res = api.apply_plan(plan, cfg=en)
    assert res["moves"] and all(os.sep + "_organized" + os.sep in m["dst"] for m in res["moves"] if m["kind"] == "organize")


def test_cloud_guard_blocks_english_sensitive_theme(en):
    it = item("x.txt", "text")
    it.theme = "Secrets & credentials"
    assert api.cloud_guard(en, it, "") is not None
    it.theme = "Other"
    assert api.cloud_guard(en, it, "my password is hunter2") is not None             # 本文の語でも止める


def test_english_text_markers_are_detected_as_sensitive(en, tmp_path, make_file):
    make_file("D/x.txt", "Your recovery code is 1234")
    items, dirs = rules.scan(str(tmp_path / "D"))
    rules.apply_rules(en, str(tmp_path / "D"), items, dirs, {items[0].rel: "Your recovery code is 1234"})
    assert items[0].theme == "Secrets & credentials"


def test_plan_report_counts_use_roles(en, folder, tmp_path):
    items, extra, meta = api.plan_items(folder, "mock", cfg=en, out_dir=str(tmp_path / "out"))
    from dlorg import report
    html_path = report.write_plan_outputs(items, extra, folder, "mock", meta, str(tmp_path / "r"))
    page = open(html_path, encoding="utf-8").read()
    assert "Possibly sensitive" in page and '<b>1</b>' in page                        # 機密の件数が数えられている（英語の表示）


def test_compare_reads_the_english_gold_set(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "local_bases", lambda: [str(tmp_path)])                # 個人用の正解データを見ない
    assert paths.resolve("eval", "gold.jsonl", lang="en") == paths.public("eval", "gold.jsonl", lang="en")
    assert paths.public("eval", "gold.jsonl", lang="en").endswith(os.path.join("locales", "en", "eval", "gold.jsonl"))
    assert paths.resolve("eval", "gold.jsonl") == paths.public("eval", "gold.jsonl")


def test_score_uses_roles_for_photos():
    import organize
    g = {"path": "a.jpg", "theme": "Photos & images", "date": "", "title": ""}
    assert organize.score(g, {"theme": "Photos & images", "kind": "photo"}, {"photo": "Photos & images", "photo_kind": "photo"})["title_sim"] == 1.0
    g_ja = {"path": "a.jpg", "theme": "写真・画像", "date": "", "title": ""}
    assert organize.score(g_ja, {"theme": "写真・画像", "kind": "写真"})["title_sim"] == 1.0


# ---------- 配布 ----------
def test_locale_files_are_in_the_package_data():
    for rel in (("config.json",), ("prompts", "system.md"), ("prompts", "fewshot.jsonl"), ("eval", "gold.jsonl")):
        p = paths.public(*rel, lang="en")
        assert os.path.isfile(p) and "locales" in p, rel
    toml = open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8").read()       # tomllib は 3.11 以降なので文字列で見る
    for pat in ("data/locales/*/*.json", "data/locales/*/prompts/*", "data/locales/*/eval/*"):
        assert f'"{pat}"' in toml, pat


def test_important_english_documents_are_never_delete_candidates(en, tmp_path, make_file):
    """日本語名のままだと保護が効かない不具合の再発防止: 古いインストーラの名前でも、重要書類のテーマなら削除候補にしない。"""
    make_file("D/Insurance_policy_setup.exe", "x" * 10)
    os.utime(tmp_path / "D" / "Insurance_policy_setup.exe", (1, 1))
    items, dirs = rules.scan(str(tmp_path / "D"))
    rules.apply_rules(en, str(tmp_path / "D"), items, dirs, {})
    assert items[0].theme == "Money, insurance & official documents" and items[0].verdict == "残す"
