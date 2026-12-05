"""apply / undo のテスト。ファイルを動かす部分なので、安全側の挙動を重点的に確かめる。"""
import csv
import datetime
import os

import pytest

from dlorg import api


def entry(root, rel, **kw):
    """実ファイルの size / modified を入れた計画の1行を作る。"""
    st = os.stat(os.path.join(root, rel))
    e = {"path": rel, "type": "file", "category": "pdf", "size": st.st_size,
         "modified": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
         "sha256": None, "action": "keep", "theme": "その他", "year": "2024",
         "dest_dir": "2024/その他", "new_name": None, "name_source": None,
         "sensitive": False, "reasons": []}
    e.update(kw)
    return e


def plan_of(root, *entries):
    return {"schema_version": 1, "root": root, "entries": list(entries)}


def tree(root):
    """root 内のファイル一覧（相対パス）。テストが log/ に書くログは除く。"""
    rels = (os.path.relpath(os.path.join(dp, f), root).replace("\\", "/") for dp, _, fs in os.walk(root) for f in fs)
    return sorted(r for r in rels if not r.startswith("log/"))


@pytest.fixture
def root(tmp_path):
    return str(tmp_path)


# ---------- dry-run ----------
def test_dry_run_changes_nothing(cfg, root, make_file):
    make_file("a.txt")
    before = tree(root)
    res = api.apply_plan(plan_of(root, entry(root, "a.txt")), cfg=cfg)
    assert res["executed"] is False and res["log"] is None
    assert len(res["moves"]) == 1
    assert tree(root) == before


# ---------- 移動 ----------
def test_execute_moves_to_organized_dir(cfg, root, make_file, tmp_path):
    make_file("a.txt", "hello")
    res = api.apply_plan(plan_of(root, entry(root, "a.txt")), execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert res["moved"] == 1 and res["failed"] == 0
    assert "_整理済み/2024/その他/a.txt" in tree(root)
    assert "a.txt" not in tree(root)


def test_rename_applied(cfg, root, make_file, tmp_path):
    make_file("download.pdf")
    p = plan_of(root, entry(root, "download.pdf", new_name="2024-01-01_請求書.pdf"))
    api.apply_plan(p, execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert "_整理済み/2024/その他/2024-01-01_請求書.pdf" in tree(root)


def test_subfolder_structure_preserved(cfg, root, make_file, tmp_path):
    make_file("proj/docs/a.txt")
    p = plan_of(root, entry(root, "proj/docs/a.txt", dest_dir="2024/仕事・学習/proj"))
    api.apply_plan(p, execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert "_整理済み/2024/仕事・学習/proj/docs/a.txt" in tree(root)


def test_delete_candidate_goes_to_quarantine_keeping_path(cfg, root, make_file, tmp_path):
    make_file("sub/dup.txt")
    p = plan_of(root, entry(root, "sub/dup.txt", action="delete_candidate", dest_dir=""))
    api.apply_plan(p, execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert tree(root) == ["_to_delete/sub/dup.txt"]            # 完全削除はしない


def test_never_overwrites_existing_destination(cfg, root, make_file, tmp_path):
    make_file("a.txt", "new")
    make_file("_整理済み/2024/その他/a.txt", "already here")
    api.apply_plan(plan_of(root, entry(root, "a.txt")), execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert open(os.path.join(root, "_整理済み/2024/その他/a.txt"), encoding="utf-8").read() == "already here"
    assert open(os.path.join(root, "_整理済み/2024/その他/a_2.txt"), encoding="utf-8").read() == "new"


def test_two_files_same_destination_get_numbered(cfg, root, make_file, tmp_path):
    make_file("x/a.txt", "1")
    make_file("y/a.txt", "2")
    p = plan_of(root, entry(root, "x/a.txt", dest_dir="2024/その他"), entry(root, "y/a.txt", dest_dir="2024/その他"))
    # depth>0 でも dest_dir 配下に入る。名前が同じでも片方を連番にする
    moves, _ = api.plan_moves(p, cfg)
    assert len({os.path.normcase(m["dst"]) for m in moves}) == 2


# ---------- 見送り ----------
def test_matching_fingerprint_is_moved_and_changed_content_is_skipped(cfg, root, make_file):
    import hashlib
    make_file("same.txt", "aaaa")
    make_file("edited.txt", "aaaa")
    sha = hashlib.sha256(b"aaaa").hexdigest()
    p = plan_of(root, entry(root, "same.txt", sha256=sha), entry(root, "edited.txt", sha256=sha))
    # 計画のあとで、同じ大きさのまま中身だけ書き換える（大きさ・更新日では見分けられない）
    st = os.stat(os.path.join(root, "edited.txt"))
    with open(os.path.join(root, "edited.txt"), "w", encoding="utf-8", newline="") as f:
        f.write("bbbb")
    os.utime(os.path.join(root, "edited.txt"), (st.st_atime, st.st_mtime))
    moves, skipped = api.plan_moves(p, cfg)
    assert [os.path.basename(m["src"]) for m in moves] == ["same.txt"]
    assert [s["path"] for s in skipped] == ["edited.txt"] and "変更" in skipped[0]["reason"]


def test_skips_sensitive_review_recent_and_folders(cfg, root, make_file):
    make_file("secret.txt")
    make_file("check.txt")
    make_file("recent.txt", age_days=1)
    p = plan_of(root,
                entry(root, "secret.txt", sensitive=True),
                entry(root, "check.txt", action="review"),
                entry(root, "recent.txt"),
                {"path": "空", "type": "folder", "action": "delete_candidate", "dest_dir": "", "reasons": [],
                 "sensitive": False})
    moves, skipped = api.plan_moves(p, cfg)
    assert moves == []
    reasons = {s["path"]: s["reason"] for s in skipped}
    assert "機密" in reasons["secret.txt"]
    assert "要確認" in reasons["check.txt"]
    assert "7日" in reasons["recent.txt"]
    assert "空" not in reasons                                 # フォルダ行は対象外（見送りにも出さない）


def test_skips_missing_file(cfg, root, make_file):
    f = make_file("gone.txt")
    e = entry(root, "gone.txt")
    os.remove(f)
    _, skipped = api.plan_moves(plan_of(root, e), cfg)
    assert "見つからない" in skipped[0]["reason"]


def test_skips_file_changed_since_plan(cfg, root, make_file):
    f = make_file("a.txt", "short")
    e = entry(root, "a.txt")
    with open(f, "w", encoding="utf-8") as fh:                 # 計画の後で内容が変わった
        fh.write("much longer content now")
    _, skipped = api.plan_moves(plan_of(root, e), cfg)
    assert "変更されている" in skipped[0]["reason"]


def test_rejects_path_escaping_root(cfg, tmp_path, make_file):
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.txt"
    victim.write_text("do not touch")
    root = tmp_path / "root"
    root.mkdir()
    e = {"path": "../outside/victim.txt", "type": "file", "category": "text", "size": victim.stat().st_size,
         "modified": datetime.datetime.fromtimestamp(victim.stat().st_mtime).strftime("%Y-%m-%d"),
         "action": "delete_candidate", "dest_dir": "", "new_name": None, "sensitive": False, "reasons": []}
    moves, skipped = api.plan_moves(plan_of(str(root), e), cfg)
    assert moves == [] and "外" in skipped[0]["reason"]
    assert victim.exists()


def test_rejects_destination_escaping_root(cfg, root, make_file):
    make_file("a.txt")
    p = plan_of(root, entry(root, "a.txt", dest_dir="../../evil"))
    moves, skipped = api.plan_moves(p, cfg)
    assert moves == [] and "外" in skipped[0]["reason"]


def test_rejects_new_name_with_path_separator(cfg, root, make_file):
    make_file("a.txt")
    p = plan_of(root, entry(root, "a.txt", new_name="../../escape.txt"))
    moves, skipped = api.plan_moves(p, cfg)
    assert moves == [] and "使えない文字" in skipped[0]["reason"]


# ---------- ログと undo ----------
def test_log_written_with_hash(cfg, root, make_file, tmp_path):
    make_file("a.txt", "hello")
    res = api.apply_plan(plan_of(root, entry(root, "a.txt")), execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    with open(res["log"], newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1 and rows[0]["status"] == "ok" and len(rows[0]["sha256"]) == 64


def test_undo_restores_everything(cfg, root, make_file, tmp_path):
    make_file("a.txt", "A")
    make_file("sub/b.txt", "B")
    before = tree(root)
    p = plan_of(root, entry(root, "a.txt", new_name="renamed.txt"),
                entry(root, "sub/b.txt", action="delete_candidate", dest_dir=""))
    res = api.apply_plan(p, execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert tree(root) != before
    out = api.undo(res["log"])
    assert out["restored"] == 2 and out["skipped"] == []
    assert tree(root) == before


def test_undo_does_not_overwrite_file_back_at_original_path(cfg, root, make_file, tmp_path):
    make_file("a.txt", "original")
    res = api.apply_plan(plan_of(root, entry(root, "a.txt")), execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    make_file("a.txt", "someone created a new file here")
    out = api.undo(res["log"])
    assert out["restored"] == 0 and "別のファイル" in out["skipped"][0]["reason"]
    assert open(os.path.join(root, "a.txt"), encoding="utf-8").read() == "someone created a new file here"


def test_undo_refuses_if_moved_file_was_modified(cfg, root, make_file, tmp_path):
    make_file("a.txt", "original")
    res = api.apply_plan(plan_of(root, entry(root, "a.txt")), execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    moved = os.path.join(root, "_整理済み/2024/その他/a.txt")
    with open(moved, "w", encoding="utf-8") as f:
        f.write("edited after move")
    out = api.undo(res["log"])
    assert out["restored"] == 0 and "変わっている" in out["skipped"][0]["reason"]
    assert os.path.exists(moved)


def test_undo_reports_missing_destination(cfg, root, make_file, tmp_path):
    make_file("a.txt")
    res = api.apply_plan(plan_of(root, entry(root, "a.txt")), execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    os.remove(os.path.join(root, "_整理済み/2024/その他/a.txt"))
    out = api.undo(res["log"])
    assert out["restored"] == 0 and "見つからない" in out["skipped"][0]["reason"]


def test_apply_is_idempotent_after_execute(cfg, root, make_file, tmp_path):
    """同じ計画を2回流しても、2回目は何も壊さず見送りになる。"""
    make_file("a.txt")
    p = plan_of(root, entry(root, "a.txt"))
    api.apply_plan(p, execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    res2 = api.apply_plan(p, execute=True, cfg=cfg, log_dir=str(tmp_path / "log"))
    assert res2["moved"] == 0
    assert tree(root) == ["_整理済み/2024/その他/a.txt"]


def test_load_plan_rejects_unknown_version(tmp_path):
    f = tmp_path / "p.json"
    f.write_text('{"schema_version": 99, "entries": []}', encoding="utf-8")
    with pytest.raises(ValueError):
        api.load_plan(str(f))


def test_dest_dir_cannot_climb_out_of_organized_dir_but_stay_in_root(cfg, root, make_file):
    make_file("a.txt")
    p = plan_of(root, entry(root, "a.txt", dest_dir="../elsewhere"))      # root 内だが _整理済み の外
    moves, skipped = api.plan_moves(p, cfg)
    assert moves == [] and "外" in skipped[0]["reason"]


@pytest.mark.parametrize("bad", ["a/b.txt", "a\\b.txt", "..", "C:evil.txt"])
def test_new_name_must_be_plain_file_name(cfg, root, make_file, bad):
    make_file("a.txt")
    moves, skipped = api.plan_moves(plan_of(root, entry(root, "a.txt", new_name=bad)), cfg)
    assert moves == [] and "使えない文字" in skipped[0]["reason"]
