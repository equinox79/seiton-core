"""評価セット拡充の補助（gold-suggest）のテスト。正解は人が決める：モデルの提案は confirmed: false で書かれ、
人が true にしたものだけが正解データに入る。"""
import json
import os
import subprocess
import sys

import pytest

import organize
from dlorg import goldsuggest, llm
from tests.conftest import ROOT


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    (h / "eval").mkdir(parents=True)
    monkeypatch.setenv("SEITON_HOME", str(h))
    return h


@pytest.fixture
def dl(tmp_path, make_file):
    for i in range(6):
        make_file(f"Downloads/IMG_{i:04d}.jpg", "jpeg")
    pypdf = pytest.importorskip("pypdf")
    w = pypdf.PdfWriter()
    w.add_blank_page(width=200, height=200)                   # 文字のないPDF = スキャン
    with open(tmp_path / "Downloads" / "scan.pdf", "wb") as f:
        w.write(f)
    make_file("Downloads/archive.zip", "zipdata")
    make_file("Downloads/請求書_2024.pdf", "請求書 保険料 契約 " * 5)      # 本文あり。候補にならない
    make_file("Downloads/sub/IMG_9999.jpg", "x")              # 直下ではない。候補にならない
    return str(tmp_path / "Downloads")


def gold_rows(home):
    p = home / "eval" / "gold.local.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def cand_rows(home):
    p = home / "eval" / "gold.candidates.local.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def test_seiton_home_never_touches_the_repos_real_gold(home):
    assert goldsuggest.gold_path().startswith(str(home)) and goldsuggest.candidates_path().startswith(str(home))


def test_pick_is_even_and_deterministic():
    assert goldsuggest.pick(list(range(10)), 5) == [0, 2, 4, 6, 8]
    assert goldsuggest.pick(list(range(3)), 5) == [0, 1, 2]
    assert goldsuggest.pick([], 3) == [] and goldsuggest.pick([1, 2], 0) == []


def test_kind_of(cfg):
    from dlorg import rules
    mk = lambda name: rules.Item(name, name, os.path.splitext(name)[1], rules.EXT2CAT.get(os.path.splitext(name)[1], "other"), 1, 0, 0, name)
    assert goldsuggest.kind_of(mk("a.jpg"), "") == "image" and goldsuggest.kind_of(mk("a.arw"), "") == "image"
    assert goldsuggest.kind_of(mk("a.pdf"), "") == "scan" and goldsuggest.kind_of(mk("a.pdf"), "x" * 30) is None
    assert goldsuggest.kind_of(mk("a.zip"), "") == "archive" and goldsuggest.kind_of(mk("a.txt"), "") is None


def test_suggest_writes_unconfirmed_candidates_only_for_missing_kinds(cfg, home, dl, tmp_path):
    r = goldsuggest.suggest(cfg, dl, "mock", per_kind=3, out_dir=str(tmp_path / "out"))
    rows = cand_rows(home)
    kinds = {x["kind"] for x in rows}
    assert r["by_kind"].get("image") == 3 and r["by_kind"].get("scan") == 1 and r["by_kind"].get("archive") == 1
    assert kinds <= {"image", "scan", "archive"} and all(x["confirmed"] is False and x["proposed_by"] == "mock" for x in rows)
    paths_ = {x["path"] for x in rows}
    assert "請求書_2024.pdf" not in paths_ and not any("sub" in p for p in paths_)
    assert gold_rows(home) == []                                      # 提案は正解データに触れない


def test_suggest_skips_what_is_already_gold_or_candidate(cfg, home, dl, tmp_path):
    (home / "eval" / "gold.local.jsonl").write_text(json.dumps({"path": "IMG_0000.jpg", "theme": "写真・画像", "date": "", "title": "", "sensitive": False}) + "\n", encoding="utf-8")
    out = str(tmp_path / "out")
    goldsuggest.suggest(cfg, dl, "mock", kinds=["image"], per_kind=10, out_dir=out)
    first = {x["path"] for x in cand_rows(home)}
    assert "IMG_0000.jpg" not in first and len(first) == 5
    goldsuggest.suggest(cfg, dl, "mock", kinds=["image"], per_kind=10, out_dir=out)      # 2回目は新しい候補なし・重複なし
    assert [x["path"] for x in cand_rows(home)] == sorted(first) or len(cand_rows(home)) == 5


def test_suggest_refuses_cloud_models(cfg, home, dl, tmp_path, monkeypatch):
    import copy
    c = copy.deepcopy(cfg)
    c["providers"]["claude"]["enabled"] = True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    with pytest.raises(llm.ProviderError, match="ローカル"):
        goldsuggest.suggest(c, dl, "claude", out_dir=str(tmp_path / "out"))


def test_adopt_takes_only_confirmed_and_strips_extra_keys(cfg, home):
    base = {"theme": "写真・画像", "date": "", "title": "", "sensitive": False, "kind": "image", "proposed_by": "m"}
    rows = [{**base, "path": "a.jpg", "confirmed": True}, {**base, "path": "b.jpg", "confirmed": False},
            {**base, "path": "c.jpg", "confirmed": True, "theme": "写真・画像", "title": "旅行の写真"}]
    (home / "eval" / "gold.candidates.local.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    r = goldsuggest.adopt(themes=cfg["themes"])
    assert r["adopted"] == 2 and r["remaining"] == 1
    g = gold_rows(home)
    assert [x["path"] for x in g] == ["a.jpg", "c.jpg"] and "confirmed" not in g[0] and "kind" not in g[0] and g[1]["title"] == "旅行の写真"
    assert [x["path"] for x in cand_rows(home)] == ["b.jpg"]


def test_adopt_rejects_unknown_theme_and_keeps_it(cfg, home):
    row = {"path": "a.jpg", "theme": "ねこ", "date": "", "title": "", "sensitive": False, "confirmed": True}
    (home / "eval" / "gold.candidates.local.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    r = goldsuggest.adopt(themes=cfg["themes"])
    assert r["adopted"] == 0 and "ねこ" in r["rejected"][0]["reason"] and gold_rows(home) == [] and len(cand_rows(home)) == 1


def test_adopt_does_not_duplicate_existing_gold(cfg, home):
    g = {"path": "a.jpg", "theme": "写真・画像", "date": "", "title": "", "sensitive": False}
    (home / "eval" / "gold.local.jsonl").write_text(json.dumps(g, ensure_ascii=False) + "\n", encoding="utf-8")
    (home / "eval" / "gold.candidates.local.jsonl").write_text(json.dumps({**g, "confirmed": True}, ensure_ascii=False) + "\n", encoding="utf-8")
    r = goldsuggest.adopt()
    assert r["adopted"] == 0 and len(gold_rows(home)) == 1 and cand_rows(home) == []


def test_counts_by_kind():
    rows = [{"path": p} for p in ("a.jpg", "b.PNG", "c.zip", "d.pdf", "e.pdf", "f.docx")]
    assert goldsuggest.counts(rows) == {"image": 2, "archive": 1, "pdf": 2, "other": 1}


def cli(home, *args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "SEITON_HOME": str(home)}
    return subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), *args], capture_output=True, text=True, encoding="utf-8", env=env)


def test_cli_gold_suggest_then_adopt(home, dl, tmp_path):
    r = cli(home, "gold-suggest", "--model", "mock", "--target", dl, "--per-kind", "2", "--out", str(tmp_path / "o"), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["written"] >= 3                      # stdout は JSON だけ
    rows = cand_rows(home)
    rows[0]["confirmed"] = True
    (home / "eval" / "gold.candidates.local.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
    r = cli(home, "gold-suggest", "--adopt", "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["adopted"] == 1 and len(gold_rows(home)) == 1


def test_cli_gold_suggest_cloud_model_is_exit_3(home, dl, tmp_path):
    r = cli(home, "gold-suggest", "--model", "claude", "--target", dl, "--out", str(tmp_path / "o"), "--json")
    assert r.returncode == organize.EXIT_INPUT


# ---------- 確認用ページ ----------
def _write_cands(home, rows):
    (home / "eval" / "gold.candidates.local.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def test_review_page_has_rows_themes_and_stays_offline(cfg, home, dl, tmp_path):
    _write_cands(home, [{"path": "IMG_0000.jpg", "theme": "写真・画像", "date": "", "title": "<b>危険</b></script>", "sensitive": False,
                         "kind": "image", "proposed_by": "m", "confirmed": False},
                        {"path": "scan.pdf", "theme": "未知のテーマ", "date": "2024-01-01", "title": "t", "sensitive": False,
                         "kind": "scan", "proposed_by": "m", "confirmed": False}])
    out = tmp_path / "r.html"
    assert goldsuggest.write_review(cfg, dl, str(out)) == 2
    page = out.read_text(encoding="utf-8")
    assert "IMG_0000.jpg" in page and "未知のテーマ" in page and "file:///" in page
    assert page.count("</script>") == 1                                           # 提案の文字列でスクリプトが閉じない
    assert "http://" not in page and "https://" not in page and "fetch(" not in page and "XMLHttpRequest" not in page
    assert all(t in page for t in cfg["themes"])


def test_review_page_japanese_and_english_labels(cfg, home, dl, tmp_path):
    import re
    from dlorg import messages
    _write_cands(home, [{"path": "IMG_0000.jpg", "theme": "Other", "date": "", "title": "t", "sensitive": False,
                         "kind": "image", "proposed_by": "m", "confirmed": False}])
    out = tmp_path / "r.html"
    goldsuggest.write_review(cfg, dl, str(out))                                 # 既定は日本語（従来と同じ文面）
    ja = out.read_text(encoding="utf-8")
    for s in ("正解データの候補を確認（1件）", "<b>たたき台</b>", "確認結果をダウンロード", "日付 YYYY-MM-DD（無ければ空）", "件が「正しい」", "プレビュー"):
        assert s in ja, s
    messages.set_language("en")
    goldsuggest.write_review(dict(cfg, themes=["Other"]), dl, str(out))
    en = out.read_text(encoding="utf-8")
    shown = re.sub(r"const ROWS = .*?, L = ", "const L = ", en, flags=re.S)       # 行のデータ（ファイル名・提案）は除く
    assert 'lang="en"' in en and "Review gold-data candidates (1)" in en and "marked correct" in en
    assert not re.search(r"[ぁ-んァ-ヶ一-龥]", re.sub(r"<style>.*?</style>", "", shown, flags=re.S)), shown


def test_adopt_from_a_downloaded_review_file(cfg, home, tmp_path):
    base = {"theme": "写真・画像", "date": "", "title": "直した名前", "sensitive": False, "kind": "image", "proposed_by": "m"}
    f = tmp_path / "gold.candidates.reviewed.jsonl"
    f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in
                           [{**base, "path": "a.jpg", "confirmed": True}, {**base, "path": "b.jpg", "confirmed": False},
                            {**base, "path": "c.jpg", "confirmed": True, "theme": "ねこ"}]), encoding="utf-8")
    r = goldsuggest.adopt(themes=cfg["themes"], from_path=str(f))
    assert r["adopted"] == 1 and [x["path"] for x in gold_rows(home)] == ["a.jpg"] and gold_rows(home)[0]["title"] == "直した名前"
    assert sorted(x["path"] for x in cand_rows(home)) == ["b.jpg", "c.jpg"] and len(r["rejected"]) == 1


def test_adopt_from_a_broken_file_is_refused(cfg, home, tmp_path):
    f = tmp_path / "x.jsonl"
    f.write_text("not json\n", encoding="utf-8")
    with pytest.raises(ValueError):
        goldsuggest.adopt(from_path=str(f))
    f.write_text('{"theme": "x"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="path"):
        goldsuggest.adopt(from_path=str(f))


def test_cli_review_and_adopt_from(home, dl, tmp_path):
    _write_cands(home, [{"path": "IMG_0000.jpg", "theme": "写真・画像", "date": "", "title": "x", "sensitive": False,
                         "kind": "image", "proposed_by": "m", "confirmed": True}])
    r = cli(home, "gold-suggest", "--review", "--target", dl, "--out", str(tmp_path / "o"), "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["count"] == 1 and (tmp_path / "o" / "gold_review.html").exists()
    f = tmp_path / "rev.jsonl"
    f.write_text(json.dumps({"path": "IMG_0001.jpg", "theme": "写真・画像", "date": "", "title": "y", "sensitive": False, "confirmed": True}) + "\n", encoding="utf-8")
    r = cli(home, "gold-suggest", "--adopt", "--from", str(f), "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["adopted"] == 1
    r = cli(home, "gold-suggest", "--adopt", "--from", str(tmp_path / "missing.jsonl"), "--json")
    assert r.returncode == organize.EXIT_INPUT
