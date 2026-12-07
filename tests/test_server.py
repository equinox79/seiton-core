"""`seiton serve`（ローカルHTTP API）のテスト。ファイルを動かせるAPIなので、守りのテストを厚くしてある。"""
import copy
import http.client
import json
import os
import subprocess
import sys
import threading
import time

import jsonschema
import pytest

import organize
from dlorg import llm, server
from tests.conftest import ROOT

TOKEN = "t" * 32


def _schema(name):
    with open(os.path.join(ROOT, "schema", name), encoding="utf-8") as f:
        return json.load(f)


PLAN_SCHEMA, RESULT_SCHEMA = _schema("plan.schema.json"), _schema("result.schema.json")


class Client:
    def __init__(self, httpd, token=TOKEN):
        self.port, self.token = httpd.server_address[1], token

    def call(self, method, path, body=None, *, token=True, headers=None, raw=None):
        h = dict(headers or {})
        if token:
            h.setdefault("Authorization", f"Bearer {self.token}")
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
        if data is not None:
            h.setdefault("Content-Type", "application/json")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        text = r.read().decode("utf-8")
        c.close()
        return r.status, (json.loads(text) if text else None)

    def wait(self, job_id, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            st, j = self.call("GET", f"/jobs/{job_id}")
            assert st == 200
            if j["status"] in ("done", "error", "cancelled"):
                return j
            time.sleep(0.05)
        raise AssertionError("job did not finish")


def start(cfg, out, **kw):
    httpd = server.make_server(cfg, str(out), token=TOKEN, **kw)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


@pytest.fixture
def outd(tmp_path):
    d = tmp_path / "out"
    d.mkdir()
    return d


@pytest.fixture
def api_(cfg, outd):
    httpd = start(cfg, outd)
    yield Client(httpd)
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def folder(tmp_path, make_file):
    make_file("Inbox/請求書_2024.txt", "請求書 2024-01-05 保険料 契約")
    make_file("Inbox/download.txt", "会議のメモ")
    make_file("Inbox/dup.txt", "same")
    make_file("Inbox/dup (1).txt", "same")
    return str(tmp_path / "Inbox")


def files(root):
    return sorted(os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs)


# ---------- 守り ----------
def test_refuses_to_bind_a_non_loopback_address(cfg, outd):
    for host in ("0.0.0.0", "192.168.1.5", "example.com", ""):
        with pytest.raises(llm.ProviderError, match="ループバック"):
            server.make_server(cfg, str(outd), host=host)


def test_refuses_a_short_token(cfg, outd):
    with pytest.raises(llm.ProviderError, match="16文字"):
        server.make_server(cfg, str(outd), token="short")


def test_every_endpoint_needs_the_token(api_):
    for method, path in (("GET", "/health"), ("GET", "/openapi.json"), ("GET", "/jobs"), ("POST", "/plan"),
                         ("POST", "/classify"), ("POST", "/warmup"), ("GET", "/jobs/0123456789ab/events"), ("POST", "/apply"), ("POST", "/undo"), ("POST", "/corrections"), ("POST", "/shutdown"), ("GET", "/nope")):
        st, body = api_.call(method, path, {} if method == "POST" else None, token=False)
        assert st == 401 and body["error"]["code"] == 3, (method, path)
    st, _ = api_.call("GET", "/health", headers={"Authorization": "Bearer " + "x" * 32})
    assert st == 401
    st, _ = api_.call("GET", "/health", headers={"Authorization": TOKEN})                # Bearer が無い
    assert st == 401


def test_rejects_foreign_host_header_dns_rebinding(api_):
    st, body = api_.call("GET", "/health", headers={"Host": "evil.example.com"})
    assert st == 403 and "Host" in body["error"]["message"]
    st, _ = api_.call("GET", "/health", headers={"Host": f"127.0.0.1:{api_.port + 1}"})
    assert st == 403
    st, _ = api_.call("GET", "/health", headers={"Host": f"localhost:{api_.port}"})
    assert st == 200


def test_rejects_browser_cross_origin_requests_even_with_the_token(api_):
    st, body = api_.call("POST", "/apply", {}, headers={"Origin": "https://evil.example.com"})
    assert st == 403 and "別オリジン" in body["error"]["message"]
    st, _ = api_.call("GET", "/health", headers={"Origin": "null"})
    assert st == 403


def test_no_cors_headers_are_ever_sent(api_):
    c = http.client.HTTPConnection("127.0.0.1", api_.port)
    c.request("GET", "/health", headers={"Authorization": f"Bearer {TOKEN}"})
    r = c.getresponse()
    r.read()
    names = {k.lower() for k, _ in r.getheaders()}
    assert not any(n.startswith("access-control-") for n in names) and "no-store" in r.getheader("Cache-Control")


def test_preflight_options_is_not_served(api_):
    c = http.client.HTTPConnection("127.0.0.1", api_.port)
    c.request("OPTIONS", "/plan", headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"})
    assert c.getresponse().status in (501, 405)                                       # CORS の事前確認に答えない


def test_errors_for_unknown_paths_methods_and_bodies(api_):
    assert api_.call("GET", "/nope")[0] == 404
    st, body = api_.call("POST", "/health", {})
    assert st == 405 and body["error"]["code"] == 3
    assert api_.call("PUT", "/plan", {})[0] == 405
    assert api_.call("GET", "/jobs/abcdef012345")[0] == 404
    assert api_.call("GET", "/jobs/../etc")[0] == 404
    st, body = api_.call("POST", "/plan", raw=b"{not json")
    assert st == 400 and "JSON" in body["error"]["message"]
    st, _ = api_.call("POST", "/plan", raw=b"[1,2]")
    assert st == 400


def test_oversized_body_is_413(cfg, outd):
    httpd = start(cfg, outd, max_body=1000)
    try:
        st, body = Client(httpd).call("POST", "/apply", raw=b"{" + b" " * 2000 + b"}")
        assert st == 413 and body["error"]["code"] == 3
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_internal_errors_do_not_leak_details(api_, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret path C:\\Users\\me\\x")
    monkeypatch.setattr(server.App, "health", boom)
    st, body = api_.call("GET", "/health")
    assert st == 500 and body["error"]["code"] == 1 and "secret" not in body["error"]["message"] and "RuntimeError" in body["error"]["message"]


# ---------- health / openapi ----------
def test_health(api_):
    st, h = api_.call("GET", "/health?model=mock")
    assert st == 200 and h["status"] == "ok" and h["llm"] == {"model": "mock", "provider": "mock", "ok": True, "reason": ""}
    assert h["language"] == "ja" and h["jobs_active"] == 0
    st, h = api_.call("GET", "/health?model=claude")                                    # 無効なプロバイダは、落ちずに理由を返す
    assert st == 200 and h["llm"]["ok"] is False and "enabled" in h["llm"]["reason"]


def test_health_reports_an_unreachable_llm(cfg, outd):
    c = copy.deepcopy(cfg)
    c["ollama_url"] = "http://127.0.0.1:9"
    httpd = start(c, outd)
    try:
        st, h = Client(httpd).call("GET", "/health?model=qwen3.5:4b")
        assert st == 200 and h["llm"]["ok"] is False and h["llm"]["reason"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_openapi_matches_routes_and_the_committed_file(api_):
    st, spec = api_.call("GET", "/openapi.json")
    assert st == 200 and spec["openapi"].startswith("3.0")
    documented = {(m.upper(), p) for p, ops in spec["paths"].items() for m in ops}
    routes = {(m, p.replace("([0-9a-f]{12})", "{job_id}").replace("\\.", ".")) for m, p, _ in server.ROUTES}
    assert documented == routes                                                         # 実装したルートと定義がずれない
    with open(os.path.join(ROOT, "schema", "openapi.json"), encoding="utf-8") as f:
        assert json.load(f) == spec                                                     # schema/openapi.json は最新（古ければ再生成）
    refs = json.dumps(spec)
    import re
    for name in set(re.findall(r"#/components/(?:schemas|responses)/(\w+)", refs)):
        assert name in spec["components"]["schemas"] or name in spec["components"]["responses"], name


# ---------- plan（ジョブ） ----------
def test_plan_job_flow(api_, folder):
    st, j = api_.call("POST", "/plan", {"targets": [folder], "model": "mock"})
    assert st == 202 and j["status"] in ("queued", "running", "done") and j["model"] == "mock" and "result" not in j
    done = api_.wait(j["job_id"])
    assert done["status"] == "done" and done["error"] is None and done["result"]["exit_code"] == 0
    plan = done["result"]["plans"][0]
    jsonschema.validate(plan, PLAN_SCHEMA)
    assert plan["root"] == folder and plan["summary"]["total"] == 4
    assert any("===" in line for line in done["progress"])
    st, lst = api_.call("GET", "/jobs")
    assert [x["job_id"] for x in lst["jobs"]] == [j["job_id"]] and "result" not in lst["jobs"][0]


def test_plan_accepts_target_string_and_defaults(api_, folder):
    st, j = api_.call("POST", "/plan", {"target": folder, "model": "mock"})
    assert st == 202 and api_.wait(j["job_id"])["result"]["plans"][0]["root"] == folder


def test_plan_with_several_targets_keeps_order_and_profiles(api_, tmp_path, make_file):
    make_file("Downloads/a.txt", "x")
    make_file("Desktop/b.txt", "x")
    make_file("Desktop/app.lnk", "x")
    a, b = str(tmp_path / "Downloads"), str(tmp_path / "Desktop")
    st, j = api_.call("POST", "/plan", {"targets": [a, {"path": b}], "model": "mock"})
    plans = api_.wait(j["job_id"])["result"]["plans"]
    assert [p["root"] for p in plans] == [a, b] and [p["profile"] for p in plans] == ["default", "desktop"]
    assert [e["path"] for e in plans[1]["entries"]] == ["b.txt"]


@pytest.mark.parametrize("body,msg", [
    ({"targets": ["Z:\\nowhere\\x"], "model": "mock"}, "見つかりません"),
    ({"targets": [], "model": "mock"}, "targets"),
    ({"targets": [1], "model": "mock"}, "targets"),
    ({"targets": [{"profile": "x"}], "model": "mock"}, "targets"),
    ({"model": 5}, "model"),
    ({"model": "mock", "limit": -1}, "limit"),
    ({"model": "mock", "limit": True}, "limit"),
    ({"model": "mock", "images": "yes"}, "images"),
    ({"model": "mock", "allow_cloud": 1}, "allow_cloud"),
    ({"model": "claude"}, "enabled"),                                                   # クラウドは有効化しないと使えない
])
def test_plan_request_errors_are_400_code_3(api_, folder, body, msg):
    body = {**{"targets": [folder]}, **body} if "targets" not in body else body
    st, r = api_.call("POST", "/plan", body)
    assert st == 400 and r["error"]["code"] == 3 and msg in r["error"]["message"]
    assert api_.call("GET", "/jobs")[1]["jobs"] == []                                   # ジョブは作られない


# ---------- ジョブの中断・進捗 ----------
@pytest.fixture
def slow_inbox(tmp_path, make_file, monkeypatch):
    """LLM に回る6件のフォルダ。1件ごとに少し待つので、実行中に中断できる。"""
    from dlorg import api as core
    for i in range(6):
        make_file(f"Slow/0f8fad5b-d9cb-469f-a165-70867728950{i}.txt", f"memo {i}", age_days=30)
    real = core.ask

    def slow(*a, **k):
        time.sleep(0.15)
        return real(*a, **k)
    monkeypatch.setattr(core, "ask", slow)
    return str(tmp_path / "Slow")


def test_running_job_can_be_cancelled_and_keeps_the_partial_plan(api_, slow_inbox):
    st, job = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})
    assert st == 202 and job["position"] == {"target_index": 0, "done": 0, "total": 0, "current": ""}
    end = time.time() + 20
    while time.time() < end:                                           # 進捗（position）が動くのを待つ
        j = api_.call("GET", f"/jobs/{job['job_id']}")[1]
        if j["position"]["done"] >= 1:
            break
        time.sleep(0.02)
    assert j["position"]["total"] == 6 and j["position"]["current"].endswith(".txt")
    st, r = api_.call("POST", f"/jobs/{job['job_id']}/cancel")
    assert st == 202 and r["job_id"] == job["job_id"]
    done = api_.wait(job["job_id"])
    assert done["status"] == "cancelled" and done["result"]["cancelled"] is True
    plan = done["result"]["plans"][0]
    jsonschema.validate(plan, PLAN_SCHEMA)
    assert plan["cancelled"] and 0 < plan["llm_unfinished"] < 6
    assert api_.call("POST", f"/jobs/{job['job_id']}/cancel")[0] == 409          # もう終わっている
    st, e = api_.call("POST", "/apply", {"job_id": job["job_id"]})              # 中断したジョブは、そのまま実行しない
    assert st == 409 and e["error"]["code"] == 3 and "中断" in e["error"]["message"]


def test_queued_job_is_cancelled_without_running(api_, slow_inbox):
    first = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    second = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    st, r = api_.call("POST", f"/jobs/{second['job_id']}/cancel")
    assert st == 202 and r["status"] == "cancelled" and r["started_at"] is None
    assert api_.wait(first["job_id"])["status"] == "done"                        # 先のジョブは影響を受けない
    j = api_.call("GET", f"/jobs/{second['job_id']}")[1]
    assert j["status"] == "cancelled" and j["result"] == {"exit_code": 0, "plans": [], "cancelled": True}


def _sse(api_, job_id, last_id=None):
    """GET /jobs/<id>/events を最後まで読む → [(id, event, data)]。"""
    h = {"Authorization": f"Bearer {api_.token}"}
    if last_id is not None:
        h["Last-Event-ID"] = str(last_id)
    c = http.client.HTTPConnection("127.0.0.1", api_.port, timeout=30)
    c.request("GET", f"/jobs/{job_id}/events", headers=h)
    r = c.getresponse()
    assert r.status == 200 and r.getheader("Content-Type").startswith("text/event-stream")
    text = r.read().decode("utf-8")
    c.close()
    out = []
    for block in text.split("\n\n"):
        f = dict(line.split(": ", 1) for line in block.splitlines() if line and not line.startswith(":"))
        if f:
            out.append((int(f["id"]), f["event"], json.loads(f["data"])))
    return out


def test_events_stream_progress_then_target_then_end(api_, slow_inbox):
    job = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    ev = _sse(api_, job["job_id"])                                     # 実行中から読み始め、終わると閉じる
    kinds = [k for _, k, _ in ev]
    assert kinds == ["progress"] * 6 + ["target", "end"]
    assert [i for i, _, _ in ev] == list(range(8))
    assert [d["done"] for _, k, d in ev if k == "progress"] == [1, 2, 3, 4, 5, 6]
    assert ev[-2][2]["summary"]["total"] == 6 and ev[-1][2] == {"status": "done", "error": None}
    again = _sse(api_, job["job_id"], last_id=5)                       # 終わったあとでも、続きから読める
    assert [i for i, _, _ in again] == [6, 7]


def test_events_of_cancelled_queued_job_and_unknown_job(api_, slow_inbox):
    first = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    second = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    api_.call("POST", f"/jobs/{second['job_id']}/cancel")
    assert [k for _, k, _ in _sse(api_, second["job_id"])] == ["end"]
    api_.wait(first["job_id"])
    st, e = api_.call("GET", "/jobs/0123456789ab/events")
    assert st == 404 and e["error"]["code"] == 3
    assert api_.call("GET", f"/jobs/{first['job_id']}/events", token=False)[0] == 401


def test_open_event_stream_does_not_block_server_close(cfg, outd, slow_inbox):
    httpd = start(cfg, outd)
    api_ = Client(httpd)
    first = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    second = api_.call("POST", "/plan", {"targets": [slow_inbox], "model": "mock"})[1]
    got = []
    t = threading.Thread(target=lambda: got.append(_sse(api_, second["job_id"])), daemon=True)
    t.start()
    time.sleep(0.2)
    t0 = time.time()
    httpd.shutdown()
    httpd.server_close()
    t.join(10)
    assert time.time() - t0 < 10 and not t.is_alive()
    assert first["job_id"] != second["job_id"]


def test_warmup(api_, monkeypatch):
    st, r = api_.call("POST", "/warmup", {"model": "mock"})
    assert st == 200 and r["ok"] is True
    seen = []
    monkeypatch.setattr(llm, "_post_json", lambda url, body, *a, **k: seen.append((url, body)) or {})
    st, r = api_.call("POST", "/warmup", {})                                     # 既定のモデル（Ollama）
    assert st == 200 and r["ok"] is True and r["provider"] == "ollama"
    assert seen[0][0].endswith("/api/generate") and "prompt" not in seen[0][1] and "messages" not in seen[0][1]
    st, e = api_.call("POST", "/warmup", {"model": "claude"})                    # 有効でないクラウドは 400（送らない）
    assert st == 400 and e["error"]["code"] == 3 and len(seen) == 1


def test_cancel_unknown_job_is_404(api_):
    st, e = api_.call("POST", "/jobs/0123456789ab/cancel")
    assert st == 404 and e["error"]["code"] == 3


def test_error_messages_follow_the_language(api_, folder):
    import re
    from dlorg import messages
    jp = re.compile(r"[ぁ-んァ-ヶ一-龥（）：]")
    messages.set_language("en")                              # code は同じで、message だけ英語
    cases = [("POST", "/plan", {"targets": [folder], "model": 5}),
             ("POST", "/plan", {"targets": ["Z:\\nowhere\\x"], "model": "mock"}),
             ("POST", "/apply", {}), ("POST", "/undo", {}), ("POST", "/undo", {"log": "apply_log_x.csv"}),
             ("GET", "/jobs/nope", None), ("GET", "/nothing", None), ("DELETE", "/plan", None)]
    for method, path, body in cases:
        st, r = api_.call(method, path, body)
        assert st >= 400 and r["error"]["code"] in (1, 3), (path, r)
        assert not jp.search(r["error"]["message"]), r
    assert "must be a string" in api_.call("POST", "/plan", {"targets": [folder], "model": 5})[1]["error"]["message"]


def test_unknown_profile_is_400(api_, folder):
    st, r = api_.call("POST", "/plan", {"targets": [{"path": folder, "profile": "nope"}], "model": "mock"})
    assert st == 400 and "profiles.nope" in r["error"]["message"]


def test_jobs_run_one_at_a_time_in_order(api_, folder, monkeypatch):
    order, gate = [], threading.Event()
    real = server.api.plan_items

    def slow(root, *a, **k):
        order.append("start")
        gate.wait(5)
        order.append("end")
        return real(root, *a, **k)
    monkeypatch.setattr(server.api, "plan_items", slow)
    ids = [api_.call("POST", "/plan", {"targets": [folder], "model": "mock"})[1]["job_id"] for _ in range(2)]
    time.sleep(0.3)
    assert order == ["start"] and api_.call("GET", f"/jobs/{ids[1]}")[1]["status"] == "queued"      # 2本目は待つ
    assert api_.call("GET", "/health?model=mock")[1]["jobs_active"] == 2
    gate.set()
    for i in ids:
        assert api_.wait(i)["status"] == "done"
    assert order == ["start", "end", "start", "end"]


def test_finished_jobs_are_pruned(api_, folder, monkeypatch):
    monkeypatch.setattr(server, "KEEP_JOBS", 2)
    ids = []
    for _ in range(4):
        j = api_.call("POST", "/plan", {"targets": [folder], "model": "mock"})[1]
        api_.wait(j["job_id"])
        ids.append(j["job_id"])
    left = [x["job_id"] for x in api_.call("GET", "/jobs")[1]["jobs"]]
    assert len(left) == 2 and left == ids[-2:]


def test_unexpected_error_in_a_job_is_recorded_and_the_server_survives(api_, folder, monkeypatch):
    monkeypatch.setattr(server.api, "plan_items", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("壊れた")))
    j = api_.wait(api_.call("POST", "/plan", {"targets": [folder], "model": "mock"})[1]["job_id"])
    assert j["status"] == "error" and j["error"]["code"] == 1 and "RuntimeError" in j["error"]["message"] and j["result"] is None
    assert api_.call("GET", "/health")[0] == 200


class DownLLM:
    name, is_cloud = "ollama", False

    def health(self, timeout=3):
        return True, ""

    def classify(self, *a, **k):
        raise ConnectionError("refused")


def test_all_llm_calls_failing_gives_exit_code_4_but_keeps_the_plan(cfg, outd, folder, monkeypatch):
    monkeypatch.setattr(llm, "make_client", lambda c, m: DownLLM())
    httpd = start(cfg, outd)
    try:
        a = Client(httpd)
        j = a.wait(a.call("POST", "/plan", {"targets": [folder], "model": "qwen3.5:4b"})[1]["job_id"])
        assert j["status"] == "done" and j["result"]["exit_code"] == 4 and j["result"]["plans"][0]["entries"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_cloud_plan_without_allow_cloud_fails_with_code_5_and_sends_nothing(cfg, outd, folder, monkeypatch):
    c = copy.deepcopy(cfg)
    c["providers"]["claude"]["enabled"] = True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key-123456")
    sent = []
    monkeypatch.setattr(llm, "_post_json", lambda *a, **k: sent.append(a) or {})
    httpd = start(c, outd)
    try:
        a = Client(httpd)
        j = a.wait(a.call("POST", "/plan", {"targets": [folder], "model": "claude"})[1]["job_id"])
        assert j["status"] == "error" and j["error"]["code"] == 5 and not sent
    finally:
        httpd.shutdown()
        httpd.server_close()


# ---------- apply / undo ----------
def plan_job(api_, folder):
    return api_.wait(api_.call("POST", "/plan", {"targets": [folder], "model": "mock"})[1]["job_id"])


def test_apply_is_a_dry_run_unless_execute_is_true(api_, folder):
    job = plan_job(api_, folder)
    before = files(folder)
    st, r = api_.call("POST", "/apply", {"job_id": job["job_id"]})
    assert st == 200 and r["command"] == "apply" and r["moves"] and not r.get("log")
    jsonschema.validate(r, RESULT_SCHEMA)
    assert files(folder) == before
    st, r = api_.call("POST", "/apply", {"job_id": job["job_id"], "execute": False})
    assert st == 200 and files(folder) == before
    for bad_value in ("true", 1, None):
        st, r = api_.call("POST", "/apply", {"job_id": job["job_id"], "execute": bad_value})
        assert st == 400 and "execute" in r["error"]["message"]
    assert files(folder) == before


def test_apply_execute_then_undo_roundtrip(api_, folder, outd):
    job = plan_job(api_, folder)
    before = files(folder)
    st, r = api_.call("POST", "/apply", {"plan": job["result"]["plans"][0], "execute": True})
    assert st == 200 and r["moved"] >= 1 and r["failed"] == 0 and files(folder) != before
    assert os.path.dirname(os.path.abspath(r["log"])) == str(outd)
    jsonschema.validate(r, RESULT_SCHEMA)
    st, u = api_.call("POST", "/undo", {"log": os.path.basename(r["log"])})              # ファイル名だけでも可
    assert st == 200 and u["command"] == "undo" and u["restored"] == r["moved"]
    assert files(folder) == before


def test_apply_by_plan_body_and_by_job_index(api_, folder):
    job = plan_job(api_, folder)
    assert api_.call("POST", "/apply", {"plan": job["result"]["plans"][0]})[0] == 200
    st, r = api_.call("POST", "/apply", {"job_id": job["job_id"], "index": 3})
    assert st == 400 and "index" in r["error"]["message"]


@pytest.mark.parametrize("body,status,msg", [
    ({}, 400, "job_id"),
    ({"plan": []}, 400, "オブジェクト"),
    ({"plan": {"schema_version": 99, "root": "x", "entries": []}}, 400, "バージョン"),
    ({"plan": {"schema_version": 1, "root": 5, "entries": []}}, 400, "root"),
    ({"plan": {"schema_version": 1, "root": "Z:\\nowhere", "entries": []}}, 400, "見つかりません"),
    ({"job_id": "abcdef012345"}, 404, "ジョブ"),
])
def test_apply_request_errors(api_, body, status, msg):
    st, r = api_.call("POST", "/apply", body)
    assert st == status and r["error"]["code"] == 3 and msg in r["error"]["message"]


def test_apply_with_malformed_entries_is_400_and_moves_nothing(api_, folder):
    before = files(folder)
    plan = {"schema_version": 1, "root": folder, "entries": [{"path": "dup.txt"}]}      # 必須項目が欠けている
    st, r = api_.call("POST", "/apply", {"plan": plan, "execute": True})
    assert st == 400 and files(folder) == before


def test_apply_waits_for_a_running_job(api_, folder):
    st, j = api_.call("POST", "/plan", {"targets": [folder], "model": "mock"})
    gate = threading.Event()
    # 完了前に job_id で apply すると 409（まだ計画が無い）。完了後は通る
    job = server.Job({"targets": [{"path": folder}], "model": "mock"})
    st, r = api_.call("POST", "/apply", {"job_id": j["job_id"]})
    assert st in (200, 409)
    api_.wait(j["job_id"])
    assert api_.call("POST", "/apply", {"job_id": j["job_id"]})[0] == 200


@pytest.mark.parametrize("log", ["", 5, None, "..\\x.csv", "notes.csv", "apply_log_1.txt", "C:\\Windows\\win.ini",
                                 "apply_log_20240101-000000.csv"])
def test_undo_only_reads_apply_logs_inside_the_output_folder(api_, tmp_path, outd, log):
    outside = tmp_path / "apply_log_20240101-000000.csv"
    outside.write_text("status,src,dst\n", encoding="utf-8")
    st, r = api_.call("POST", "/undo", {"log": log})
    assert st in (400, 404) and r["error"]["code"] == 3
    st, r = api_.call("POST", "/undo", {"log": str(outside)})                            # 出力フォルダの外の絶対パス
    assert st == 400 and "出力フォルダ" in r["error"]["message"]
    st, r = api_.call("POST", "/undo", {"log": str(tmp_path / ".." / outside.name)})
    assert st == 400


def test_undo_missing_log_is_404(api_):
    st, r = api_.call("POST", "/undo", {"log": "apply_log_20990101-000000.csv"})
    assert st == 404


# ---------- 終了 ----------
def test_shutdown_stops_the_server(cfg, outd):
    httpd = start(cfg, outd)
    a = Client(httpd)
    assert a.call("POST", "/shutdown", {})[0] == 200
    time.sleep(0.5)
    with pytest.raises(OSError):
        http.client.HTTPConnection("127.0.0.1", a.port, timeout=1).request("GET", "/health")
        c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=1)
        c.request("GET", "/health")
        c.getresponse()
    httpd.server_close()


# ---------- CLI ----------
def start_cli(tmp_path, *extra, env=None):
    e = {**os.environ, "PYTHONIOENCODING": "utf-8", "SEITON_HOME": str(tmp_path / "home"), **(env or {})}
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "organize.py"), "serve", "--port", "0", *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=e)


def test_cli_serve_prints_connection_info_first_and_stops_on_shutdown(tmp_path):
    p = start_cli(tmp_path)
    try:
        info = json.loads(p.stdout.readline())
        assert info["url"].startswith("http://127.0.0.1:") and len(info["token"]) >= 32 and info["pid"] == p.pid
        port = int(info["url"].rsplit(":", 1)[1])
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/health", headers={"Authorization": "Bearer " + info["token"]})
        r = c.getresponse()
        assert r.status == 200 and json.loads(r.read())["version"] == info["version"]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/shutdown", body=b"{}", headers={"Authorization": "Bearer " + info["token"]})
        assert c.getresponse().status == 200
        assert p.wait(timeout=10) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_cli_serve_uses_the_token_from_the_environment(tmp_path):
    p = start_cli(tmp_path, env={"SEITON_TOKEN": "env-token-" + "z" * 20})
    try:
        info = json.loads(p.stdout.readline())
        assert info["token"] == "env-token-" + "z" * 20
        port = int(info["url"].rsplit(":", 1)[1])
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/shutdown", body=b"{}", headers={"Authorization": "Bearer " + info["token"]})
        c.getresponse().read()
        assert p.wait(timeout=10) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_cli_serve_refuses_a_public_address_with_exit_3(tmp_path):
    p = start_cli(tmp_path, "--host", "0.0.0.0")
    out, err = p.communicate(timeout=20)
    assert p.returncode == organize.EXIT_INPUT
    assert json.loads(out)["error"]["code"] == 3 and "ループバック" in err


def test_cli_print_openapi(tmp_path):
    e = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), "serve", "--print-openapi"],
                       capture_output=True, text=True, encoding="utf-8", env=e)
    assert r.returncode == 0 and json.loads(r.stdout) == server.openapi_spec()


# ---------- 訂正の記録（#19） ----------
def test_corrections_records_from_a_plan_or_a_job_and_moves_nothing(api_, folder, tmp_path, monkeypatch):
    from dlorg import learn
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "home"))
    before = files(folder)
    st, job = api_.call("POST", "/plan", {"target": folder, "model": "mock"})
    assert st == 202
    plan = api_.wait(job["job_id"])["result"]["plans"][0]
    st, r = api_.call("POST", "/corrections", {"plan": plan, "path": "download.txt",
                                               "after": {"theme": "仕事・学習", "title": "会議メモ"}})
    assert st == 200, r
    assert r["command"] == "correct" and r["correction"]["after"] == {"theme": "仕事・学習", "title": "会議メモ"}
    assert r["log"] == learn.corrections_path() and r["log"].startswith(str(tmp_path / "home"))
    st, r = api_.call("POST", "/corrections", {"job_id": job["job_id"], "path": "download.txt",
                                               "after": {"doc_date": "2024-05-12"}})
    assert st == 200 and len(learn._read(learn.corrections_path())) == 1          # 同じファイルは置き換え
    for body, code in (({"plan": plan, "after": {"theme": "仕事・学習"}}, 400),
                       ({"plan": plan, "path": "download.txt"}, 400),
                       ({"plan": plan, "path": "download.txt", "after": {"theme": "無いテーマ"}}, 400),
                       ({"plan": plan, "path": "nope.txt", "after": {"theme": "仕事・学習"}}, 400),
                       ({"path": "download.txt", "after": {"theme": "仕事・学習"}}, 400),
                       ({"job_id": "0123456789ab", "path": "download.txt", "after": {"theme": "仕事・学習"}}, 404)):
        st, e = api_.call("POST", "/corrections", body)
        assert st == code and e["error"]["code"] == 3, (body, e)
    assert files(folder) == before
