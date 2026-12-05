"""定期実行（run）: plan → dry-run → HTMLレポート。ファイルは動かさない。
LLM が止まっていたら何もしない／同時に2つ動かさない／結果は out/ に残る。"""
import copy
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error

import jsonschema
import pytest

import organize
from dlorg import llm, runner
from tests.conftest import ROOT


def _load(name):
    with open(os.path.join(ROOT, "schema", name), encoding="utf-8") as f:
        return json.load(f)


RUN_SCHEMA = _load("run.schema.json")


@pytest.fixture
def outd(tmp_path_factory):
    """出力先。整理対象の外に置く。"""
    return str(tmp_path_factory.mktemp("out"))


@pytest.fixture
def folder(tmp_path, make_file):
    make_file("請求書_2024.txt", "請求書 2024-01-05 保険料 契約")
    make_file("download.txt", "会議のメモ")                 # 意味のない名前 → LLM に回る
    make_file("dup.txt", "same")
    make_file("dup (1).txt", "same")
    return str(tmp_path)


def files(root):
    return sorted(os.path.relpath(os.path.join(dp, f), root) for dp, _, fs in os.walk(root) for f in fs)


class Fake:
    """LLM の代わり。health と classify を差し替えられる。"""
    name, is_cloud = "ollama", False

    def __init__(self, health=(True, ""), classify=None):
        self._health, self._classify = health, classify

    def health(self, timeout=3):
        return self._health

    def classify(self, *a, **k):
        if self._classify:
            return self._classify()
        return {"theme": "仕事・学習", "doc_date": "", "title": "会議メモ", "kind": "文書",
                "is_sensitive": False, "confidence": 0.9, "_sec": 0, "_json_ok": True}


def use(monkeypatch, client):
    monkeypatch.setattr(llm, "make_client", lambda cfg, model: client)


def history(out):
    with open(os.path.join(out, "run_history.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f]


# ---------- 正常系 ----------
def test_run_writes_report_and_never_touches_files(cfg, folder, outd):
    before = files(folder)
    rec = runner.run(cfg, folder, "mock", out_dir=outd)
    assert rec["status"] == "ok" and rec["exit_code"] == 0 and rec["reason"] == ""
    jsonschema.validate(rec, RUN_SCHEMA)
    assert files(folder) == before                                   # ファイルは動かさない
    assert not os.path.exists(os.path.join(folder, "_整理済み")) and not os.path.exists(os.path.join(folder, "_to_delete"))
    assert os.path.exists(os.path.join(rec["run_dir"], "plan.json")) and os.path.exists(rec["report"])
    assert all(os.path.exists(os.path.join(rec["run_dir"], n)) for n in rec["files"].values())
    assert rec["preview"]["would_quarantine"] == 1 and rec["summary"]["total"] == 4
    assert not os.path.exists(os.path.join(outd, "run.lock"))        # ロックは解放される


def test_run_leaves_last_run_latest_html_and_history(cfg, folder, outd):
    rec = runner.run(cfg, folder, "mock", out_dir=outd)
    with open(os.path.join(outd, "last_run.json"), encoding="utf-8") as f:
        assert json.load(f) == rec
    with open(os.path.join(outd, "latest.html"), encoding="utf-8") as f:
        latest = f.read()
    assert "dup (1).txt" in latest and "dry-run" in latest and "seiton apply" in latest
    stamp = os.path.basename(rec["run_dir"])
    assert f'href="runs/{stamp}/plan.json"' in latest                 # latest.html から run フォルダへ辿れる
    with open(rec["report"], encoding="utf-8") as f:
        assert 'href="plan.json"' in f.read()                         # run フォルダ内のレポートは相対のまま
    assert [h["status"] for h in history(outd)] == ["ok"]


def test_plan_json_of_a_run_can_be_applied_afterwards(cfg, folder, outd):
    from dlorg import api
    rec = runner.run(cfg, folder, "mock", out_dir=outd)
    res = api.apply_plan(api.load_plan(rec["plan"]), execute=False, cfg=cfg)
    assert res["executed"] is False and len(res["moves"]) == rec["preview"]["would_move"] + rec["preview"]["would_quarantine"]


# ---------- LLM が止まっている ----------
def test_run_does_nothing_when_llm_is_down(cfg, folder, outd, monkeypatch):
    use(monkeypatch, Fake(health=(False, "Ollama に接続できない（http://127.0.0.1:11434）")))
    monkeypatch.setattr(runner.api, "plan_items", lambda *a, **k: pytest.fail("LLM が止まっているのに計画を作った"))
    before = files(folder)
    rec = runner.run(cfg, folder, "qwen3.5:4b", out_dir=outd)
    assert rec["status"] == "skipped" and rec["exit_code"] == 0 and "接続できない" in rec["reason"]
    jsonschema.validate(rec, RUN_SCHEMA)
    assert files(folder) == before and not os.path.exists(os.path.join(outd, "runs"))
    with open(os.path.join(outd, "latest.html"), encoding="utf-8") as f:
        assert "接続できない" in f.read()                              # 止まっていることが latest.html で分かる
    with open(os.path.join(outd, "last_run.json"), encoding="utf-8") as f:
        assert json.load(f)["status"] == "skipped"


def test_run_with_missing_model_is_skipped_with_pull_hint(cfg, folder, outd, monkeypatch):
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: {"models": [{"name": "other:7b"}]})
    rec = runner.run(cfg, folder, "qwen3.5:4b", out_dir=outd)
    assert rec["status"] == "skipped" and "ollama pull qwen3.5:4b" in rec["reason"]


# ---------- 同時実行 ----------
def test_run_is_skipped_while_another_run_holds_the_lock(cfg, folder, outd):
    lock = os.path.join(outd, "run.lock")
    open(lock, "w").close()
    rec = runner.run(cfg, folder, "mock", out_dir=outd)
    assert rec["status"] == "skipped" and rec["exit_code"] == 0 and "前回の実行" in rec["reason"]
    assert os.path.exists(lock)                                       # 他の実行のロックは消さない
    assert not os.path.exists(os.path.join(outd, "last_run.json"))    # 実行中の方の結果を上書きしない
    assert history(outd)[-1]["status"] == "skipped"


def test_stale_lock_is_ignored(cfg, folder, outd):
    lock = os.path.join(outd, "run.lock")
    open(lock, "w").close()
    old = time.time() - 7 * 3600
    os.utime(lock, (old, old))
    rec = runner.run(cfg, folder, "mock", out_dir=outd)
    assert rec["status"] == "ok" and not os.path.exists(lock)


# ---------- 失敗 ----------
def test_unexpected_error_is_recorded_and_lock_released(cfg, folder, outd, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("壊れた")
    monkeypatch.setattr(runner.api, "plan_items", boom)
    rec = runner.run(cfg, folder, "mock", out_dir=outd)
    assert rec["status"] == "error" and rec["exit_code"] == 1 and "RuntimeError" in rec["reason"]
    jsonschema.validate(rec, RUN_SCHEMA)
    assert "Traceback" in open(os.path.join(rec["run_dir"], "error.txt"), encoding="utf-8").read()
    assert not os.path.exists(os.path.join(outd, "run.lock"))
    assert json.load(open(os.path.join(outd, "last_run.json"), encoding="utf-8"))["status"] == "error"


def test_all_llm_calls_failing_is_exit_4_but_report_is_kept(cfg, folder, outd, monkeypatch):
    def down():
        raise ConnectionError("refused")
    use(monkeypatch, Fake(classify=down))
    rec = runner.run(cfg, folder, "qwen3.5:4b", out_dir=outd)
    assert rec["status"] == "error" and rec["exit_code"] == 4 and "全て失敗" in rec["reason"]
    assert os.path.exists(rec["plan"]) and os.path.exists(rec["report"])


def test_missing_target_folder_is_exit_3(cfg, tmp_path, outd):
    rec = runner.run(cfg, str(tmp_path / "nothing"), "mock", out_dir=outd)
    assert rec["status"] == "error" and rec["exit_code"] == 3 and "見つからない" in rec["reason"]
    jsonschema.validate(rec, RUN_SCHEMA)


def test_cloud_provider_not_enabled_is_exit_3(cfg, folder, outd):
    rec = runner.run(cfg, folder, "claude", out_dir=outd)
    assert rec["status"] == "error" and rec["exit_code"] == 3 and "enabled" in rec["reason"]


def test_cloud_without_confirmation_is_exit_5_and_sends_nothing(cfg, folder, outd, monkeypatch):
    c = copy.deepcopy(cfg)
    c["providers"]["claude"]["enabled"] = True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    sent = []
    monkeypatch.setattr(llm, "_post_json", lambda *a, **k: sent.append(a) or {})
    rec = runner.run(c, folder, "claude", out_dir=outd)                # confirm なし（無人実行）
    assert rec["status"] == "error" and rec["exit_code"] == 5 and sent == []


# ---------- 古い結果の整理 ----------
def test_old_runs_are_pruned_but_other_files_are_not(cfg, folder, outd):
    runs = os.path.join(outd, "runs")
    for n in ("20200101-000000", "20200102-000000", "20200103-000000", "20200104-000000"):
        os.makedirs(os.path.join(runs, n))
    os.makedirs(os.path.join(runs, "my-notes"))
    open(os.path.join(runs, "readme.txt"), "w").close()
    c = copy.deepcopy(cfg)
    c["schedule"]["keep_runs"] = 2
    rec = runner.run(c, folder, "mock", out_dir=outd)
    left = sorted(os.listdir(runs))
    assert os.path.basename(rec["run_dir"]) in left and "20200104-000000" in left      # 新しい2件
    assert "20200101-000000" not in left and "20200103-000000" not in left
    assert "my-notes" in left and "readme.txt" in left                                 # 時刻の名前以外は消さない


# ---------- health ----------
def test_ollama_health(cfg, monkeypatch):
    c = llm.make_client(cfg, "qwen3.5:4b")
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: {"models": [{"name": "qwen3.5:4b", "model": "qwen3.5:4b"}]})
    assert c.health() == (True, "")
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: {"models": [{"name": "other:1b"}]})
    ok, why = c.health()
    assert ok is False and "ollama pull" in why

    def refuse(*a, **k):
        raise urllib.error.URLError("refused")
    monkeypatch.setattr(llm, "_get_json", refuse)
    ok, why = c.health()
    assert ok is False and "接続できない" in why


def test_ollama_health_accepts_latest_tag(cfg, monkeypatch):
    c = llm.make_client(cfg, "llama3")
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: {"models": [{"name": "llama3:latest"}]})
    assert c.health() == (True, "")


def test_openai_compat_health(cfg, monkeypatch):
    c = llm.make_client(cfg, "lmstudio/foo")
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: {"data": []})
    assert c.health() == (True, "")

    def not_found(*a, **k):
        raise urllib.error.HTTPError("u", 404, "nf", {}, None)
    monkeypatch.setattr(llm, "_get_json", not_found)
    assert c.health() == (True, "")                                    # サーバーは答えている

    def refuse(*a, **k):
        raise urllib.error.URLError("refused")
    monkeypatch.setattr(llm, "_get_json", refuse)
    assert c.health()[0] is False


def test_cloud_health_does_not_touch_the_network(cfg, monkeypatch):
    c = copy.deepcopy(cfg)
    c["providers"]["claude"]["enabled"] = True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: pytest.fail("クラウドへ確認のアクセスをした"))
    assert llm.make_client(c, "claude").health() == (True, "")
    assert llm.make_client(cfg, "mock").health() == (True, "")


# ---------- CLI ----------
def cli(*args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), *args],
                          capture_output=True, text=True, encoding="utf-8", env=env)


def test_cli_run_json_stdout_is_pure_and_matches_schema(folder, outd):
    r = cli("run", "--model", "mock", "--target", folder, "--out", outd, "--json")
    assert r.returncode == 0, r.stderr
    rec = json.loads(r.stdout)
    jsonschema.validate(rec, RUN_SCHEMA)
    assert rec["status"] == "ok" and "結果: ok" in r.stderr and "[1/4]" in r.stderr


def test_cli_run_exit_code_follows_the_record(tmp_path, outd):
    r = cli("run", "--model", "mock", "--target", str(tmp_path / "nothing"), "--out", outd, "--json")
    assert r.returncode == organize.EXIT_INPUT
    assert json.loads(r.stdout)["exit_code"] == 3


def test_cli_run_text_mode(folder, outd):
    r = cli("run", "--model", "mock", "--target", folder, "--out", outd)
    assert r.returncode == 0 and "結果: ok" in r.stdout and "latest.html" in r.stdout


# ---------- タスク登録スクリプト ----------
def _task_count(shell):
    r = subprocess.run([shell, "-NoProfile", "-Command",
                        "(Get-ScheduledTask -TaskName 'Seiton-core' -ErrorAction SilentlyContinue | Measure-Object).Count"],
                       capture_output=True, text=True)
    return int(r.stdout.strip())


@pytest.mark.skipif(os.name != "nt", reason="タスクスケジューラーは Windows")
def test_register_task_script_dry_run_registers_nothing():
    script = os.path.join(ROOT, "register_task.ps1")
    with open(script, "rb") as f:
        assert f.read(3) == b"\xef\xbb\xbf"                           # BOM（Windows PowerShell 5.1 で日本語が化けない）
    shell = shutil.which("powershell") or shutil.which("pwsh")
    before = _task_count(shell)
    r = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-DryRun", "-At", "21:30"],
                       capture_output=True, timeout=120)
    out = r.stdout.decode("utf-8", "replace") + r.stdout.decode("cp932", "replace")
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "[DryRun]" in out and "run --target" in out and "21:30" in out
    assert _task_count(shell) == before                               # 登録も解除もしていない


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 5.1 の読み込み")
def test_build_script_has_bom_too():
    with open(os.path.join(ROOT, "build_exe.ps1"), "rb") as f:
        assert f.read(3) == b"\xef\xbb\xbf"