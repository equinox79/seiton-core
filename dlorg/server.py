"""`seiton serve`：他のソフト（Tauri・C#・ブラウザ以外のアプリ）から HTTP で使うためのローカルAPI。標準ライブラリだけ。

**ファイルを動かせるAPIなので、守りを固めてある**（何もしないと、開いているWebページから localhost を叩かれて、
勝手に整理（移動）されうる）:
  - 待ち受けは 127.0.0.1 などのループバックだけ。それ以外のアドレスは起動時に拒否する。
  - 全リクエストにトークン（Authorization: Bearer）が要る。起動時に乱数で作り、標準出力の1行目のJSONで親プロセスに渡す。
  - Host ヘッダがループバックのもの以外（DNS rebinding）と、Origin ヘッダのあるもの（ブラウザからの別オリジン）は拒否する。CORS は出さない。
  - apply は {"execute": true} と明示したときだけ動かす（既定は dry-run）。undo が読めるのは出力フォルダ内の apply_log_*.csv だけ。
  - クラウドLLMへの送信は、リクエストごとの "allow_cloud": true が要る（無ければ plan のジョブが終了コード5相当で失敗する）。

エンドポイントは openapi_spec()（= schema/openapi.json、GET /openapi.json）を参照。時間のかかる plan はジョブ（ID）で返す。
"""
from __future__ import annotations
import hmac, json, os, queue, re, secrets, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import dlorg
from . import api, learn, llm
from .messages import tr

MAX_BODY = 32 << 20          # 32 MiB（数万件の計画JSONでも十分）
KEEP_JOBS = 50               # 終わったジョブを覚えておく数
LOG_LINES = 500              # ジョブの進捗ログの上限（行）
HEARTBEAT_SEC = 15           # SSE：イベントが無いあいだも、この間隔でコメント行を送る（切断の検出）
FINISHED = ("done", "error", "cancelled")
LOG_NAME = re.compile(r"^apply_log_[0-9\-]+\.csv$")


class HttpError(Exception):
    """status = HTTPの状態、code = CLIの終了コードと同じ意味の番号（1 想定外／3 入力・設定／5 クラウド未確認 …）。"""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def bad(message, status=400):
    return HttpError(status, 3, message)


# ---------- ジョブ ----------
class Job:
    def __init__(self, params):
        self.id = uuid.uuid4().hex[:12]
        self.params = params
        self.status = "queued"                       # queued → running → done / error / cancelled
        self.created_at = time.time()
        self.started_at = self.finished_at = None
        self.lines, self.result, self.error = [], None, None
        self.cancel = threading.Event()              # 立てると、次の1件の前で止まる（api.plan の cancel）
        self.position = {"target_index": 0, "done": 0, "total": 0, "current": ""}
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)  # events が増えた・終わった（SSE が待つ）
        self.events = []                             # SSE で流すもの（progress / target / end）。番号 = 添字

    def _event(self, kind, data):
        """lock を持った状態で呼ぶ。"""
        self.events.append((kind, data))
        self.changed.notify_all()

    def set_position(self, target_index, done, total, current):
        with self.lock:
            self.position = {"target_index": target_index, "done": done, "total": total, "current": current}
            self._event("progress", dict(self.position))

    def target_done(self, target_index, plan):
        """対象 1 つぶんの計画ができた（SSE の target。計画そのものは GET /jobs/<id> の result で取る）。"""
        with self.lock:
            self._event("target", {"target_index": target_index, "root": plan["root"],
                                   "cancelled": plan.get("cancelled", False), "summary": plan["summary"]})

    def finish(self, status, error=None):
        with self.lock:
            self.status, self.finished_at = status, time.time()
            if error is not None:
                self.error = error
            self._event("end", {"status": status, "error": self.error})

    def log(self, *a):
        with self.lock:
            self.lines.append(" ".join(str(x) for x in a))
            del self.lines[:-LOG_LINES]

    def to_dict(self, full=True):
        with self.lock:
            d = {"job_id": self.id, "status": self.status, "targets": [t["path"] for t in self.params["targets"]],
                 "model": self.params["model"], "created_at": self.created_at,
                 "started_at": self.started_at, "finished_at": self.finished_at, "position": dict(self.position)}
            if full:
                d.update(progress=list(self.lines), result=self.result, error=self.error)
            elif self.error:
                d["error"] = self.error
            return d


class Jobs:
    """plan のジョブを1本ずつ順に実行する（LLM を同時に何本も叩かない）。"""

    def __init__(self, run):
        self.run, self.jobs, self.q, self.lock = run, {}, queue.Queue(), threading.Lock()
        self.stopping = False
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, params) -> Job:
        job = Job(params)
        with self.lock:
            self.jobs[job.id] = job
            self._prune()
        self.q.put(job)
        return job

    def get(self, job_id):
        with self.lock:
            return self.jobs.get(job_id)

    def all(self):
        with self.lock:
            return list(self.jobs.values())

    def cancel(self, job) -> bool:
        """中断を頼む。待ち行列のものはすぐ「cancelled」に、実行中のものは次の1件の前で止まる。終わったものは False。"""
        with job.lock:
            if job.status in FINISHED:
                return False
            job.cancel.set()
            if job.status == "queued":
                job.result = {"exit_code": 0, "plans": [], "cancelled": True}
                job.status, job.finished_at = "cancelled", time.time()
                job._event("end", {"status": "cancelled", "error": None})
        return True

    def _prune(self):
        done = [j for j in self.jobs.values() if j.status in FINISHED]
        for j in sorted(done, key=lambda j: j.finished_at or 0)[:max(0, len(done) - KEEP_JOBS)]:
            del self.jobs[j.id]

    def _worker(self):
        while True:
            job = self.q.get()
            if job is None:
                return
            with job.lock:
                if job.status != "queued":           # 待っているあいだに中断された
                    continue
                job.status, job.started_at = "running", time.time()
            try:
                job.result = self.run(job)
                job.finish("cancelled" if job.cancel.is_set() else "done")
            except llm.ProviderError as ex:
                job.finish("error", {"code": 3, "message": str(ex)})
            except llm.ConsentRequired as ex:
                job.finish("error", {"code": 5, "message": str(ex)})
            except Exception as ex:                  # 想定外。サーバーは落とさない
                job.finish("error", {"code": 1, "message": f"{type(ex).__name__}: {ex}"})
            with self.lock:
                self._prune()


# ---------- アプリ（サーバーが持つ状態） ----------
class App:
    def __init__(self, cfg, out_dir, token, verbose=None):
        self.cfg, self.out_dir, self.token = cfg, os.path.abspath(out_dir), token
        self.verbose = verbose
        self.move_lock = threading.Lock()            # apply / undo は同時に1つだけ
        self.jobs = Jobs(self._run_plan)
        self.httpd = None

    # --- plan ---
    def parse_plan_request(self, body) -> dict:
        targets = body.get("targets", body.get("target"))
        if isinstance(targets, (str, dict)):
            targets = [targets]
        if targets is not None and (not isinstance(targets, list) or not targets
                                    or not all(isinstance(t, (str, dict)) and (isinstance(t, str) or isinstance(t.get("path"), str)) for t in targets)):
            raise bad(tr("srv.targets_type"))
        resolved = api.resolve_targets(self.cfg, targets)           # ProviderError（未定義のプロファイル）は呼び出し側で 400
        missing = [t["path"] for t in resolved if not os.path.isdir(t["path"])]
        if missing:
            raise bad(tr("srv.no_folder", paths=tr("cli.list_sep").join(missing)))
        model = body.get("model") or self.cfg["models"][0]
        if not isinstance(model, str):
            raise bad(tr("srv.model_type"))
        limit = body.get("limit", 0)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise bad(tr("srv.limit_type"))
        for k in ("images", "allow_cloud"):
            if not isinstance(body.get(k, False), bool):
                raise bad(tr("srv.bool_type", name=k))
        llm.make_client(self.cfg, model)                            # プロバイダの設定ミスは、ジョブを作る前に 400 で返す
        return {"targets": resolved, "model": model, "limit": limit,
                "images": bool(body.get("images")), "allow_cloud": bool(body.get("allow_cloud"))}

    def _run_plan(self, job) -> dict:
        p, plans, code = job.params, [], 0
        confirm = lambda disclosure: p["allow_cloud"]               # 無人なので、問い合わせずに許可フラグだけで決める
        for index, t in enumerate(p["targets"]):
            if job.cancel.is_set():
                break
            job.log(tr("srv.target_log", label=t["label"], path=t["path"], profile=t["options"]["profile"]))
            items, extra, meta = api.plan_items(t["path"], p["model"], cfg=self.cfg, out_dir=self.out_dir, images=p["images"],
                                                limit=p["limit"], progress=job.log, confirm=confirm, options=t["options"],
                                                on_progress=lambda d, n, c, i=index: job.set_position(i, d, n, c),
                                                cancel=job.cancel)
            plans.append(api.to_plan(items, extra, meta))
            job.target_done(index, plans[-1])
            if meta["llm_targets"] and meta["llm_errors"] == meta["llm_targets"]:
                code = 4                                            # LLM に接続できない（計画は出る）
        return {"exit_code": code, "plans": plans, "cancelled": job.cancel.is_set()}

    # --- warmup（モデルを先に読み込む, #23） ---
    def warmup(self, body) -> dict:
        model = body.get("model") or self.cfg["models"][0]
        if not isinstance(model, str):
            raise bad(tr("srv.model_type"))
        client = llm.make_client(self.cfg, model)                   # 設定ミスは 400（ProviderError）
        t0 = time.time()
        ok, why = client.warm(self.cfg.get("llm", {}).get("timeout_sec", 180)) if hasattr(client, "warm") else (False, "")
        return {"model": model, "provider": getattr(client, "name", "ollama"), "ok": ok,
                "reason": why or (tr("srv.warm_reason") if ok else ""), "seconds": round(time.time() - t0, 1)}

    # --- classify（選んだ数件だけ, #24） ---
    def classify(self, body) -> dict:
        root = body.get("target")
        if not isinstance(root, str) or not root:
            raise bad(tr("srv.target_required"))
        model = body.get("model") or self.cfg["models"][0]
        if not isinstance(model, str):
            raise bad(tr("srv.model_type"))
        for k in ("images", "allow_cloud"):
            if not isinstance(body.get(k, False), bool):
                raise bad(tr("srv.bool_type", name=k))
        allow = bool(body.get("allow_cloud"))
        try:
            return api.plan_files(root, body.get("files"), model, cfg=self.cfg, out_dir=self.out_dir,
                                  images=bool(body.get("images")), confirm=lambda disclosure: allow)
        except ValueError as ex:
            raise bad(str(ex))

    # --- apply / undo ---
    def apply(self, body) -> dict:
        execute = body.get("execute", False)
        if not isinstance(execute, bool):
            raise bad(tr("srv.exec_type"))
        plan = self._plan_of(body)
        if not os.path.isdir(plan["root"]):
            raise bad(tr("srv.no_folder", paths=plan["root"]))
        with self.move_lock:
            try:
                r = api.apply_plan(plan, execute=execute, cfg=self.cfg, log_dir=self.out_dir)
            except (KeyError, TypeError, AttributeError) as ex:       # 必須項目の欠けた entries など
                raise bad(tr("srv.plan_bad_type", type=type(ex).__name__, err=ex))
        return {"schema_version": api.SCHEMA_VERSION, "command": "apply", **r}

    def correct(self, body) -> dict:
        """POST /corrections：計画の1行への人の訂正を記録する（#19。設定は書き換えない）。"""
        plan = self._plan_of(body)
        path, after = body.get("path"), body.get("after")
        if not isinstance(path, str) or not path:
            raise bad(tr("srv.path_required"))
        if not isinstance(after, dict):
            raise bad(tr("srv.after_required"))
        try:
            c = api.record_correction(plan, path, after, cfg=self.cfg)
        except ValueError as ex:
            raise bad(str(ex))
        return {"schema_version": api.SCHEMA_VERSION, "command": "correct", "correction": c,
                "log": learn.corrections_path()}

    def _plan_of(self, body) -> dict:
        """本文の `plan`、または完了したジョブの `job_id`（と `index`）の計画。形も確かめる。"""
        if "plan" in body:
            plan = body["plan"]
        elif "job_id" in body:
            job = self.jobs.get(body["job_id"])
            if job is None:
                raise HttpError(404, 3, tr("srv.job_missing", id=body["job_id"]))
            if job.status == "cancelled":
                raise HttpError(409, 3, tr("srv.job_cancelled"))
            if job.status != "done":
                raise HttpError(409, 3, tr("srv.job_running", status=job.status))
            idx = body.get("index", 0)
            plans = job.result["plans"]
            if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(plans):
                raise bad(tr("srv.index_range", max=len(plans) - 1))
            plan = plans[idx]
        else:
            raise bad(tr("srv.plan_required"))
        try:
            api.validate_plan(plan)
        except ValueError as ex:
            raise bad(tr("srv.plan_bad", err=ex))
        return plan

    def undo(self, body) -> dict:
        log = body.get("log")
        if not isinstance(log, str) or not log:
            raise bad(tr("srv.log_required"))
        path = os.path.abspath(log if os.path.isabs(log) else os.path.join(self.out_dir, log))
        inside = os.path.normcase(os.path.dirname(path)) == os.path.normcase(self.out_dir)
        if not inside or not LOG_NAME.match(os.path.basename(path)):
            raise bad(tr("srv.log_only_outdir"))
        if not os.path.isfile(path):
            raise HttpError(404, 3, tr("srv.log_missing", path=path))
        with self.move_lock:
            try:
                r = api.undo(path)
            except (OSError, KeyError, ValueError) as ex:
                raise bad(tr("srv.log_unreadable", err=ex))
        return {"schema_version": api.SCHEMA_VERSION, "command": "undo", **r}

    # --- health ---
    def health(self, query) -> dict:
        model = (query.get("model") or [None])[0] or self.cfg["models"][0]
        try:
            client = llm.make_client(self.cfg, model)
            ok, why = client.health(self.cfg.get("schedule", {}).get("health_timeout_sec", 3)) if hasattr(client, "health") else (True, "")
            llm_state = {"model": model, "provider": getattr(client, "name", "ollama"), "ok": ok, "reason": why}
        except llm.ProviderError as ex:
            llm_state = {"model": model, "provider": None, "ok": False, "reason": str(ex)}
        running = [j for j in self.jobs.all() if j.status in ("queued", "running")]
        return {"status": "ok", "version": dlorg.__version__, "language": self.cfg.get("language", "ja"),
                "out_dir": self.out_dir, "jobs_active": len(running), "llm": llm_state}


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    server_version = "Seiton"
    timeout = 30             # 本文を送ってこないクライアントでスレッドを塞がれない
    app: App = None          # サーバー作成時に差し替える

    def log_message(self, fmt, *args):
        if self.app.verbose:
            self.app.verbose(f"{self.address_string()} {fmt % args}")

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def _send(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _guard(self):
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            raise HttpError(403, 3, tr("srv.bad_host"))
        if self.headers.get("Origin") is not None:
            raise HttpError(403, 3, tr("srv.cross_origin"))
        got = self.headers.get("Authorization") or ""
        want = "Bearer " + self.app.token
        if not hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8")):
            raise HttpError(401, 3, tr("srv.auth"))

    def _read_raw(self):
        """本文を先に読む（認証エラーなどで読まずに応答すると、未読のデータが残って接続がリセットされる）。
        上限を超える本文は、メモリに溜めずに読み捨てる。(本文, エラー種別) を返す。"""
        n = self.headers.get("Content-Length")
        if n is None:
            return b"", None
        try:
            n = int(n)
            if n < 0:
                raise ValueError
        except ValueError:
            return b"", "bad"
        if n > self.server.max_body:
            left = n
            while left > 0:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                left -= len(chunk)
            return b"", "big"
        return (self.rfile.read(n) if n else b""), None

    def _body(self) -> dict:
        raw, err = self._raw, self._raw_err
        if err == "bad":
            raise bad(tr("srv.bad_length"))
        if err == "big":
            raise HttpError(413, 3, tr("srv.too_large", max=self.server.max_body))
        if not raw.strip():
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise bad(tr("srv.not_json"))
        if not isinstance(body, dict):
            raise bad(tr("srv.not_object"))
        return body

    def _dispatch(self, method):
        try:
            self._raw, self._raw_err = self._read_raw()
            self._guard()
            url = urlparse(self.path)
            matched = [(m, name, mt) for m, pattern, name in ROUTES if (mt := re.fullmatch(pattern, url.path))]
            if not matched:
                raise HttpError(404, 3, tr("srv.not_found", path=url.path))
            hit = next((x for x in matched if x[0] == method), None)
            if hit is None:
                raise HttpError(405, 3, tr("srv.method", method=method))
            _, name, mt = hit
            res = getattr(self, "r_" + name)(mt, parse_qs(url.query))
            if res is None:                           # 自分で応答を書いた（SSE）
                return
            status, obj = res
            self._send(status, obj)
            if name == "shutdown":                    # 応答を返し切ってから止める（先に止めると、応答が届かないことがある）
                threading.Thread(target=self.server.shutdown, daemon=True).start()
        except HttpError as ex:
            self._send(ex.status, {"error": {"code": ex.code, "message": ex.message}})
        except llm.ProviderError as ex:
            self._send(400, {"error": {"code": 3, "message": str(ex)}})
        except llm.ConsentRequired as ex:
            self._send(409, {"error": {"code": 5, "message": str(ex)}})
        except Exception as ex:                       # 想定外。詳細（パスなど）は返さず、型だけ
            self._send(500, {"error": {"code": 1, "message": tr("srv.internal", type=type(ex).__name__)}})

    # --- ルート ---
    def r_health(self, mt, q):
        return 200, self.app.health(q)

    def r_openapi(self, mt, q):
        return 200, openapi_spec()

    def r_plan(self, mt, q):
        job = self.app.jobs.submit(self.app.parse_plan_request(self._body()))
        return 202, job.to_dict(full=False)

    def r_jobs(self, mt, q):
        return 200, {"jobs": [j.to_dict(full=False) for j in sorted(self.app.jobs.all(), key=lambda j: j.created_at)]}

    def r_job(self, mt, q):
        job = self.app.jobs.get(mt.group(1))
        if job is None:
            raise HttpError(404, 3, tr("srv.job_missing", id=mt.group(1)))
        return 200, job.to_dict()

    def r_cancel(self, mt, q):
        job = self.app.jobs.get(mt.group(1))
        if job is None:
            raise HttpError(404, 3, tr("srv.job_missing", id=mt.group(1)))
        if not self.app.jobs.cancel(job):
            raise HttpError(409, 3, tr("srv.job_finished", status=job.status))
        return 202, job.to_dict(full=False)

    def r_events(self, mt, q):
        """GET /jobs/<id>/events：Server-Sent Events。最初から（または Last-Event-ID の次から）流し、ジョブが終わったら閉じる。"""
        job = self.app.jobs.get(mt.group(1))
        if job is None:
            raise HttpError(404, 3, tr("srv.job_missing", id=mt.group(1)))
        try:
            sent = max(0, int(self.headers.get("Last-Event-ID", "-1")) + 1)
        except ValueError:
            sent = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        while True:
            with job.lock:
                if len(job.events) <= sent and job.status not in FINISHED and not self.app.jobs.stopping:
                    job.changed.wait(HEARTBEAT_SEC)
                new = job.events[sent:]
                ended = job.status in FINISHED or self.app.jobs.stopping
            chunk = "".join(f"id: {sent + k}\nevent: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                            for k, (kind, data) in enumerate(new)) or ": keep-alive\n\n"
            sent += len(new)
            try:
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
            except OSError:                           # 呼び出し側が切った
                return None
            if ended and not new:
                return None

    def r_warmup(self, mt, q):
        return 200, self.app.warmup(self._body())

    def r_classify(self, mt, q):
        return 200, self.app.classify(self._body())

    def r_apply(self, mt, q):
        return 200, self.app.apply(self._body())

    def r_undo(self, mt, q):
        return 200, self.app.undo(self._body())

    def r_corrections(self, mt, q):
        return 200, self.app.correct(self._body())

    def r_shutdown(self, mt, q):
        return 200, {"status": "shutting down"}


ROUTES = [
    ("GET", r"/health", "health"),
    ("GET", r"/openapi\.json", "openapi"),
    ("POST", r"/plan", "plan"),
    ("GET", r"/jobs", "jobs"),
    ("GET", r"/jobs/([0-9a-f]{12})", "job"),
    ("POST", r"/jobs/([0-9a-f]{12})/cancel", "cancel"),
    ("GET", r"/jobs/([0-9a-f]{12})/events", "events"),
    ("POST", r"/warmup", "warmup"),
    ("POST", r"/classify", "classify"),
    ("POST", r"/apply", "apply"),
    ("POST", r"/undo", "undo"),
    ("POST", r"/corrections", "corrections"),
    ("POST", r"/shutdown", "shutdown"),
]


def make_server(cfg, out_dir, *, host="127.0.0.1", port=0, token=None, max_body=MAX_BODY, verbose=None):
    """待ち受けるサーバーを作る（serve_forever() は呼び出し側）。ループバック以外の host は ProviderError。
    返す server に .app（App）と .token、.url がある。"""
    if not llm.is_loopback(host):
        raise llm.ProviderError(tr("srv.loopback_only", host=host))
    token = token or secrets.token_urlsafe(32)
    if len(token) < 16:
        raise llm.ProviderError(tr("srv.token_short"))
    app = App(cfg, out_dir, token, verbose)
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = False             # server_close() が、処理中のリクエスト（移動中の apply など）の完了を待つ
    httpd.max_body = max_body
    app.httpd = httpd
    httpd.app, httpd.token = app, token
    close = httpd.server_close

    def server_close():
        # server_close は処理中のリクエストの完了を待つ。開いたままの SSE（待機中のジョブなど）を先に閉じさせる。
        app.jobs.stopping = True
        for job in app.jobs.all():
            with job.lock:
                job.changed.notify_all()
        close()
    httpd.server_close = server_close
    httpd.url = f"http://{host if host != 'localhost' else '127.0.0.1'}:{httpd.server_address[1]}"
    return httpd


# ---------- OpenAPI ----------
def openapi_spec() -> dict:
    err = {"$ref": "#/components/responses/Error"}
    ref = lambda n: {"$ref": f"#/components/schemas/{n}"}
    json_body = lambda schema: {"required": True, "content": {"application/json": {"schema": schema}}}
    ok = lambda desc, schema: {"description": desc, "content": {"application/json": {"schema": schema}}}
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Seiton-core local API",
            "version": dlorg.__version__,
            "description": ("`seiton serve` が 127.0.0.1 だけで待ち受けるローカルAPI。ファイルを動かせるので、全リクエストにトークンが要る"
                            "（起動時に標準出力の1行目へ出るJSONの `token`）。ブラウザからの別オリジン（Origin ヘッダ付き）と、"
                            "ループバック以外の Host は拒否する。計画・結果の形は schema/*.json（plan / result / run）。"
                            "エラーは {\"error\": {\"code\", \"message\"}}（code は CLI の終了コードと同じ意味: 1 想定外／3 入力・設定／5 クラウド送信が未確認）。"),
        },
        "servers": [{"url": "http://127.0.0.1:8765", "description": "既定のポート（--port で変更。0 なら空いているポート）"}],
        "security": [{"bearer": []}],
        "paths": {
            "/health": {"get": {
                "summary": "動作確認。LLM に接続できるかも返す", "operationId": "health",
                "parameters": [{"name": "model", "in": "query", "required": False, "schema": {"type": "string"},
                                "description": "確認するモデル（省略すると config の先頭）"}],
                "responses": {"200": ok("状態", ref("Health")), "401": err, "403": err}}},
            "/plan": {"post": {
                "summary": "整理計画を作るジョブを開始する（ファイルは変更しない）", "operationId": "createPlan",
                "description": "時間がかかるのでジョブで返す。`GET /jobs/{job_id}` で完了まで確認する。ジョブは1本ずつ順に実行される。",
                "requestBody": json_body(ref("PlanRequest")),
                "responses": {"202": ok("ジョブを受け付けた", ref("JobSummary")), "400": err, "401": err, "403": err, "413": err}}},
            "/jobs": {"get": {
                "summary": "ジョブの一覧（新しいものから最大 50 件の完了分を覚えている）", "operationId": "listJobs",
                "responses": {"200": ok("一覧", {"type": "object", "properties": {"jobs": {"type": "array", "items": ref("JobSummary")}}}),
                              "401": err, "403": err}}},
            "/jobs/{job_id}": {"get": {
                "summary": "ジョブの状態と結果", "operationId": "getJob",
                "parameters": [{"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {"200": ok("状態（done なら result に計画）", ref("Job")), "401": err, "403": err, "404": err}}},
            "/jobs/{job_id}/cancel": {"post": {
                "summary": "実行中・待機中の plan ジョブを中断する", "operationId": "cancelJob",
                "description": ("待機中のジョブはすぐ `cancelled` になる。実行中のジョブは、次の1件の前で止まり、そこまでの計画が `result.plans` に残る"
                                "（未判定の分は `review`。`cancelled: true`）。止まるまで `GET /jobs/{job_id}` で確認する。終わったジョブは 409。"),
                "parameters": [{"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {"202": ok("中断を受け付けた", ref("JobSummary")), "401": err, "403": err, "404": err, "409": err}}},
            "/jobs/{job_id}/events": {"get": {
                "summary": "ジョブの進み具合を Server-Sent Events で受け取る（ポーリングの代わり）", "operationId": "jobEvents",
                "description": ("`text/event-stream`。最初のイベントから流し（`Last-Event-ID` があればその次から）、ジョブが終わると閉じる。"
                                "イベント: `progress`（1件判定するごと。`target_index`・`done`・`total`・`current`）、"
                                "`target`（対象1つの計画ができた。`summary`。計画そのものは `GET /jobs/{job_id}` の `result`）、"
                                "`end`（`status`・`error`。最後に1回）。イベントが無いあいだは 15 秒ごとにコメント行（`: keep-alive`）。"
                                "`id` は 0 からの通し番号。"),
                "parameters": [{"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}},
                               {"name": "Last-Event-ID", "in": "header", "required": False, "schema": {"type": "string"}}],
                "responses": {"200": {"description": "イベントの流れ", "content": {"text/event-stream": {"schema": {"type": "string"}}}},
                              "401": err, "403": err, "404": err}}},
            "/warmup": {"post": {
                "summary": "モデルを先に読み込んでおく（最初の判定の待ちを先に済ませる）", "operationId": "warmup",
                "description": "Ollama は問い合わせ文なしでモデルを読み込む（`llm.keep_alive`、既定 30m）。クラウドと OpenAI 互換は何もせず `ok: false`（クラウドへは送らない）。",
                "requestBody": {"required": False, "content": {"application/json": {"schema": {"type": "object", "properties": {
                    "model": {"type": "string", "description": "省略すると config の先頭のモデル"}}}}}},
                "responses": {"200": ok("結果", {"type": "object", "properties": {
                    "model": {"type": "string"}, "provider": {"type": "string"}, "ok": {"type": "boolean"},
                    "reason": {"type": "string"}, "seconds": {"type": "number"}}}), "400": err, "401": err, "403": err}}},
            "/classify": {"post": {
                "summary": "選んだファイル（最大 50 件）だけを、その場で判定して計画を返す（ファイルは変更しない）", "operationId": "classifyFiles",
                "description": "フォルダ全体を走査しない軽い入口（ファイラーで選んだ数件・プレビューの 1 件など）。ジョブにせず、その場で返す。重複・旧版の判定は選んだ中だけで行う。機密・クラウドの安全策は plan と同じ。",
                "requestBody": json_body(ref("ClassifyRequest")),
                "responses": {"200": ok("計画（files に選んだパス）", {"type": "object"}), "400": err, "401": err, "403": err, "409": err, "413": err}}},
            "/apply": {"post": {
                "summary": "計画を実行する（既定は dry-run。`execute: true` のときだけ移動する）", "operationId": "applyPlan",
                "description": "計画は本文の `plan` か、完了したジョブの `job_id`（と `index`）で渡す。結果の形は schema/result.schema.json。",
                "requestBody": json_body(ref("ApplyRequest")),
                "responses": {"200": ok("結果（schema/result.schema.json）", {"type": "object"}), "400": err, "401": err, "403": err,
                              "404": err, "409": err, "413": err}}},
            "/undo": {"post": {
                "summary": "apply のログを元に戻す", "operationId": "undo",
                "description": "読めるのは出力フォルダ内の `apply_log_*.csv` だけ。",
                "requestBody": json_body(ref("UndoRequest")),
                "responses": {"200": ok("結果（schema/result.schema.json）", {"type": "object"}), "400": err, "401": err, "403": err, "404": err}}},
            "/corrections": {"post": {
                "summary": "計画の1行への訂正を記録する（訂正から学ぶ。設定は書き換えない）", "operationId": "recordCorrection",
                "description": ("個人用の learn/corrections.local.jsonl に足す（同じファイルの前の訂正は置き換え）。"
                                "候補づくりと取り込みは `seiton learn` / `seiton learn --adopt`（人が確認したものだけ）。"
                                "機密（計画で sensitive、または訂正後が機密）は本文を記録しない。"),
                "requestBody": json_body(ref("CorrectionRequest")),
                "responses": {"200": ok("記録した内容（correction）と記録の場所（log）", {"type": "object"}), "400": err, "401": err,
                              "403": err, "404": err, "409": err, "413": err}}},
            "/shutdown": {"post": {
                "summary": "サーバーを終了する", "operationId": "shutdown",
                "responses": {"200": ok("終了する", {"type": "object", "properties": {"status": {"type": "string"}}}), "401": err, "403": err}}},
            "/openapi.json": {"get": {
                "summary": "この定義", "operationId": "openapi",
                "responses": {"200": ok("OpenAPI", {"type": "object"}), "401": err, "403": err}}},
        },
        "components": {
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "description": "起動時に出力される token"}},
            "responses": {"Error": {"description": "エラー", "content": {"application/json": {"schema": ref("Error")}}}},
            "schemas": {
                "Error": {"type": "object", "required": ["error"], "properties": {"error": {
                    "type": "object", "required": ["code", "message"],
                    "properties": {"code": {"type": "integer", "enum": [1, 3, 5]}, "message": {"type": "string"}}}}},
                "Health": {"type": "object", "properties": {
                    "status": {"type": "string"}, "version": {"type": "string"}, "language": {"type": "string"},
                    "out_dir": {"type": "string"}, "jobs_active": {"type": "integer"},
                    "llm": {"type": "object", "properties": {"model": {"type": "string"}, "provider": {"type": "string", "nullable": True},
                                                             "ok": {"type": "boolean"}, "reason": {"type": "string"}}}}},
                "Target": {"oneOf": [{"type": "string"}, {"type": "object", "required": ["path"], "properties": {
                    "path": {"type": "string"}, "profile": {"type": "string"},
                    "keep_ext": {"type": "array", "items": {"type": "string"}}, "keep_folders": {"type": "boolean"},
                    "exclude_folders": {"type": "array", "items": {"type": "string"}}}}]},
                "ClassifyRequest": {"type": "object", "required": ["target", "files"], "properties": {
                    "target": {"type": "string", "description": "対象フォルダ（files の基準）"},
                    "files": {"type": "array", "minItems": 1, "maxItems": 50, "items": {"type": "string"},
                              "description": "target からの相対パス（/ 区切り）か、target の中の絶対パス"},
                    "model": {"type": "string", "description": "省略すると config の先頭のモデル。`mock` は LLM なし"},
                    "images": {"type": "boolean", "default": False},
                    "allow_cloud": {"type": "boolean", "default": False, "description": "クラウドのプロバイダへの送信を許可する（無人なので確認の代わり）"}}},
                "PlanRequest": {"type": "object", "properties": {
                    "targets": {"type": "array", "items": ref("Target"), "description": "省略すると config の targets（既定: ダウンロード）。`target`（1つ）でも可"},
                    "model": {"type": "string", "description": "省略すると config の先頭のモデル。`mock` は LLM なし"},
                    "images": {"type": "boolean", "default": False}, "limit": {"type": "integer", "minimum": 0, "default": 0},
                    "allow_cloud": {"type": "boolean", "default": False,
                                    "description": "クラウドのモデルへ送る内容を確認なしで許可する（機密は送られない）。無いとクラウドは code 5 で失敗する"}}},
                "JobSummary": {"type": "object", "properties": {
                    "job_id": {"type": "string"}, "status": {"type": "string", "enum": ["queued", "running", "done", "error", "cancelled"]},
                    "position": {"type": "object", "description": "LLM の問い合わせの進み具合（実行中の対象と、その中の件数）",
                                 "properties": {"target_index": {"type": "integer"}, "done": {"type": "integer"},
                                                "total": {"type": "integer"}, "current": {"type": "string"}}},
                    "targets": {"type": "array", "items": {"type": "string"}}, "model": {"type": "string"},
                    "created_at": {"type": "number"}, "started_at": {"type": "number", "nullable": True},
                    "finished_at": {"type": "number", "nullable": True},
                    "error": {"$ref": "#/components/schemas/JobError"}}},
                "JobError": {"type": "object", "properties": {"code": {"type": "integer"}, "message": {"type": "string"}}},
                "Job": {"allOf": [ref("JobSummary"), {"type": "object", "properties": {
                    "progress": {"type": "array", "items": {"type": "string"}, "description": "進捗ログ（最大 500 行）"},
                    "result": {"type": "object", "nullable": True, "properties": {
                        "exit_code": {"type": "integer", "enum": [0, 4], "description": "4 = LLM に接続できなかった（計画は出る）"},
                        "cancelled": {"type": "boolean", "description": "中断された（plans はそこまでの計画。未判定の分は review）"},
                        "plans": {"type": "array", "items": {"type": "object", "description": "schema/plan.schema.json"},
                                  "description": "対象の順の計画JSON"}}}}}]},
                "ApplyRequest": {"type": "object", "properties": {
                    "plan": {"type": "object", "description": "計画JSON（schema/plan.schema.json）"},
                    "job_id": {"type": "string", "description": "完了（done）した plan ジョブ（`plan` の代わり。中断したジョブは使えない）"},
                    "index": {"type": "integer", "default": 0, "description": "job_id の何番目の対象か"},
                    "execute": {"type": "boolean", "default": False, "description": "true のときだけ実際に移動する"}}},
                "UndoRequest": {"type": "object", "required": ["log"], "properties": {
                    "log": {"type": "string", "description": "apply の結果の log（出力フォルダ内の apply_log_*.csv。ファイル名だけでも可）"}}},
                "CorrectionRequest": {"type": "object", "required": ["path", "after"], "properties": {
                    "plan": {"type": "object", "description": "計画JSON（schema/plan.schema.json）"},
                    "job_id": {"type": "string", "description": "完了（done）した plan ジョブ（`plan` の代わり）"},
                    "index": {"type": "integer", "default": 0, "description": "job_id の何番目の対象か"},
                    "path": {"type": "string", "description": "直したファイル（計画の entries の path）"},
                    "after": {"type": "object", "description": "直した項目だけ", "properties": {
                        "theme": {"type": "string", "description": "テーマ（config の themes のどれか）"},
                        "title": {"type": "string"}, "doc_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "kind": {"type": "string"}}}}},
            },
        },
    }
