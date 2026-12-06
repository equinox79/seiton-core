"""MCP サーバー（dlorg/mcp_server.py）のテスト。Service は SDK なしで、道具の公開は SDK があるときだけ試す。

確かめること: 道具は plan / explain / apply_plan の3つだけ／計画は plan_id で参照し書き換えられない／
dry-run を済ませた計画だけ実行できる（exclude も同じ）／実行した計画は使い回せない／--read-only／
機密・要確認は動かない／未知の exclude は何もしない／標準出力はプロトコル専用。
"""
import copy
import json
import os
import subprocess
import sys

import pytest

from dlorg import mcp_server
from dlorg.mcp_server import Service, ServiceError
from tests.conftest import ROOT


@pytest.fixture
def svc_cfg(cfg):
    c = copy.deepcopy(cfg)
    c["detectors"] = []
    return c


@pytest.fixture
def folder(make_file, tmp_path):
    make_file("D/memo_a.txt", "meeting notes about the project plan", 30)
    make_file("D/memo_b.txt", "meeting notes about the project plan", 30)        # 同じ中身（重複）
    make_file("D/wifi.txt", "wifi password: correct-horse-battery-staple", 30)     # 機密
    make_file("D/recent.txt", "fresh file", 0)                                     # 新しすぎて動かさない
    return str(tmp_path / "D")


def make(svc_cfg, tmp_path, **kw):
    return Service(svc_cfg, str(tmp_path / "out"), **kw)


def moved_names(root):
    return sorted(os.path.relpath(os.path.join(dp, f), root).replace("\\", "/")
                  for dp, _, fs in os.walk(root) for f in fs)


# ---------- Service（SDK なし） ----------
def test_plan_returns_id_summary_and_changes_nothing(svc_cfg, tmp_path, folder):
    before = moved_names(folder)
    r = make(svc_cfg, tmp_path).plan(folder, "mock")
    assert r["plan_id"] and r["summary"]["total"] == 4 and len(r["entries"]) == 4
    assert r["entries"][0]["action"] != "keep" or all(e["action"] == "keep" for e in r["entries"])
    assert moved_names(folder) == before


def test_plan_entries_carry_metadata_only(svc_cfg, tmp_path, folder):
    r = make(svc_cfg, tmp_path).plan(folder, "mock")
    blob = json.dumps(r)
    assert "correct-horse-battery-staple" not in blob and "meeting notes" not in blob
    assert set(r["entries"][0]) == {"path", "action", "theme", "dest_dir", "new_name", "sensitive"}


def test_plan_errors_are_readable(svc_cfg, tmp_path):
    s = make(svc_cfg, tmp_path)
    with pytest.raises(ServiceError, match="not found"):
        s.plan(str(tmp_path / "nope"), "mock")
    with pytest.raises(ServiceError, match="limit"):
        s.plan(str(tmp_path), "mock", limit=-1)
    with pytest.raises(ServiceError, match="claude"):
        s.plan(str(tmp_path), "claude")                       # クラウドは既定で無効（設定の誤りが読める文面で届く）


def test_explain_summary_and_one_file(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path)
    pid = s.plan(folder, "mock")["plan_id"]
    ov = s.explain(pid)
    assert ov["summary"]["total"] == 4 and "by_theme" in ov and "action_meaning" in ov
    e = s.explain(pid, "wifi.txt")
    assert e["sensitive"] is True and "Contents are not shown" in e["note"]
    assert "password" not in json.dumps(e)
    assert s.explain(pid, "wifi.txt")["path"] == s.explain(pid, "\\wifi.txt")["path"]      # 区切りの違いは吸収
    with pytest.raises(ServiceError, match="No such path"):
        s.explain(pid, "ghost.txt")
    with pytest.raises(ServiceError, match="Unknown plan_id"):
        s.explain("deadbeef0000")


def test_dry_run_first_then_execute_then_plan_is_used_up(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path)
    pid = s.plan(folder, "mock")["plan_id"]
    before = moved_names(folder)
    with pytest.raises(ServiceError, match="dry run first"):
        s.apply_plan(pid, execute=True)                       # いきなり実行はできない
    d = s.apply_plan(pid)
    assert d["executed"] is False and moved_names(folder) == before and "next" in d
    r = s.apply_plan(pid, execute=True)
    assert r["executed"] is True and r["moved"] == d["planned_moves"] >= 1 and r["failed"] == 0
    assert r["log"].startswith("apply_log_") and "undo" in r
    after = moved_names(folder)
    assert "wifi.txt" in after and "recent.txt" in after       # 機密・新しいものは動かない
    with pytest.raises(ServiceError, match="Unknown plan_id"):
        s.apply_plan(pid, execute=True)                       # 使い回せない


def test_exclude_must_match_the_dry_run_and_only_removes(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path)
    pid = s.plan(folder, "mock")["plan_id"]
    full = s.apply_plan(pid)
    assert full["planned_moves"] >= 2
    victim = full["moves"][0]["from"]
    part = s.apply_plan(pid, exclude=[victim])
    assert part["planned_moves"] == full["planned_moves"] - 1
    with pytest.raises(ServiceError, match="dry run first"):
        s.apply_plan(pid, execute=True)                       # 直近の dry-run は exclude 付き。除外なしの実行は通らない
    s.apply_plan(pid, exclude=[])
    assert s.apply_plan(pid, execute=True, exclude=[])["moved"] == full["planned_moves"]


def test_execute_with_exclude_leaves_that_file(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path)
    pid = s.plan(folder, "mock")["plan_id"]
    victim = s.apply_plan(pid)["moves"][0]["from"]
    s.apply_plan(pid, exclude=[victim])
    r = s.apply_plan(pid, execute=True, exclude=[victim])
    assert victim not in [m["from"] for m in r["moves"]]
    assert os.path.exists(os.path.join(folder, victim))


def test_unknown_exclude_does_nothing(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path)
    pid = s.plan(folder, "mock")["plan_id"]
    with pytest.raises(ServiceError, match="not in the plan"):
        s.apply_plan(pid, exclude=["memo_typo.txt"])
    with pytest.raises(ServiceError):
        s.apply_plan(pid, exclude="memo_a.txt")               # 配列でない
    with pytest.raises(ServiceError):
        s.apply_plan(pid, execute="yes")


def test_read_only_never_executes(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path, read_only=True)
    pid = s.plan(folder, "mock")["plan_id"]
    s.apply_plan(pid)
    before = moved_names(folder)
    with pytest.raises(ServiceError, match="read-only"):
        s.apply_plan(pid, execute=True)
    assert moved_names(folder) == before


def test_old_plans_are_forgotten(svc_cfg, tmp_path, folder, monkeypatch):
    monkeypatch.setattr(mcp_server, "MAX_PLANS", 2)
    s = make(svc_cfg, tmp_path)
    ids = [s.plan(folder, "mock")["plan_id"] for _ in range(3)]
    with pytest.raises(ServiceError, match="Unknown plan_id"):
        s.explain(ids[0])
    s.explain(ids[2])


def test_a_stale_file_is_skipped_at_apply_time(svc_cfg, tmp_path, folder):
    s = make(svc_cfg, tmp_path)
    pid = s.plan(folder, "mock")["plan_id"]
    d = s.apply_plan(pid)
    victim = d["moves"][0]["from"]
    with open(os.path.join(folder, victim), "a", encoding="utf-8") as f:
        f.write("edited after the plan")                       # 計画のあとで書き換わった
    d2 = s.apply_plan(pid)
    assert victim not in [m["from"] for m in d2["moves"]]
    assert any(x["path"] == victim for x in d2["skipped"])


# ---------- SDK を通した公開 ----------
@pytest.fixture
def sdk():
    return pytest.importorskip("mcp.server.mcpserver")


def run_async(fn):
    anyio = pytest.importorskip("anyio")
    return anyio.run(fn)


def text_of(result):
    return json.loads(result.content[0].text)


def test_only_three_tools_with_honest_annotations(sdk, svc_cfg, tmp_path):
    from mcp import Client

    async def go():
        async with Client(mcp_server.build_server(make(svc_cfg, tmp_path))) as c:
            return (await c.list_tools()).tools

    tools = {t.name: t for t in run_async(go)}
    assert set(tools) == {"plan", "explain", "apply_plan"}
    assert tools["plan"].annotations.read_only_hint is True
    assert tools["explain"].annotations.read_only_hint is True
    assert tools["apply_plan"].annotations.read_only_hint is False
    assert set(tools["apply_plan"].input_schema["properties"]) == {"plan_id", "execute", "exclude"}
    assert tools["apply_plan"].input_schema["required"] == ["plan_id"]
    assert "allow_cloud" not in json.dumps([t.input_schema for t in tools.values()])     # 呼び出し側は決められない


def test_full_flow_over_the_protocol(sdk, svc_cfg, tmp_path, folder):
    from mcp import Client

    async def go():
        async with Client(mcp_server.build_server(make(svc_cfg, tmp_path))) as c:
            p = text_of(await c.call_tool("plan", {"target": folder, "model": "mock"}))
            ex = text_of(await c.call_tool("explain", {"plan_id": p["plan_id"], "path": "wifi.txt"}))
            bad = await c.call_tool("apply_plan", {"plan_id": p["plan_id"], "execute": True})
            dry = text_of(await c.call_tool("apply_plan", {"plan_id": p["plan_id"]}))
            done = text_of(await c.call_tool("apply_plan", {"plan_id": p["plan_id"], "execute": True}))
            gone = await c.call_tool("explain", {"plan_id": p["plan_id"]})
            return p, ex, bad, dry, done, gone

    p, ex, bad, dry, done, gone = run_async(go)
    assert p["summary"]["total"] == 4 and ex["sensitive"] is True
    assert bad.is_error and "dry run first" in bad.content[0].text            # 手順違反の理由が呼び出し側に届く
    assert dry["executed"] is False and done["executed"] is True and done["moved"] == dry["planned_moves"]
    assert gone.is_error and "Unknown plan_id" in gone.content[0].text


def test_stdio_stdout_carries_only_the_protocol(sdk, tmp_path):
    from mcp import Client, StdioServerParameters
    env = {**os.environ, "SEITON_HOME": str(tmp_path / "home"), "PYTHONIOENCODING": "utf-8"}
    params = StdioServerParameters(command=sys.executable,
                                   args=["-X", "utf8", os.path.join(ROOT, "organize.py"), "mcp", "--read-only",
                                         "--out", str(tmp_path / "out")], env=env)

    async def go():
        async with Client(params) as c:
            return [t.name for t in (await c.list_tools()).tools]

    assert sorted(run_async(go)) == ["apply_plan", "explain", "plan"]


def test_cli_explains_how_to_install_when_the_sdk_is_missing(tmp_path, monkeypatch, capsys):
    import organize
    monkeypatch.setattr(mcp_server, "available", lambda: (False, "ModuleNotFoundError"))
    code = organize.main(["mcp", "--out", str(tmp_path / "out")])
    assert code == organize.EXIT_INPUT
    assert "seiton-core[mcp]" in capsys.readouterr().err
