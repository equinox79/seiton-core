"""訂正から学ぶ（#19）：記録 → 候補 → 確認済みだけ取り込み。設定は黙って書き換えない。
SEITON_HOME を一時フォルダにして、手元の実データ（*.local.*）に触れない。"""
import json
import os

import pytest

import organize
from dlorg import api, learn


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("SEITON_HOME", str(h))
    monkeypatch.setattr(learn, "_gold_rows", lambda cfg: [])
    monkeypatch.setattr(learn, "_fewshot_names", lambda cfg: set())
    return h


@pytest.fixture
def plan(cfg, make_file, tmp_path):
    make_file("町内会_回覧板.txt", "町内会の回覧板です。清掃は 2024年5月12日。")
    make_file("download.txt", "お知らせ")
    make_file("パスワード控え.txt", "password: x")
    return api.plan(str(tmp_path), model="mock", cfg=cfg, out_dir=str(tmp_path / "out"))


def test_record_keeps_the_original_judgment_and_replaces_older_corrections(cfg, home, plan):
    c = api.record_correction(plan, "町内会_回覧板.txt", {"theme": "住まい・管理組合", "title": "回覧板"}, cfg=cfg)
    assert c["before"]["theme"] == next(e["theme"] for e in plan["entries"] if e["path"] == "町内会_回覧板.txt")
    assert c["after"] == {"theme": "住まい・管理組合", "title": "回覧板"}
    assert "回覧板" in c["text"] and c["sensitive"] is False
    api.record_correction(plan, "町内会_回覧板.txt", {"theme": "住まい・管理組合", "doc_date": "2024-05-12"}, cfg=cfg)
    rows = learn._read(learn.corrections_path())
    assert len(rows) == 1 and rows[0]["after"] == {"theme": "住まい・管理組合", "doc_date": "2024-05-12"}
    assert learn.corrections_path().startswith(str(home))
    assert learn.corrections_path().endswith("corrections.local.jsonl")


def test_record_rejects_bad_input_and_keeps_sensitive_text_out(cfg, home, plan):
    with pytest.raises(ValueError):
        api.record_correction(plan, "nope.txt", {"theme": "その他"}, cfg=cfg)
    with pytest.raises(ValueError):
        api.record_correction(plan, "download.txt", {"theme": "無いテーマ"}, cfg=cfg)
    with pytest.raises(ValueError):
        api.record_correction(plan, "download.txt", {"doc_date": "2024/05/12"}, cfg=cfg)
    with pytest.raises(ValueError):
        api.record_correction(plan, "download.txt", {}, cfg=cfg)
    c = api.record_correction(plan, "パスワード控え.txt", {"title": "控え"}, cfg=cfg)
    assert c["sensitive"] is True and c["text"] == ""


def test_suggest_then_adopt_only_confirmed(cfg, home, plan, tmp_path):
    api.record_correction(plan, "町内会_回覧板.txt", {"theme": "住まい・管理組合", "title": "回覧板"}, cfg=cfg)
    api.record_correction(plan, "パスワード控え.txt", {"title": "控え"}, cfg=cfg)
    r = learn.suggest(cfg)
    kws = {(c["theme"], c["keyword"]) for c in r["candidates"] if c["type"] == "keyword"}
    assert kws == {("住まい・管理組合", "町内会"), ("住まい・管理組合", "回覧板")}
    shots = [c for c in r["candidates"] if c["type"] == "fewshot"]
    assert [s["example"]["name"] for s in shots] == ["町内会_回覧板.txt"]          # 機密は few-shot にしない
    assert shots[0]["example"]["answer"]["theme"] == "住まい・管理組合"
    assert shots[0]["example"]["answer"]["title"] == "回覧板"
    assert not any(c["confirmed"] for c in r["candidates"])

    # 何も確認していなければ、何も書かない。
    assert learn.adopt(cfg)["keyword"] == 0
    assert not (home / "config.local.json").exists()

    # 1つだけ確認する。もう一度 suggest しても confirmed は引き継ぐ。
    rows = learn._read(learn.candidates_path())
    for c in rows:
        c["confirmed"] = c["id"] in ("keyword:住まい・管理組合:町内会", "fewshot:町内会_回覧板.txt")
    learn._write(learn.candidates_path(), rows)
    assert sum(c["confirmed"] for c in learn.suggest(cfg)["candidates"]) == 2
    out = learn.adopt(cfg)
    assert (out["keyword"], out["fewshot"], out["remaining"]) == (1, 1, 1)
    local = json.loads((home / "config.local.json").read_text(encoding="utf-8"))
    assert local == {"theme_keywords_extra": {"住まい・管理組合": ["町内会"]}}
    shot_file = home / "prompts" / "fewshot.local.jsonl"
    lines = shot_file.read_text(encoding="utf-8").splitlines()
    public = open(os.path.join(os.path.dirname(api.__file__), "data", "prompts", "fewshot.jsonl"), encoding="utf-8").read().splitlines()
    assert lines[:len(public)] == public                                             # 同梱の例を写してから足す
    assert json.loads(lines[-1])["name"] == "町内会_回覧板.txt"


def test_apply_extra_keeps_theme_order(cfg):
    out = learn.apply_extra({**cfg, "theme_keywords_extra": {"住まい・管理組合": ["町内会", "回覧板"], "無いテーマ": ["x"]}})
    assert list(out["theme_keywords"]) == list(cfg["theme_keywords"])
    assert out["theme_keywords"]["住まい・管理組合"] == cfg["theme_keywords"]["住まい・管理組合"] + "|町内会|回覧板"
    assert learn.apply_extra(cfg) is cfg


def test_load_config_applies_extra_from_the_local_file(home, monkeypatch):
    monkeypatch.delenv("SEITON_LANGUAGE", raising=False)
    (home / "config.local.json").write_text(json.dumps({"theme_keywords_extra": {"健康・医療": ["整骨院"]}}), encoding="utf-8")
    c = api.load_config()
    assert c["theme_keywords"]["健康・医療"].endswith("|整骨院")


def test_gold_check_blocks_keywords_that_break_answers(cfg, home, monkeypatch, make_file, tmp_path):
    make_file("町内会_会費の請求.txt", "x")
    make_file("町内会_回覧.txt", "x")
    monkeypatch.setattr(learn, "_gold_rows", lambda c: [
        {"path": "町内会_会費の請求.txt", "theme": "お金・保険・公的書類"},
        {"path": "町内会_回覧.txt", "theme": "健康・医療"}])
    # 「健康・医療」は「お金」より上なので、語を足すと請求のファイルまで取ってしまう。
    assert learn.gold_check(cfg, str(tmp_path), "健康・医療", "町内会") == {"gold": 2, "fixed": 1, "broken": 1}
    assert learn.gold_check(cfg, str(tmp_path), "住まい・管理組合", "町内会") == {"gold": 2, "fixed": 0, "broken": 0}
    learn._write(learn.candidates_path(), [{"id": "keyword:健康・医療:町内会", "type": "keyword", "theme": "健康・医療",
                                            "keyword": "町内会", "check": {"gold": 2, "fixed": 1, "broken": 1},
                                            "confirmed": True}])
    out = learn.adopt(cfg)
    assert out["keyword"] == 0 and out["remaining"] == 1 and out["rejected"][0]["id"] == "keyword:健康・医療:町内会"


def test_cli_learn_record_suggest_adopt(cfg, home, plan, tmp_path, capsys):
    plan_file = tmp_path / "plan.json"
    api.save_plan(plan, str(plan_file))
    assert organize.main(["learn", "--record", str(plan_file), "--path", "町内会_回覧板.txt",
                          "--theme", "住まい・管理組合", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["after"] == {"theme": "住まい・管理組合"}
    assert organize.main(["learn", "--record", str(plan_file), "--path", "町内会_回覧板.txt",
                          "--theme", "無いテーマ", "--json"]) == 3
    capsys.readouterr()
    assert organize.main(["learn", "--target", str(tmp_path / "none"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["keyword"] == 2
    assert organize.main(["learn", "--adopt", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["remaining"] == 3
