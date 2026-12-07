"""rules-check（キーワード辞書の点検。#22）。何も動かさず、LLM も使わない。"""
import json
import os
import re

import organize
from dlorg import rulecheck, rules


def test_split_keywords_keeps_groups_classes_and_global_flags():
    assert rulecheck.split_keywords("a|b(c|d)|[x|y]|e\\|f") == ["a", "b(c|d)", "[x|y]", "e\\|f"]
    ks = rulecheck.split_keywords("(?i)invoice|receipt")
    assert ks == ["(?i)invoice", "(?i)receipt"]
    assert re.search(ks[1], "RECEIPT.pdf")                       # 分けてもフラグが効く
    assert rulecheck.split_keywords("旅行|(?i:trip)") == ["旅行", "(?i:trip)"]


def test_every_bundled_keyword_compiles_and_means_the_same(cfg):
    """同梱の辞書は、分けたキーワードのどれかに当たる ⇔ 元の正規表現に当たる。"""
    samples = ["請求書.pdf", "INVOICE_1.pdf", "Trip-plan.docx", "setup.exe", "a.kdbx", "マンション理事会.pdf", "x.txt"]
    for pat in cfg["theme_keywords"].values():
        ks = [re.compile(k) for k in rulecheck.split_keywords(pat)]
        for s in samples:
            assert bool(re.search(pat, s)) == any(k.search(s) for k in ks), (pat, s)


def test_name_words():
    assert rulecheck.name_words("2024年度_保護者会のお知らせ_Newsletter.pdf") == {"年度", "保護者会", "newsletter"}
    assert rulecheck.name_words("IMG_0001.jpg") == {"img"}
    assert "スクリーンショット" in rulecheck.name_words("スクリーンショット 2024-01-01.png")


def test_check_reports_hits_unused_overlaps_and_suggestions(cfg, make_file, tmp_path):
    make_file("請求書_2024.pdf", "x")                              # パスで「お金」
    make_file("メモ.txt", "保険の請求と領収の控え")                 # 本文の2語以上で「お金」
    make_file("setup_請求.exe")                                    # パスが2テーマ（上の「お金」が勝つ）
    make_file("町内会_回覧板_1.txt", "x")                           # どれにも当たらない → 候補の語「町内会」「回覧板」
    make_file("町内会_回覧板_2.txt", "x")
    make_file("photo.jpg")                                         # 種類で決まる
    r = rulecheck.check(str(tmp_path), cfg)
    assert r["files"] == 6
    assert r["decided"] == {"path": 2, "text": 1, "media": 1, "photo_zip": 0, "undecided": 2}
    money = next(t for t in r["themes"] if t["theme"] == "お金・保険・公的書類")
    assert (money["path_files"], money["text_files"]) == (2, 1)
    seikyu = next(k for k in money["keywords"] if k["keyword"] == "(?i)請求")
    assert (seikyu["path_hits"], seikyu["text_hits"]) == (2, 1)
    assert "請求書_2024.pdf" in seikyu["examples"]
    assert r["overlaps"] == [{"path": "setup_請求.exe", "themes": ["お金・保険・公的書類", "PC・IT・ソフト"],
                              "chosen": "お金・保険・公的書類"}]
    assert {"theme": "健康・医療", "keyword": "病院"} in r["unused"]
    assert {"theme": "お金・保険・公的書類", "keyword": "(?i)請求"} not in r["unused"]
    words = {s["word"]: s["files"] for s in r["suggestions"]}
    assert words == {"町内会": 2, "回覧板": 2}
    # 判定は rules.keyword_theme と食い違わない（パス・本文で決まった数が同じ）。
    items, _ = rules.scan(str(tmp_path))
    decided = [rules.keyword_theme(cfg, it, open(os.path.join(tmp_path, it.rel), encoding="utf-8").read()
                                   if it.ext == ".txt" else "") for it in items]
    assert sum(1 for d in decided if d == "お金・保険・公的書類") == 3
    # 何も動かしていない。
    assert sorted(os.listdir(tmp_path)) == sorted(["請求書_2024.pdf", "メモ.txt", "setup_請求.exe", "町内会_回覧板_1.txt",
                                                   "町内会_回覧板_2.txt", "photo.jpg"])


def test_cli_rules_check_json(make_file, tmp_path, capsys):
    make_file("請求書.pdf")
    assert organize.main(["rules-check", "--target", str(tmp_path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["command"] == "rules-check" and out["schema_version"] == 1 and out["files"] == 1
    assert organize.main(["rules-check", "--target", str(tmp_path / "nope"), "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["error"]["code"] == 3
