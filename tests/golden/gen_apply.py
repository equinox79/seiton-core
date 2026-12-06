"""apply / undo（dlorg/api.py の plan_moves・apply_plan・undo・validate_plan）の正解データ。Rust 版が同じ動きをすることを確かめる。

各シナリオ：golden のケースの入力を一時フォルダに作る → Python 版で計画 → （ファイルの細工・計画の改ざん）→
dry-run の一覧 → 実行 → 木の様子とログ → （undo 前の細工）→ undo → 木の様子。
パスは対象フォルダからの相対（/ 区切り）にそろえる。出力：tests/golden/apply/vectors.json
"""
from __future__ import annotations
import base64, csv, hashlib, json, os, sys, tempfile, time

from tests.golden.util import CASES_DIR, ROOT, VOLATILE, materialize, public_config_path

PATH = os.path.join(ROOT, "tests", "golden", "apply", "vectors.json")
PLACEHOLDER = "<ROOT>"


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def _case(name: str) -> dict:
    with open(os.path.join(CASES_DIR, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def _rel(root: str, p: str) -> str:
    return os.path.relpath(p, root).replace(os.sep, "/")


def _tree(root: str) -> dict:
    files, dirs = {}, []
    for dp, dns, fns in os.walk(root):
        for d in dns:
            dirs.append(_rel(root, os.path.join(dp, d)))
        for fn in fns:
            p = os.path.join(dp, fn)
            with open(p, "rb") as f:
                files[_rel(root, p)] = hashlib.sha256(f.read()).hexdigest()
    return {"dirs": sorted(dirs), "files": dict(sorted(files.items()))}


def _norm_moves(root, moves):
    return [{"kind": m["kind"], "src": _rel(root, m["src"]), "dst": _rel(root, m["dst"]), "size": m["size"]} for m in moves]


def _apply_file_ops(root, ops):
    for op in ops:
        p = os.path.join(root, *op["path"].split("/"))
        if op["op"] == "write":
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(op["text"].encode("utf-8"))
            os.utime(p, (op["mtime"], op["mtime"]))
        elif op["op"] == "delete":
            os.remove(p)
        elif op["op"] == "touch_now":
            now = time.time()
            os.utime(p, (now, now))


def _undo_ops(root, ops, moves):
    """undo の前の細工。path は apply 前の相対パス。移動先は apply の結果から引く。"""
    by_src = {_rel(root, m["src"]): m["dst"] for m in moves}
    for op in ops:
        if op["op"] == "occupy":                       # 元の場所に別のファイルを置く
            p = os.path.join(root, *op["path"].split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"someone else")
        elif op["op"] == "modify_moved":               # 移動後に中身を書き換える
            with open(by_src[op["path"]], "ab") as f:
                f.write(b" edited")
        elif op["op"] == "delete_moved":
            os.remove(by_src[op["path"]])


def scenario(name, case_name, *, file_ops=(), entry_edit=None, undo_ops=(), execute=True):
    from dlorg import api
    case = _case(case_name)
    keys = ("SEITON_HOME", "SEITON_LANGUAGE")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as work:
            os.environ["SEITON_HOME"], os.environ["SEITON_LANGUAGE"] = home, case["language"]
            root = os.path.join(work, case.get("root_name", "target"))
            os.makedirs(root)
            materialize(case, root)
            cfg = api.load_config(public_config_path())
            before = _tree(root)
            plan = api.plan(root, "mock", cfg=cfg, out_dir=os.path.join(home, "out"))
            if entry_edit:
                entry_edit(plan)
            _apply_file_ops(root, file_ops)
            tampered = _tree(root)
            moves, skipped = api.plan_moves(plan, cfg)
            dry = {"moves": _norm_moves(root, moves), "skipped": skipped}
            log_dir = os.path.join(home, "logs")
            res = api.apply_plan(plan, execute=execute, cfg=cfg, log_dir=log_dir)
            out = {"name": name, "case": case_name, "language": case["language"], "root_name": case.get("root_name", "target"),
                   "file_ops": list(file_ops), "undo_ops": list(undo_ops), "execute": execute,
                   "plan": {k: v for k, v in plan.items() if k not in VOLATILE} | {"root": PLACEHOLDER},
                   "tree_before": tampered, "dry": dry}
            exp = {"moved": res["moved"], "failed": res["failed"], "skipped": res["skipped"],
                   "moves": _norm_moves(root, res["moves"]), "executed": res["executed"], "has_log": bool(res["log"])}
            out["apply"] = exp
            if execute:
                with open(res["log"], newline="", encoding="utf-8-sig") as f:
                    rows = list(csv.reader(f))
                out["log_header"] = rows[0]
                out["log_rows"] = [[r[0], _rel(root, r[1]), _rel(root, r[2]), r[3], r[4], r[5]] for r in rows[1:]]
                with open(res["log"], "rb") as f:
                    raw = f.read()
                out["log_bom"] = raw.startswith(b"\xef\xbb\xbf")
                out["log_crlf"] = b"\r\n" in raw
                out["tree_after"] = _tree(root)
                _undo_ops(root, undo_ops, res["moves"])
                u = api.undo(res["log"])
                out["undo"] = {"restored": u["restored"],
                               "skipped": [{"path": _rel(root, s["path"]), "reason": s["reason"]} for s in u["skipped"]]}
                out["tree_after_undo"] = _tree(root)
            out["tree_original"] = before
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        from dlorg import messages
        messages.set_language("ja")
    return out


def _entry(plan, path):
    return next(e for e in plan["entries"] if e["path"] == path)


def build() -> list:
    out = []
    for c in ("ja_basic", "ja_rules", "en_rules", "ja_docs", "en_docs", "ja_documents", "ja_desktop", "en_samples"):
        out.append(scenario(f"normal {c}", c))
    out.append(scenario("dry-run only", "ja_basic", execute=False))
    # 計画の改ざん・外部ツール製の計画（範囲を越えさせない）
    def hostile(plan):
        e = _entry(plan, "請求書_2024.txt")
        e["path"] = "../outside.txt"
        e = _entry(plan, "お知らせ.txt")
        e["new_name"] = "../../evil.txt"
        e = _entry(plan, "download (3).txt")
        e["new_name"] = "a:b.txt"
        e = _entry(plan, "20200517_ハンドリング練習.txt")
        e["dest_dir"] = "../../escape"
        e = _entry(plan, "pw.txt")
        e["sensitive"] = False
        e["action"] = "keep"
        e = _entry(plan, "photo.jpg")
        e["path"] = "/etc/passwd"
        e = _entry(plan, "空白だけ.txt")
        e["new_name"] = "sub\\name.txt"
    out.append(scenario("hostile plan", "ja_basic", entry_edit=hostile))
    def collide(plan):
        for p in ("お知らせ.txt", "download (3).txt"):
            e = _entry(plan, p)
            e["new_name"], e["dest_dir"], e["action"] = "same.txt", "2024/その他", "keep"
    out.append(scenario("same destination twice", "ja_basic", entry_edit=collide))
    # ファイルを計画のあとで変える（変わったものは動かさない）
    out.append(scenario("files changed after the plan", "ja_basic", file_ops=[
        {"op": "write", "path": "お知らせ.txt", "text": "書き換えた", "mtime": 1709640000 - 40 * 86400},       # 大きさが変わる
        {"op": "write", "path": "pw.txt", "text": "パスワード: abc", "mtime": 1709640000 - 10 * 86400},      # 日付が変わる
        {"op": "write", "path": "dup.txt", "text": "diff", "mtime": 1709640000 - 30 * 86400},                # 同じ大きさ・日付で中身が違う（sha256）
        {"op": "delete", "path": "photo.jpg"},
        {"op": "touch_now", "path": "sub/note.txt"},                                                           # 7 日未満
    ]))
    # 移動先にすでにファイルがある（上書きせず連番）
    out.append(scenario("destination already exists", "ja_basic", file_ops=[
        {"op": "write", "path": "_整理済み/2024/その他/お知らせ.txt", "text": "既にある", "mtime": 1709640000},
        {"op": "write", "path": "_to_delete/dup (1).txt", "text": "既にある", "mtime": 1709640000}]))
    # undo の前の細工（戻せないものは戻さず報告）
    out.append(scenario("undo with trouble", "ja_basic", undo_ops=[
        {"op": "occupy", "path": "dup (1).txt"}, {"op": "modify_moved", "path": "setup_app_v1.0.exe"},
        {"op": "delete_moved", "path": "movie.mp4.crdownload"}]))
    return out


def validate_vectors() -> list:
    from dlorg import api, messages
    out = []
    for lang in ("ja", "en"):
        messages.set_language(lang)
        for title, p in (("not an object", []), ("wrong version", {"schema_version": 2, "root": "x", "entries": []}),
                         ("no root", {"schema_version": 1, "entries": []}), ("entries not a list", {"schema_version": 1, "root": "x", "entries": 3}),
                         ("fine", {"schema_version": 1, "root": "x", "entries": []})):
            try:
                api.validate_plan(p)
                res = {"ok": True}
            except ValueError as e:
                res = {"error": str(e)}
            out.append({"lang": lang, "title": title, "plan": p, "out": res})
    messages.set_language("ja")
    return out


def render() -> dict:
    return {PATH: _dump({"scenarios": build(), "validate": validate_vectors()})}


if __name__ == "__main__":
    for path, text in render().items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("書いた:", path)
    sys.exit(0)
