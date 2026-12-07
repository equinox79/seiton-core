"""LLMを使わない部分（rules.py）のテスト。"""
import os
import time

import pytest

from dlorg import rules


def item(name, cat="pdf", rel=None, size=1, mtime=None, depth=0):
    rel = rel or name
    return rules.Item(rel, name, os.path.splitext(name)[1].lower(), cat, size,
                      mtime if mtime is not None else time.time() - 30 * 86400, depth, rel.split("/")[0])


# ---------- 日付 ----------
@pytest.mark.parametrize("name,expected", [
    ("2024-05-01_foo.pdf", "2024-05-01"),
    ("20240501_foo.pdf", "2024-05-01"),
    ("2024.5.1 foo.pdf", "2024-05-01"),
    ("24.05.01_foo.pdf", "2024-05-01"),
    ("240501_foo.pdf", "2024-05-01"),
    ("2024年5月1日メモ.pdf", "2024-05-01"),
])
def test_date_from_name_found(name, expected):
    assert rules.date_from_name(name)[0] == expected


@pytest.mark.parametrize("name", ["foo.pdf", "2024-13-01_x.pdf", "2024-05-32_x.pdf", "report_2024-05-01.pdf"])
def test_date_from_name_not_found(name):
    assert rules.date_from_name(name) == (None, 0)


def test_year_of_prefers_name_then_reiwa_then_mtime():
    assert rules.year_of(item("2023-01-02_a.pdf")) == "2023"
    assert rules.year_of(item("report 2022 final.pdf")) == "2022"
    assert rules.year_of(item("令和5年の資料.pdf")) == "2023"
    t = time.mktime((2019, 6, 1, 0, 0, 0, 0, 0, -1))
    assert rules.year_of(item("plain.pdf", mtime=t)) == "2019"


# ---------- 名前 ----------
def test_sanitize_removes_forbidden_chars_and_extension():
    assert rules.sanitize('a/b:c*d?"e', "") == "a_b_c_d__e".replace("__", "_")
    assert rules.sanitize("memo.pdf", ".pdf") == "memo"
    assert rules.sanitize("  .name. ") == "name"
    assert len(rules.sanitize("あ" * 300)) == 120


def test_normalize_name_strips_browser_copy_suffix():
    new, why = rules.normalize_name(item("report (1).pdf"), set())
    assert new == "report.pdf" and "連番" in why


def test_normalize_name_keeps_copy_suffix_if_original_exists():
    assert rules.normalize_name(item("report (1).pdf"), {"report.pdf"}) == ("", "")


def test_normalize_name_unifies_date_prefix():
    assert rules.normalize_name(item("20240501_foo.pdf"), set())[0] == "2024-05-01_foo.pdf"
    assert rules.normalize_name(item("2024-05-01_foo.pdf"), set()) == ("", "")      # すでに統一済み


def test_normalize_name_strips_notion_uuid():
    n = "fdb5b770-035d-4db8-8fbc-255898a9555f_議事録.pdf"
    assert rules.normalize_name(item(n), set())[0] == "議事録.pdf"


# ---------- 機密 ----------
def test_luhn():
    assert rules.luhn_ok("4111111111111111")
    assert not rules.luhn_ok("4111111111111112")


def test_card_number_detection_needs_luhn():
    assert rules.has_card_number("カード 4532 0151 1283 0366 です")
    assert rules.has_card_number("4532-0151-1283-0366")
    assert not rules.has_card_number("通し番号 1234567890123456")       # Luhn に合わない
    assert not rules.has_card_number("4111111111111111")                # Luhn には合うが同じ数字ばかり（テスト用番号）
    assert not rules.has_card_number("電話 090-1234-5678")


# ---------- テーマ ----------
def test_keyword_theme_by_path(cfg):
    assert rules.keyword_theme(cfg, item("請求書_2024.pdf")) == "お金・保険・公的書類"
    assert rules.keyword_theme(cfg, item("password-list.txt", "text")) == "機密・認証情報"
    assert rules.keyword_theme(cfg, item("mystery.pdf")) == ""         # 決まらない → LLMへ


def test_keyword_theme_media_defaults(cfg):
    assert rules.keyword_theme(cfg, item("a.jpg", "image")) == "写真・画像"
    assert rules.keyword_theme(cfg, item("a.exe", "installer")) == "PC・IT・ソフト"


def test_keyword_theme_photo_zip_is_photo(cfg):
    assert rules.keyword_theme(cfg, item("Photos-001.zip", "archive")) == "写真・画像"


def test_keyword_theme_body_needs_two_hits(cfg):
    one = "ある日の領収の話"
    two = "領収書 保険 契約 の件"
    assert rules.keyword_theme(cfg, item("mystery.pdf"), one) == ""
    assert rules.keyword_theme(cfg, item("mystery.pdf"), two) == "お金・保険・公的書類"


# ---------- 走査・ルール判定 ----------
def run_rules(cfg, root):
    items, dirs = rules.scan(root)
    extra = rules.apply_rules(cfg, root, items, dirs, {})
    return {i.rel.replace("\\", "/"): i for i in items}, extra


def test_scan_skips_desktop_ini_and_excluded_dirs(tmp_path, make_file):
    make_file("a.txt")
    make_file("desktop.ini")
    make_file("skip/b.txt")
    items, _ = rules.scan(str(tmp_path), exclude=[str(tmp_path / "skip")])
    assert [i.rel for i in items] == ["a.txt"]


def test_exact_duplicates_marked_for_deletion(cfg, tmp_path, make_file):
    make_file("doc.txt", "same content")
    make_file("doc (1).txt", "same content")
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["doc.txt"].verdict == "残す"
    assert items["doc (1).txt"].verdict == "削除候補"
    assert "完全重複" in items["doc (1).txt"].reasons[0]


def test_different_content_same_size_not_duplicate(cfg, tmp_path, make_file):
    make_file("a.txt", "aaaa")
    make_file("b.txt", "bbbb")
    items, _ = run_rules(cfg, str(tmp_path))
    assert all(i.verdict == "残す" for i in items.values())


def test_partial_download_is_delete_candidate(cfg, tmp_path, make_file):
    make_file("movie.mp4.crdownload", "x")
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["movie.mp4.crdownload"].verdict == "削除候補"


def test_old_installer_deleted_new_kept(cfg, tmp_path, make_file):
    make_file("old_setup.exe", "o", age_days=200)
    make_file("fresh_tool.exe", "f", age_days=5)
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["old_setup.exe"].verdict == "削除候補"
    assert items["fresh_tool.exe"].verdict == "残す"


def test_superseded_installer_version_is_candidate(cfg, tmp_path, make_file):
    make_file("tool-1.0.exe", "a", age_days=40)
    make_file("tool-2.0.exe", "b", age_days=20)
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["tool-1.0.exe"].verdict == "削除候補"
    assert items["tool-2.0.exe"].verdict == "残す"


def test_important_theme_never_deleted_unless_exact_duplicate(cfg, tmp_path, make_file):
    # 古いインストーラでも、名前が「請求」なら重要書類として残す（重複でない限り）
    make_file("請求書ツール.exe", "x", age_days=300)
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["請求書ツール.exe"].verdict == "残す"
    assert "重要書類" in " ".join(items["請求書ツール.exe"].reasons)


def test_empty_folder_reported(cfg, tmp_path, make_file):
    make_file("a.txt")
    (tmp_path / "空").mkdir()
    _, extra = run_rules(cfg, str(tmp_path))
    assert ("削除候補", "空", "空フォルダ") in extra


def test_llm_used_only_when_name_meaningless_or_theme_unknown(cfg, tmp_path, make_file):
    make_file("fdb5b770-035d-4db8-8fbc-255898a9555f.pdf", "one")
    make_file("領収書_カメラ.pdf", "two")
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["fdb5b770-035d-4db8-8fbc-255898a9555f.pdf"].needs_llm
    assert not items["領収書_カメラ.pdf"].needs_llm                  # 名前が読めてテーマも決まる → LLM不要
    assert items["fdb5b770-035d-4db8-8fbc-255898a9555f.pdf"].meaningless


def test_photo_zip_is_never_renamed(cfg, tmp_path, make_file):
    make_file("Photos-001.zip", "x")
    items, _ = run_rules(cfg, str(tmp_path))
    assert items["Photos-001.zip"].new_name == ""


# ---------- finalize ----------
def test_finalize_numbers_duplicate_proposed_names():
    a, b = item("x1.pdf"), item("x2.pdf")
    for it in (a, b):
        it.theme, it.year, it.new_name = "その他", "2024", "2024-01-01_同じ名前.pdf"
    rules.finalize([a, b])
    assert {a.new_name, b.new_name} == {"2024-01-01_同じ名前.pdf", "2024-01-01_同じ名前_2.pdf"}


def test_finalize_name_clashes_with_existing_file_in_target_folder():
    existing = item("2024-01-01_メモ.pdf")
    existing.theme, existing.year = "その他", "2024"
    renamed = item("download.pdf")
    renamed.theme, renamed.year, renamed.new_name = "その他", "2024", "2024-01-01_メモ.pdf"
    rules.finalize([existing, renamed])
    assert renamed.new_name == "2024-01-01_メモ_2.pdf"


def test_finalize_takes_llm_result_for_meaningless_name():
    it = item("fdb5b770-035d-4db8-8fbc-255898a9555f.pdf")
    it.meaningless = True
    it.llm = {"theme": "仕事・学習", "doc_date": "2024-03-05", "title": "採用通知", "kind": "文書",
              "is_sensitive": False, "confidence": 0.9}
    rules.finalize([it])
    assert (it.theme, it.year, it.new_name, it.name_source) == ("仕事・学習", "2024", "2024-03-05_採用通知.pdf", "LLM")


def test_finalize_checks_llm_name_against_text():
    """#25：LLM の提案名の日付・語を本文と照合する。日付が本文に無ければ理由に書く（名前は変えない）。"""
    body = "採用通知のお知らせ。令和6年3月5日付で採用が決まりました。よろしくお願いします。"
    ok, ng, img = (item(f"fdb5b770-035d-4db8-8fbc-255898a9555{k}.pdf") for k in "abc")
    for it, date in ((ok, "2024-03-05"), (ng, "2024-04-01"), (img, "2024-03-05")):
        it.meaningless = True
        it.llm = {"theme": "仕事・学習", "doc_date": date, "title": "採用通知_架空商事", "confidence": 0.9}
    rules.finalize([ok, ng, img], snippets={ok.rel: body, ng.rel: body})
    assert ok.evidence["date"]["found"] and ok.evidence["date"]["offset"] == body.index("令和")
    assert [(t["text"], t["found"]) for t in ok.evidence["terms"]] == [("採用通知", True), ("架空商事", False)]
    assert not any("2024" in r for r in ok.reasons)
    assert ng.evidence["date"] == {"value": "2024-04-01", "found": False}
    assert any("2024-04-01" in r for r in ng.reasons) and ng.new_name.startswith("2024-04-01_")
    assert img.evidence == {"checked": False}


def test_finalize_ignores_low_confidence_title():
    it = item("fdb5b770-035d-4db8-8fbc-255898a9555f.pdf")
    it.meaningless = True
    it.llm = {"theme": "その他", "doc_date": "", "title": "内容未確認", "confidence": 0.9}
    rules.finalize([it])
    assert it.new_name == ""


def test_finalize_ignores_invalid_llm_date():
    it = item("fdb5b770-035d-4db8-8fbc-255898a9555f.pdf")
    it.meaningless = True
    it.llm = {"theme": "その他", "doc_date": "来年", "title": "案内", "confidence": 0.9}
    rules.finalize([it])
    assert it.new_name == "案内.pdf"


def test_finalize_sensitive_llm_theme_wins():
    it = item("memo.txt", "text")
    it.theme = "仕事・学習"
    it.llm = {"theme": "機密・認証情報", "is_sensitive": True}
    rules.finalize([it])
    assert it.theme == "機密・認証情報"


def test_readable_name_without_theme_still_goes_to_llm(cfg, tmp_path, make_file):
    make_file("読める名前の資料.pdf", "three")
    items, _ = run_rules(cfg, str(tmp_path))
    it = items["読める名前の資料.pdf"]
    assert it.needs_llm and not it.meaningless                    # テーマ判定のためだけにLLMへ（名前は変えない）
