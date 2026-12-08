"""LLM を使えないときはルールだけで判定する（#34）。ゼロ設定（Ollama なし）でも plan が作れること。
--require-llm（設定の llm.require）なら、確かめずに従来どおり（全件失敗で終了コード 4）。"""
import copy
import json
import os

import jsonschema
import pytest

import organize
from dlorg import api, llm
from tests.conftest import ROOT

with open(os.path.join(ROOT, "schema", "plan.schema.json"), encoding="utf-8") as f:
    PLAN_SCHEMA = json.load(f)

DOWN = "Ollama に接続できない（http://127.0.0.1:11434）"
ANSWER = {"theme": "仕事・学習", "doc_date": "2024-02-03", "title": "会議メモ", "kind": "文書",
          "is_sensitive": False, "confidence": 0.9, "_sec": 0, "_json_ok": True}


class Fake:
    name, label, is_cloud = "ollama", "fake", False

    def __init__(self, up=True):
        self.up, self.calls, self.checks = up, 0, 0

    def health(self, timeout=3):
        self.checks += 1
        return (True, "") if self.up else (False, DOWN)

    def classify(self, *a, **k):
        self.calls += 1
        if not self.up:
            raise ConnectionError("refused")
        return dict(ANSWER)


@pytest.fixture
def folder(tmp_path, make_file):
    make_file("請求書_2024.txt", "請求書 2024-01-05 保険料 契約")
    make_file("download.txt", "会議のメモ")                 # 意味のない名前 → LLM に回る
    make_file("無題.txt", "打ち合わせ")
    return str(tmp_path)


@pytest.fixture
def outd(tmp_path_factory):
    return str(tmp_path_factory.mktemp("out"))


def use(monkeypatch, client):
    monkeypatch.setattr(llm, "make_client", lambda cfg, model: client)
    return client


def test_unavailable_llm_gives_a_rules_only_plan_and_exit_0(folder, outd, monkeypatch, capsys):
    c = use(monkeypatch, Fake(up=False))
    code = organize.main(["plan", "--model", "qwen3.5:4b", "--target", folder, "--out", outd, "--json", "-"])
    cap = capsys.readouterr()
    assert code == organize.EXIT_OK and c.calls == 0 and c.checks == 1      # 問い合わせない・確認は1回
    plan = json.loads(cap.out)
    jsonschema.validate(plan, PLAN_SCHEMA)
    assert plan["llm_unavailable"] == DOWN and plan["llm_offline"] == 2
    assert plan["llm_targets"] == 0 and plan["llm_errors"] == 0
    judged = [e for e in plan["entries"] if "LLM を使えなかったため、ルールだけで判定" in e["reasons"]]
    assert {e["path"] for e in judged} == {"download.txt", "無題.txt"}
    assert "--require-llm" in cap.err and "ルールだけで判定" in cap.err
    html = [f for f in os.listdir(outd) if f.endswith(".html")]
    with open(os.path.join(outd, html[0]), encoding="utf-8") as f:
        assert "ルール（キーワード）だけで判定" in f.read()


def test_require_llm_keeps_exit_4(folder, outd, monkeypatch, capsys):
    c = use(monkeypatch, Fake(up=False))
    code = organize.main(["plan", "--model", "qwen3.5:4b", "--target", folder, "--out", outd, "--json", "-",
                          "--require-llm"])
    plan = json.loads(capsys.readouterr().out)
    assert code == organize.EXIT_LLM and c.checks == 0 and c.calls == 2    # 確かめずに、従来どおり問い合わせる
    assert "llm_unavailable" not in plan and plan["llm_errors"] == plan["llm_targets"] == 2


def test_require_in_settings(cfg, folder, outd, monkeypatch):
    c = use(monkeypatch, Fake(up=False))
    s = copy.deepcopy(cfg)
    s["llm"]["require"] = True
    _, _, meta = api.plan_items(folder, "qwen3.5:4b", cfg=s, out_dir=outd)
    assert c.checks == 0 and meta["llm_errors"] == 2 and "llm_unavailable" not in meta


def test_available_llm_plan_is_unchanged(cfg, folder, outd, monkeypatch):
    c = use(monkeypatch, Fake(up=True))
    _, _, meta = api.plan_items(folder, "qwen3.5:4b", cfg=cfg, out_dir=outd)
    assert c.checks == 1 and c.calls == 2 and meta["llm_targets"] == 2
    assert "llm_unavailable" not in meta and "llm_offline" not in meta     # 使えたときの計画の形は変えない


def test_cached_answers_are_used_while_offline(cfg, folder, outd, monkeypatch):
    use(monkeypatch, Fake(up=True))
    api.plan_items(folder, "qwen3.5:4b", cfg=cfg, out_dir=outd)            # 答えがキャッシュに入る
    c = use(monkeypatch, Fake(up=False))
    items, _, meta = api.plan_items(folder, "qwen3.5:4b", cfg=cfg, out_dir=outd)
    assert c.calls == 0 and meta["llm_unavailable"] == DOWN
    assert meta["llm_offline"] == 0 and meta["llm_targets"] == 2           # キャッシュから答えた
    assert {i.rel: (i.llm or {}).get("title") for i in items if i.needs_llm} == {"download.txt": "会議メモ", "無題.txt": "会議メモ"}


def test_nothing_to_ask_means_no_check(cfg, tmp_path, outd, monkeypatch):
    c = use(monkeypatch, Fake(up=False))
    _, _, meta = api.plan_items(str(tmp_path), "qwen3.5:4b", cfg=cfg, out_dir=outd)    # 空のフォルダ
    assert c.checks == 0 and "llm_unavailable" not in meta


def test_cloud_is_not_checked(cfg, folder, outd, monkeypatch):
    class Cloud(Fake):
        is_cloud = True

        def health(self, timeout=3):
            pytest.fail("クラウドへ確認のアクセスをした")
    assert api.llm_unavailable(Cloud(), cfg) == ""
