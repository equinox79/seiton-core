"""選んだファイルだけの計画（api.plan_files・POST /classify, #24）。"""
import json
import os
import time

import jsonschema
import pytest

from dlorg import api
from tests.conftest import ROOT

OLD = time.time() - 40 * 86400


def _w(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    os.utime(p, (OLD, OLD))


@pytest.fixture
def folder(tmp_path):
    _w(tmp_path / "請求書_2024.txt", "請求書 2024年3月1日 保険料")
    _w(tmp_path / "download.txt", "領収書 2024-03-05")
    _w(tmp_path / "pw.txt", "password: hunter2")
    _w(tmp_path / "sub" / "note.txt", "メモ")
    _w(tmp_path / "other.txt", "触らないファイル")
    return tmp_path


def _cfg():
    return api.load_config(os.path.join(ROOT, "dlorg", "data", "config.json"))


def test_only_the_chosen_files_are_in_the_plan(folder, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    p = api.plan_files(str(folder), ["請求書_2024.txt", "sub/note.txt", str(folder / "pw.txt")], "mock",
                       cfg=_cfg(), out_dir=str(out))
    assert [e["path"] for e in p["entries"]] == ["pw.txt", "sub/note.txt", "請求書_2024.txt"]
    assert p["files"] == ["pw.txt", "sub/note.txt", "請求書_2024.txt"]
    assert all(e["sha256"] for e in p["entries"])            # 数件なので全件の指紋を持つ（apply の鮮度確認用）
    assert next(e for e in p["entries"] if e["path"] == "pw.txt")["sensitive"]
    with open(os.path.join(ROOT, "schema", "plan.schema.json"), encoding="utf-8") as f:
        jsonschema.validate(p, json.load(f))
    # 計画は普通の計画と同じく apply に渡せる（dry-run）。選ばなかったファイルは出てこない。
    moves, skipped = api.plan_moves(p, _cfg())
    assert not any("other.txt" in m["src"] for m in moves)


def test_chosen_duplicates_are_found(folder, tmp_path_factory):
    _w(folder / "copy.txt", "請求書 2024年3月1日 保険料")
    p = api.plan_files(str(folder), ["請求書_2024.txt", "copy.txt"], "mock", cfg=_cfg(),
                       out_dir=str(tmp_path_factory.mktemp("out")))
    assert sorted(e["action"] for e in p["entries"]) == ["delete_candidate", "keep"]


@pytest.mark.parametrize("files", [[], "a.txt", [3], ["../x.txt"], ["nope.txt"], ["sub"], ["pw.txt", "./pw.txt"],
                                   [f"f{i}" for i in range(api.MAX_FILES + 1)]])
def test_bad_file_lists_are_rejected(folder, tmp_path_factory, files):
    with pytest.raises(ValueError):
        api.plan_files(str(folder), files, "mock", cfg=_cfg(), out_dir=str(tmp_path_factory.mktemp("out")))


def test_outside_absolute_path_is_rejected(folder, tmp_path):
    outside = tmp_path.parent / "outside.txt"
    _w(outside, "x")
    with pytest.raises(ValueError):
        api.plan_files(str(folder), [str(outside)], "mock", cfg=_cfg(), out_dir=str(tmp_path / "o"))


def test_cloud_without_consent_sends_nothing(folder, tmp_path, monkeypatch):
    """クラウドでも出口は同じ（同意なしでは何も送らない）。"""
    from dlorg import llm
    cfg = _cfg()
    cfg["providers"]["claude"]["enabled"] = True
    monkeypatch.setenv(cfg["providers"]["claude"]["api_key_env"], "sk-test")
    sent = []
    monkeypatch.setattr(llm, "_post_json", lambda *a, **k: sent.append(a) or {})
    with pytest.raises(llm.ConsentRequired):
        api.plan_files(str(folder), ["download.txt"], "claude", cfg=cfg, out_dir=str(tmp_path / "o"),
                       confirm=lambda d: False)
    assert sent == []


def test_serve_classify(folder, tmp_path):
    import threading
    import urllib.request
    from dlorg import server
    httpd = server.make_server(_cfg(), str(tmp_path / "out"))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        def post(body):
            req = urllib.request.Request(httpd.url + "/classify", data=json.dumps(body).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {httpd.token}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)
        st, p = post({"target": str(folder), "files": ["download.txt"], "model": "mock"})
        assert st == 200 and p["files"] == ["download.txt"] and len(p["entries"]) == 1
        st, e = post({"target": str(folder), "files": ["../x"], "model": "mock"})
        assert st == 400 and e["error"]["code"] == 3
        st, e = post({"files": ["download.txt"]})
        assert st == 400
    finally:
        httpd.shutdown()
        httpd.server_close()
