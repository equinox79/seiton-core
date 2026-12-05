"""計画JSON（api.plan）と CLI のテスト。LLM は使わず Mock で動かす。"""
import json
import os
import subprocess
import sys

import jsonschema
import pytest

from dlorg import api, llm
from tests.conftest import ROOT

with open(os.path.join(ROOT, "schema", "plan.schema.json"), encoding="utf-8") as _f:
    SCHEMA = json.load(_f)


@pytest.fixture
def sample(tmp_path, make_file):
    make_file("請求書_2024.txt", "請求書 2024-01-05 保険料 契約")
    make_file("dup.txt", "same")
    make_file("dup (1).txt", "same")
    make_file("pw.txt", "パスワード: abc")
    make_file("sub/note.txt", "メモ")
    (tmp_path / "空").mkdir()
    return str(tmp_path)


def make_plan(cfg, root, tmp_path_factory_dir, **kw):
    return api.plan(root, "mock", cfg=cfg, out_dir=tmp_path_factory_dir, **kw)


def test_plan_matches_schema(cfg, sample, tmp_path_factory):
    plan = make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    jsonschema.validate(plan, SCHEMA)


def test_plan_summary_is_consistent(cfg, sample, tmp_path_factory):
    plan = make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    s, es = plan["summary"], plan["entries"]
    assert s["total"] == len(es)
    assert s["keep"] + s["delete_candidate"] + s["review"] == s["total"]
    assert s["delete_candidate"] == sum(e["action"] == "delete_candidate" for e in es)


def test_plan_classifies_expected_entries(cfg, sample, tmp_path_factory):
    plan = make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    by = {e["path"]: e for e in plan["entries"]}
    assert by["請求書_2024.txt"]["theme"] == "お金・保険・公的書類"
    assert by["dup (1).txt"]["action"] == "delete_candidate" and by["dup (1).txt"]["dest_dir"] == ""
    assert by["pw.txt"]["sensitive"] is True
    assert by["空"]["type"] == "folder" and by["空"]["action"] == "delete_candidate"
    assert by["sub/note.txt"]["path"] == "sub/note.txt"            # 区切りは常に /


def test_plan_does_not_touch_files(cfg, sample, tmp_path_factory):
    before = sorted(os.listdir(sample))
    make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    assert sorted(os.listdir(sample)) == before


def test_plan_excludes_own_output_dirs(cfg, sample, make_file, tmp_path_factory):
    make_file("_整理済み/2024/その他/done.txt")
    make_file("_to_delete/old.txt")
    plan = make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    assert not [e for e in plan["entries"] if e["path"].startswith(("_整理済み", "_to_delete"))]


def test_plan_roundtrip_save_load(cfg, sample, tmp_path_factory, tmp_path):
    plan = make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    p = api.save_plan(plan, str(tmp_path / "plan.json"))
    assert api.load_plan(p) == plan


def test_plan_to_apply_dry_run_end_to_end(cfg, sample, tmp_path_factory):
    plan = make_plan(cfg, sample, str(tmp_path_factory.mktemp("out")))
    res = api.apply_plan(plan, cfg=cfg)
    assert res["executed"] is False
    skipped = {s["path"] for s in res["skipped"]}
    assert "pw.txt" in skipped                                       # 機密は動かさない


def test_mock_client_returns_required_keys(cfg):
    out = llm.make_client(cfg, "mock").classify("x.txt", "2024-01-01", "text", "請求書 保険 契約")
    assert {"theme", "doc_date", "title", "kind", "is_sensitive", "confidence"} <= set(out)
    assert out["theme"] in cfg["themes"]


def test_merge_overrides_nested_dicts():
    base = {"a": {"x": 1, "y": 2}, "b": [1], "c": 1}
    over = {"a": {"y": 3}, "b": [2]}
    assert api._merge(base, over) == {"a": {"x": 1, "y": 3}, "b": [2], "c": 1}


def test_merge_puts_override_keys_first():
    """theme_keywords は上から順に判定する。個人用のキーが公開側の順序に埋もれないこと。"""
    base = {"k": {"A": 1, "B": 2, "C": 3}, "other": 0}
    over = {"k": {"Z": 9, "B": 5}}
    merged = api._merge(base, over)
    assert list(merged["k"]) == ["Z", "B", "A", "C"]
    assert merged["k"]["B"] == 5 and merged["other"] == 0


def test_local_theme_wins_over_public_theme_on_keyword_clash(cfg):
    from dlorg import rules
    name = "校内大会_案内.pdf"                      # 公開側では「学校・受験」ではなく未判定、語は「大会」
    local = {"theme_keywords": {"クラブ": "大会"}}
    merged = api._merge(cfg, local)
    it = rules.Item(name, name, ".pdf", "pdf", 1, 0, 0, name)
    assert rules.keyword_theme(merged, it) == "クラブ"


def test_mock_is_not_cached(cfg, tmp_path):
    from dlorg import rules
    it = rules.Item("請求書.pdf", "請求書.pdf", ".pdf", "pdf", 1, 0, 0, "請求書.pdf")
    cache = api.Cache(str(tmp_path / "c.jsonl"))
    out = api.ask(llm.make_client(cfg, "mock"), cache, cfg, str(tmp_path), it, "請求書 保険 契約", False)
    assert out["theme"] == "お金・保険・公的書類"
    assert cache.d == {} and not (tmp_path / "c.jsonl").exists()


def test_cli_plan_json_and_apply_dry_run(sample, tmp_path):
    out, plan = str(tmp_path / "o"), str(tmp_path / "plan.json")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    cmd = [sys.executable, os.path.join(ROOT, "organize.py")]
    r = subprocess.run(cmd + ["plan", "--model", "mock", "--target", sample, "--out", out, "--json", plan],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    assert r.returncode == 0, r.stderr
    jsonschema.validate(json.load(open(plan, encoding="utf-8")), SCHEMA)
    before = sorted(os.listdir(sample))
    r = subprocess.run(cmd + ["apply", plan, "--out", out], capture_output=True, text=True, encoding="utf-8", env=env)
    assert r.returncode == 0, r.stderr
    assert "dry-run" in r.stdout
    assert sorted(os.listdir(sample)) == before
