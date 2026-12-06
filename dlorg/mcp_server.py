"""`seiton mcp`：Model Context Protocol のサーバー（標準入出力）。Claude などの呼び出し側 AI から整理を使うための入口。

公開する道具は **plan / explain / apply_plan の3つだけ**。`rename_file` のような生の操作は出さない。
守り（呼び出し側を信用して素通りさせない）:
  - 計画はサーバーが覚えていて、呼び出し側は plan_id を渡すだけ。計画の中身（移動先・名前）は書き換えられない。
    apply_plan の exclude は「対象から外す」方向にだけ働く（足すことはできない）。
  - 実行（execute=true）は、同じ plan_id・同じ exclude での dry-run を先に済ませたものだけ。実行した計画は使い捨て。
  - 実際の移動は api.apply_plan を通る（機密・要確認は動かさない／移動先は整理済み・隔離フォルダの中だけ／
    サイズ・日付・SHA-256 の照合／ログCSV＝undo できる）。
  - 機密ファイルの中身は返さない。返すのはパス・サイズ・テーマ・名前案・理由などのメタデータだけ。
  - クラウドLLMへの送信は、呼び出し側ではなく **起動する人** が `--allow-cloud` で決める。`--read-only` なら実行は常に dry-run。

SDK（`mcp`）は任意の extras（`pip install seiton-core[mcp]`）。このモジュールは、SDK が無くても import できる
（Service は SDK なしで使え、テストできる）。呼び出し側 AI 向けなので、道具の説明とエラーは英語で固定。
"""
from __future__ import annotations
import collections, os, threading, uuid

import dlorg
from . import api, llm

MAX_PLANS = 20             # 覚えておく計画の数（古いものから忘れる）
MAX_ENTRIES = 200          # plan が返す項目の上限（残りは explain で調べる）
MAX_LIST = 50              # explain / apply_plan が返す一覧の上限

INSTRUCTIONS = (
    "Seiton-core tidies a messy folder (Downloads, Desktop, an inbox). Workflow: "
    "1) plan(target) builds a plan and changes nothing. "
    "2) explain(plan_id, path) shows why an item got its folder, name and action; explain(plan_id) lists what needs attention. "
    "3) apply_plan(plan_id) is a dry run that lists the moves; show it to the user. "
    "4) Only after the user agrees, call apply_plan(plan_id, execute=true) with the same exclude list. "
    "Files are moved into an organized-box or quarantine folder inside the target, never deleted, and can be undone with the log. "
    "Sensitive files and items marked review are never moved. Use exclude to leave files out; it can never add files."
)

ACTION_MEANING = {
    "keep": "Keep. It is moved into the organized folder under dest_dir, renamed to new_name if one is given.",
    "delete_candidate": "Looks safe to delete (for example a duplicate or an unfinished download). It is moved to the quarantine folder, not deleted.",
    "review": "Needs a human decision. It is never moved by apply_plan.",
}


class ServiceError(Exception):
    """呼び出し側に見せてよいエラー（入力の誤り・設定の誤り・手順違反）。"""


def available() -> tuple[bool, str]:
    """MCP の SDK が使えるか。"""
    try:
        import mcp.server.mcpserver  # noqa: F401
    except Exception as e:
        return False, type(e).__name__
    return True, ""


def _norm(p: str) -> str:
    return str(p).replace("\\", "/").strip("/")


def _brief(e: dict) -> dict:
    return {"path": e["path"], "action": e["action"], "theme": e["theme"], "dest_dir": e["dest_dir"],
            "new_name": e["new_name"], "sensitive": e["sensitive"]}


class Service:
    """3つの道具の中身。SDK に依存しない（例外は ServiceError）。"""

    def __init__(self, cfg, out_dir, *, read_only=False, allow_cloud=False):
        self.cfg, self.out_dir = cfg, os.path.abspath(out_dir)
        self.read_only, self.allow_cloud = read_only, allow_cloud
        self.lock = threading.Lock()                  # 計画の記録
        self.move_lock = threading.Lock()             # 実行は同時に1つだけ
        self.plans: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self.dry_runs: dict[str, tuple] = {}          # plan_id → dry-run 済みの exclude

    # --- 内部 ---
    def _get(self, plan_id) -> dict:
        with self.lock:
            rec = self.plans.get(plan_id)
        if rec is None:
            raise ServiceError(f"Unknown plan_id {plan_id!r}. It may be wrong, already applied, or forgotten; call plan again.")
        return rec

    def _remember(self, plan: dict) -> str:
        plan_id = uuid.uuid4().hex[:12]
        with self.lock:
            self.plans[plan_id] = {"plan": plan}
            while len(self.plans) > MAX_PLANS:
                old, _ = self.plans.popitem(last=False)
                self.dry_runs.pop(old, None)
        return plan_id

    # --- plan ---
    def plan(self, target=None, model=None, limit=0) -> dict:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise ServiceError("limit must be an integer >= 0 (0 = no limit).")
        try:
            resolved = api.resolve_targets(self.cfg, [target] if target else None)
        except llm.ProviderError as ex:
            raise ServiceError(str(ex))
        if not resolved:
            raise ServiceError("No target folder. Pass target, or set targets in the config.")
        t = resolved[0]
        if not os.path.isdir(t["path"]):
            raise ServiceError(f"Target folder not found: {t['path']}")
        model = model or self.cfg["models"][0]
        if not isinstance(model, str):
            raise ServiceError("model must be a string.")
        try:
            llm.make_client(self.cfg, model)
            items, extra, meta = api.plan_items(t["path"], model, cfg=self.cfg, out_dir=self.out_dir, limit=limit,
                                                confirm=lambda disclosure: self.allow_cloud, options=t["options"])
        except llm.ProviderError as ex:
            raise ServiceError(str(ex))
        except llm.ConsentRequired:
            raise ServiceError("This model sends file metadata to a cloud service, which the person who started this "
                               "server has not allowed. Use a local model, or restart the server with --allow-cloud.")
        plan = api.to_plan(items, extra, meta)
        plan_id = self._remember(plan)
        entries = sorted(plan["entries"], key=lambda e: (e["action"] == "keep", e["path"]))   # 要確認・削除候補を先に
        shown = entries[:MAX_ENTRIES]
        return {"plan_id": plan_id, "root": plan["root"], "model": model, "summary": plan["summary"],
                "entries": [_brief(e) for e in shown], "entries_truncated": len(entries) > len(shown),
                "next": "Use explain(plan_id, path) for the reasons behind an item, then apply_plan(plan_id) for a dry run."}

    # --- explain ---
    def explain(self, plan_id, path=None) -> dict:
        plan = self._get(plan_id)["plan"]
        if path is None:
            entries = plan["entries"]
            by = lambda k: dict(collections.Counter(e[k] or "(none)" for e in entries if e["type"] == "file"))
            attention = [_brief(e) for e in entries if e["action"] in ("review", "delete_candidate")]
            return {"plan_id": plan_id, "root": plan["root"], "summary": plan["summary"],
                    "by_action": by("action"), "by_theme": by("theme"),
                    "needs_attention": attention[:MAX_LIST], "needs_attention_truncated": len(attention) > MAX_LIST,
                    "action_meaning": ACTION_MEANING}
        want = _norm(path)
        for e in plan["entries"]:
            if _norm(e["path"]) == want:
                out = dict(e)
                out["meaning"] = ACTION_MEANING.get(e["action"], "")
                if e["sensitive"]:
                    out["note"] = "Sensitive: never sent to a cloud model and never moved by apply_plan. Contents are not shown."
                return out
        raise ServiceError(f"No such path in this plan: {path!r}. Paths are relative to the root and use '/'.")

    # --- apply_plan ---
    def apply_plan(self, plan_id, execute=False, exclude=None) -> dict:
        if not isinstance(execute, bool):
            raise ServiceError("execute must be true or false.")
        rec = self._get(plan_id)
        plan = rec["plan"]
        if exclude is None:
            exclude = []
        if not isinstance(exclude, list) or not all(isinstance(x, str) for x in exclude):
            raise ServiceError("exclude must be a list of paths.")
        known = {_norm(e["path"]) for e in plan["entries"]}
        unknown = sorted({_norm(x) for x in exclude} - known)
        if unknown:
            raise ServiceError(f"exclude has paths that are not in the plan (nothing was done): {unknown[:10]}")
        key = tuple(sorted({_norm(x) for x in exclude}))
        if execute:
            if self.read_only:
                raise ServiceError("This server was started with --read-only: apply_plan can only do a dry run.")
            if self.dry_runs.get(plan_id) != key:
                raise ServiceError("Run apply_plan(plan_id) as a dry run first, with the same exclude list, and show "
                                   "the result to the user. Then call it again with execute=true.")
        sub = dict(plan)
        sub["entries"] = [e for e in plan["entries"] if _norm(e["path"]) not in set(key)]
        with self.move_lock:
            try:
                r = api.apply_plan(sub, execute=execute, cfg=self.cfg, log_dir=self.out_dir)
            except (KeyError, TypeError, AttributeError, OSError) as ex:
                raise ServiceError(f"The plan could not be applied: {type(ex).__name__}")
            if execute:
                with self.lock:
                    self.plans.pop(plan_id, None)                 # 使い捨て（同じ計画を二度実行させない）
                    self.dry_runs.pop(plan_id, None)
            else:
                self.dry_runs[plan_id] = key
        moves = [{"kind": m["kind"], "from": os.path.relpath(m["src"], plan["root"]).replace("\\", "/"),
                  "to": os.path.relpath(m["dst"], plan["root"]).replace("\\", "/")} for m in r["moves"]]
        out = {"executed": execute, "moved": r["moved"], "failed": r["failed"], "planned_moves": len(moves),
               "moves": moves[:MAX_LIST], "moves_truncated": len(moves) > MAX_LIST,
               "skipped": r["skipped"][:MAX_LIST], "skipped_total": len(r["skipped"]),
               "log": os.path.basename(r["log"]) if r["log"] else None}
        if execute:
            out["undo"] = "Files can be restored with `seiton undo <out dir>/" + (out["log"] or "") + "`."
        else:
            out["next"] = "This was a dry run. Nothing was moved. Show it to the user; if they agree, call apply_plan again with execute=true and the same exclude."
        return out


def build_server(service: Service):
    """Service を MCP の3つの道具として公開するサーバー（SDK が要る）。"""
    import functools
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    srv = MCPServer("seiton-core", instructions=INSTRUCTIONS, version=dlorg.__version__)

    def guard(fn):
        @functools.wraps(fn)
        def run(*a, **k):
            try:
                return fn(*a, **k)
            except ServiceError as ex:
                raise ToolError(str(ex))
        return run

    @srv.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    @guard
    def plan(target: str | None = None, model: str | None = None, limit: int = 0) -> dict:
        """Build a tidy-up plan for one folder. Changes nothing. Returns a plan_id and a summary; items that need attention come first.

        target: folder path (default: the first configured target, usually Downloads).
        model: local model name (default: the configured one). limit: cap on files sent to the LLM (0 = no cap)."""
        return service.plan(target, model, limit)

    @srv.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    @guard
    def explain(plan_id: str, path: str | None = None) -> dict:
        """Explain a plan. With path: why that file got its theme, destination, new name and action (rule or LLM, reasons).
        Without path: counts by action and theme, and the items that need attention (review / delete candidates).
        Never returns file contents."""
        return service.explain(plan_id, path)

    @srv.tool(annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=False))
    @guard
    def apply_plan(plan_id: str, execute: bool = False, exclude: list[str] | None = None) -> dict:
        """Apply a plan made by plan(). The default is a dry run that only lists the moves. Show it to the user first.
        execute=true moves the files (never deletes; undoable) and is accepted only after a dry run with the same exclude list.
        exclude: paths to leave out. Sensitive files and items marked review are never moved."""
        return service.apply_plan(plan_id, execute, exclude)

    return srv


def serve_stdio(cfg, out_dir, *, read_only=False, allow_cloud=False) -> None:
    os.makedirs(out_dir, exist_ok=True)
    build_server(Service(cfg, out_dir, read_only=read_only, allow_cloud=allow_cloud)).run("stdio")
