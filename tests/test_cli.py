"""CLI の機械可読な出力（--json）と終了コードのテスト。

契約：--json のとき標準出力にはJSONだけ、進捗・メッセージは標準エラー。
終了コード 0 成功 / 1 一部失敗 / 2 引数 / 3 入力 / 4 LLM に接続できない。
"""
import json
import os
import subprocess
import sys

import jsonschema
import pytest

import organize
from dlorg import llm
from tests.conftest import ROOT


def _load(name):
    with open(os.path.join(ROOT, "schema", name), encoding="utf-8") as f:
        return json.load(f)


PLAN_SCHEMA, RESULT_SCHEMA = _load("plan.schema.json"), _load("result.schema.json")


@pytest.fixture
def outd(tmp_path_factory):
    """出力先。整理対象（sample）の外に置く。"""
    return tmp_path_factory.mktemp("out")


@pytest.fixture
def sample(tmp_path, make_file):
    make_file("請求書_2024.txt", "請求書 2024-01-05 保険料 契約")
    make_file("dup.txt", "same")
    make_file("dup (1).txt", "same")
    make_file("pw.txt", "パスワード: abc")
    make_file("sub/note.txt", "メモ")
    (tmp_path / "空").mkdir()
    return str(tmp_path)


def cli(*args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), *args],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    return r


def files(root):
    return sorted(os.path.relpath(os.path.join(dp, f), root) for dp, _, fs in os.walk(root) for f in fs)


def make_plan_file(sample, outd):
    out, plan = str(outd), str(outd / "plan.json")
    r = cli("plan", "--model", "mock", "--target", sample, "--out", out, "--json", plan)
    assert r.returncode == 0, r.stderr
    return out, plan


# ---------- plan --json - ----------
def test_plan_json_stdout_is_pure_json_and_progress_goes_to_stderr(sample, outd):
    before = files(sample)
    r = cli("plan", "--model", "mock", "--target", sample, "--out", str(outd), "--json", "-")
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)                       # 標準出力はJSONだけ（他の文字が混ざると失敗する）
    jsonschema.validate(plan, PLAN_SCHEMA)
    assert "[1/4]" in r.stderr and "[4/4]" in r.stderr
    assert files(sample) == before                    # plan は何も動かさない


def test_plan_json_equals_sign_form(sample, outd):
    r = cli("plan", "--model", "mock", "--target", sample, "--out", str(outd), "--json=-")
    assert r.returncode == 0, r.stderr
    jsonschema.validate(json.loads(r.stdout), PLAN_SCHEMA)


def test_plan_without_json_dash_still_prints_progress_to_stdout(sample, outd):
    r = cli("plan", "--model", "mock", "--target", sample, "--out", str(outd))
    assert r.returncode == 0 and "[4/4]" in r.stdout


def test_plan_missing_target_is_input_error(tmp_path, outd):
    r = cli("plan", "--model", "mock", "--target", str(tmp_path / "nothing"), "--out", str(outd), "--json", "-")
    assert r.returncode == organize.EXIT_INPUT
    err = json.loads(r.stdout)
    jsonschema.validate(err, RESULT_SCHEMA)
    assert err["error"]["code"] == 3


def test_usage_error_is_exit_2():
    assert cli("plan", "--no-such-option").returncode == organize.EXIT_USAGE


# ---------- apply / undo --json ----------
def test_apply_dry_run_json(sample, outd):
    out, plan = make_plan_file(sample, outd)
    before = files(sample)
    r = cli("apply", plan, "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    res = json.loads(r.stdout)
    jsonschema.validate(res, RESULT_SCHEMA)
    assert res["command"] == "apply" and res["executed"] is False and res["log"] is None
    assert "dry-run" in r.stderr
    assert files(sample) == before


def test_apply_execute_then_undo_json(sample, outd):
    out, plan = make_plan_file(sample, outd)
    before = files(sample)
    r = cli("apply", plan, "--execute", "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    res = json.loads(r.stdout)
    jsonschema.validate(res, RESULT_SCHEMA)
    assert res["executed"] is True and res["moved"] > 0 and res["failed"] == 0 and os.path.exists(res["log"])
    assert files(sample) != before

    r = cli("undo", res["log"], "--json")
    assert r.returncode == 0, r.stderr
    back = json.loads(r.stdout)
    jsonschema.validate(back, RESULT_SCHEMA)
    assert back["command"] == "undo" and back["restored"] == res["moved"] and back["skipped"] == []
    assert files(sample) == before                    # 移動したファイルが全部元の場所へ戻る（空フォルダは残るだけ）


def test_undo_with_unrestorable_file_is_partial_failure(sample, outd):
    out, plan = make_plan_file(sample, outd)
    res = json.loads(cli("apply", plan, "--execute", "--out", out, "--json").stdout)
    src = res["moves"][0]["src"]
    with open(src, "w", encoding="utf-8") as f:       # 元の場所に別のファイルを置く → 戻せない
        f.write("another")
    r = cli("undo", res["log"], "--json")
    assert r.returncode == organize.EXIT_PARTIAL
    back = json.loads(r.stdout)
    jsonschema.validate(back, RESULT_SCHEMA)
    assert any(s["path"] == src for s in back["skipped"])


@pytest.mark.parametrize("cmd", ["apply", "undo"])
def test_missing_input_file_is_exit_3_with_json_error(cmd, tmp_path):
    r = cli(cmd, str(tmp_path / "nothing"), "--json")
    assert r.returncode == organize.EXIT_INPUT
    err = json.loads(r.stdout)
    jsonschema.validate(err, RESULT_SCHEMA)
    assert err["error"]["code"] == 3 and r.stderr.strip()


@pytest.mark.parametrize("body", ["{not json", '{"schema_version": 1}', '{"schema_version": 9, "root": "x", "entries": []}',
                                  '{"schema_version": 1, "root": "x", "entries": [{"path": "a"}]}'])
def test_broken_plan_is_exit_3(body, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(body, encoding="utf-8")
    r = cli("apply", str(bad), "--json")
    assert r.returncode == organize.EXIT_INPUT, r.stderr
    assert json.loads(r.stdout)["error"]["code"] == 3


def test_undo_log_with_wrong_columns_is_exit_3(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    r = cli("undo", str(bad), "--json")
    assert r.returncode == organize.EXIT_INPUT, r.stderr


# ---------- LLM に接続できない ----------
class _Down:
    def classify(self, *a, **k):
        raise ConnectionError("refused")


def test_plan_exits_4_when_every_llm_call_fails(sample, outd, monkeypatch, capsys):
    monkeypatch.setattr(llm, "make_client", lambda cfg, model: _Down())
    code = organize.main(["plan", "--model", "dummy", "--target", sample, "--out", str(outd), "--json", "-"])
    cap = capsys.readouterr()
    assert code == organize.EXIT_LLM
    plan = json.loads(cap.out)                        # 計画JSON自体は出る（LLMエラーは理由に残る）
    jsonschema.validate(plan, PLAN_SCHEMA)
    assert plan["llm_targets"] > 0 and plan["llm_errors"] == plan["llm_targets"]
    assert "接続できません" in cap.err


def test_plan_with_mock_reports_zero_llm_errors(sample, outd, capsys):
    code = organize.main(["plan", "--model", "mock", "--target", sample, "--out", str(outd), "--json", "-"])
    plan = json.loads(capsys.readouterr().out)
    assert code == 0 and plan["llm_errors"] == 0
