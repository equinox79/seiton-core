"""公開API。他のソフトからはこのモジュールだけを使う（CLI の organize.py も同じ関数を呼ぶだけ）。

    from dlorg import api
    plan = api.plan(r"C:\\Users\\me\\Downloads", model="qwen3.5:4b")   # 計画JSON（dict）
    api.save_plan(plan, "plan.json")

ファイルの移動・改名・削除は一切しない（計画を作るだけ）。計画の形は schema/plan.schema.json。
"""
from __future__ import annotations
import copy, datetime, hashlib, json, os, re, time

from . import extract, llm, paths, rules

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_VERSION = 1
ACTION = {"残す": "keep", "削除候補": "delete_candidate", "要確認": "review"}
SOURCE = {"ルール": "rule", "LLM": "llm"}


def _noop(*_a, **_k):
    pass


def _merge(base: dict, over: dict) -> dict:
    """over の値で base を上書き。辞書は再帰的に重ねる。
    キー順は「over のキー（その順）→ base の残り」。theme_keywords は上から順に判定するので、
    個人用に書いたテーマが先に判定される（公開側の順序に埋もれない）。"""
    out = {}
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    for k, v in base.items():
        out.setdefault(k, v)
    return out


def load_config(path: str | None = None) -> dict:
    """config.json を読み、config.local.json があれば重ねる（個人用の上書き）。"""
    path = path or os.path.join(HERE, "config.json")
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    lp = paths.local_variant(path)
    if os.path.exists(lp):
        with open(lp, encoding="utf-8") as f:
            cfg = _merge(cfg, json.load(f))
    return cfg


def default_target() -> str:
    return os.path.join(os.path.expanduser("~"), "Downloads")


# ---------- キャッシュ ----------
def _safe(s: str) -> str:
    return re.sub(r"[^\w.-]+", "_", s)


def prompt_version(cfg: dict) -> str:
    """プロンプト・few-shot・テーマ一覧が変わったら別のキャッシュを使う（古い回答を使い回さない）。"""
    h = hashlib.sha1()
    for p in (paths.resolve("prompts", "system.md"), paths.resolve("prompts", "fewshot.jsonl")):
        with open(p, "rb") as f:
            h.update(f.read())
    h.update(json.dumps([cfg["themes"], cfg["llm"]], ensure_ascii=False).encode())
    return h.hexdigest()[:8]


def cache_path(cfg: dict, out_dir: str, model: str) -> str:
    return os.path.join(out_dir, f"cache_{_safe(model)}_{prompt_version(cfg)}.jsonl")


class Cache:
    def __init__(self, path):
        self.path, self.d = path, {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        self.d[r["key"]] = r["out"]
                    except Exception:
                        pass

    def get(self, k):
        return self.d.get(k)

    def put(self, k, out):
        self.d[k] = out
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": k, "out": out}, ensure_ascii=False) + "\n")


# ---------- 部品 ----------
def snippets_for(cfg, root, items) -> dict:
    sn = {}
    for it in items:
        if it.depth == 0 and (it.cat in ("pdf", "office", "text") or it.ext == ".zip"):
            sn[it.rel] = extract.text_of(os.path.join(root, it.rel), it.ext, cfg["llm"]["text_chars"])
    return sn


def ask(client, cache, cfg, root, it, text, use_images):
    """1件をLLMに問い合わせる（キャッシュ付き）。エラー時は {"_error": ...}（キャッシュしない）。"""
    wants_img = it.cat == "image" or (it.ext == ".pdf" and len(text.strip()) < 20)
    if it.cat == "image" and not use_images:
        return None
    # Mock は即時に返るのでキャッシュしない（設定を変えたとき古い結果を読まないように）
    if isinstance(client, llm.Mock):
        return client.classify(it.name, it.date_str, it.cat, text, None)
    # 画像を見せたかどうかでキャッシュを分ける（--images なしの「中身なし」回答を使い回さない）
    key = f"{it.rel}|{it.size}|{int(it.mtime)}" + ("|img" if wants_img and use_images else "")
    hit = cache.get(key)
    if hit is not None:
        return hit
    img = None
    if it.cat == "image":
        img = extract.image_b64(os.path.join(root, it.rel), cfg["llm"]["image_px"])
    elif wants_img and use_images:
        img = extract.pdf_page_png_b64(os.path.join(root, it.rel), cfg["llm"]["image_px"])
    try:
        out = client.classify(it.name, it.date_str, it.cat, text, img)
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}", "_json_ok": False, "_sec": 0}
    cache.put(key, out)
    return out


# ---------- 計画 ----------
def plan_items(root, model=None, *, cfg=None, out_dir=None, images=False, limit=0,
               prepared=None, progress=_noop):
    """走査→ルール→LLM→確定。(items, extra, meta) を返す。レポート作成など内部用。
    prepared=(items, dirs, snippets) を渡すと走査と本文取り出しを省く（compare 用）。"""
    cfg = cfg or load_config()
    model = model or cfg["models"][0]
    out_dir = out_dir or os.path.join(HERE, "out")
    os.makedirs(out_dir, exist_ok=True)
    root = os.path.abspath(root)
    t0 = time.time()
    if prepared is None:
        progress(f"[1/4] 走査中: {root}")
        items, dirs = rules.scan(root, exclude=[HERE] + _own_dirs(cfg, root))
        progress(f"      {len(items)} ファイル")
        progress("[2/4] 本文の取り出し")
        sn = snippets_for(cfg, root, items)
    else:
        items, dirs, sn = prepared
    items = copy.deepcopy(items)
    extra = rules.apply_rules(cfg, root, items, dirs, sn)
    targets = [i for i in items if i.needs_llm and (images or i.cat != "image")]
    if limit:
        targets = targets[:limit]
    progress(f"[3/4] LLM({model}) に問い合わせ: {len(targets)} 件")
    client = llm.make_client(cfg, model)
    cache = Cache(cache_path(cfg, out_dir, model))
    llm_errors = 0
    for k, it in enumerate(targets, 1):
        out = ask(client, cache, cfg, root, it, sn.get(it.rel, ""), images)
        if out and not out.get("_error"):
            it.llm = out
        elif out:
            llm_errors += 1
            it.reasons.append("LLMエラー: " + out["_error"][:80])
        if k % 10 == 0 or k == len(targets):
            progress(f"      {k}/{len(targets)}")
    rules.finalize(items)
    meta = {"root": root, "model": model, "prompt_version": prompt_version(cfg),
            "images": bool(images), "limit": limit, "seconds": round(time.time() - t0, 1),
            "llm_targets": len(targets), "llm_errors": llm_errors}
    return items, extra, meta


def dest_dir(it) -> str:
    """提案フォルダ（対象フォルダからの相対、区切りは /）。削除候補は空。"""
    if it.verdict == "削除候補":
        return ""
    return f"{it.year}/{it.theme}" if it.depth == 0 else f"{it.year}/{it.theme}/{it.top}"


def to_plan(items, extra, meta) -> dict:
    """items を言語非依存の計画JSON（dict）にする。形は schema/plan.schema.json。"""
    entries = []
    for it in sorted(items, key=lambda x: x.rel):
        entries.append({
            "path": it.rel.replace("\\", "/"),
            "type": "file",
            "category": it.cat,
            "size": it.size,
            "modified": it.date_str,
            "sha256": it.sha256 or None,
            "action": ACTION[it.verdict],
            "theme": it.theme,
            "year": it.year,
            "dest_dir": dest_dir(it).replace("\\", "/"),
            "new_name": it.new_name or None,
            "name_source": SOURCE.get(it.name_source),
            "sensitive": it.theme == "機密・認証情報" or bool((it.llm or {}).get("is_sensitive")),
            "reasons": [r for r in it.reasons if r],
        })
    for verdict, d, why in extra:
        entries.append({
            "path": d.replace("\\", "/"), "type": "folder", "category": "folder", "size": 0,
            "modified": None, "sha256": None, "action": ACTION[verdict], "theme": "", "year": "",
            "dest_dir": "", "new_name": None, "name_source": None, "sensitive": False, "reasons": [why],
        })
    count = lambda a: sum(1 for e in entries if e["action"] == a)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        **meta,
        "summary": {"total": len(entries), "keep": count("keep"), "delete_candidate": count("delete_candidate"),
                    "review": count("review"), "renamed": sum(1 for e in entries if e["new_name"]),
                    "sensitive": sum(1 for e in entries if e["sensitive"])},
        "entries": entries,
    }


def plan(root=None, model=None, *, cfg=None, out_dir=None, images=False, limit=0, progress=_noop) -> dict:
    """対象フォルダの整理計画（dict）を返す。何も変更しない。"""
    items, extra, meta = plan_items(root or default_target(), model, cfg=cfg, out_dir=out_dir,
                                    images=images, limit=limit, progress=progress)
    return to_plan(items, extra, meta)


def save_plan(plan_dict: dict, path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan_dict, f, ensure_ascii=False, indent=1)
    return path


def _own_dirs(cfg: dict, root: str) -> list[str]:
    """整理済み・隔離フォルダは再整理しない（走査から除外）。"""
    a = cfg.get("apply", {})
    return [os.path.join(root, a.get("organized_dir", "_整理済み")),
            os.path.join(root, a.get("quarantine_dir", "_to_delete"))]


# ---------- apply / undo ----------
def _unique(path: str) -> str:
    """既存ファイルを上書きしないよう、重なれば _2, _3 … を付ける。"""
    if not os.path.lexists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.lexists(f"{stem}_{n}{ext}"):
        n += 1
    return f"{stem}_{n}{ext}"


def _inside(root: str, p: str) -> bool:
    root, p = os.path.normcase(os.path.abspath(root)), os.path.normcase(os.path.abspath(p))
    return p == root or p.startswith(root + os.sep)


def plan_moves(plan_dict: dict, cfg: dict | None = None, now: float | None = None) -> tuple[list[dict], list[dict]]:
    """計画から実際に動かす一覧 (moves, skipped) を作る。ファイルには触れない。
    移動先: <root>/_整理済み/<dest_dir>/<名前>、削除候補: <root>/_to_delete/<元の相対パス>。"""
    cfg = cfg or load_config()
    A = cfg.get("apply", {})
    org, quar = A.get("organized_dir", "_整理済み"), A.get("quarantine_dir", "_to_delete")
    min_age = A.get("min_age_days", 7)
    root = plan_dict["root"]
    now = now or time.time()
    moves, skipped = [], []
    taken: set[str] = set()                       # この実行内での移動先の重なり防止

    def skip(e, why):
        skipped.append({"path": e["path"], "reason": why})

    for e in plan_dict["entries"]:
        if e["type"] != "file":
            continue
        if e["action"] == "review":
            skip(e, "要確認のため動かさない"); continue
        if e["sensitive"]:
            skip(e, "機密の可能性：自動では動かさない（安全な場所へ手で移す）"); continue
        src = os.path.normpath(os.path.join(root, e["path"]))
        if not _inside(root, src):
            skip(e, "対象フォルダの外を指しているため無視"); continue
        try:
            st = os.stat(src)
        except OSError:
            skip(e, "ファイルが見つからない"); continue
        if st.st_size != e["size"] or datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d") != e["modified"]:
            skip(e, "計画の作成後に変更されている（計画を作り直す）"); continue
        if (now - st.st_mtime) / 86400 < min_age:
            skip(e, f"更新から{min_age}日未満（作業中の可能性）"); continue
        if e["action"] == "delete_candidate":
            dst = os.path.join(root, quar, e["path"])
            kind = "quarantine"
        else:
            parts = e["path"].split("/")
            name = e["new_name"] or parts[-1]
            if name in ("", ".", "..") or "/" in name or "\\" in name or ":" in name:
                skip(e, "提案ファイル名に使えない文字（パス区切りなど）が含まれている"); continue
            sub = parts[1:-1] if len(parts) > 1 else []          # 最上位フォルダの中の構造は保つ
            dst = os.path.join(root, org, *e["dest_dir"].split("/"), *sub, name)
            kind = "organize"
        dst = os.path.normpath(dst)
        # 移動先は必ず「整理済み」または「隔離」フォルダの中（計画JSONが外部ツール製でも範囲を越えさせない）
        box = os.path.join(root, quar if kind == "quarantine" else org)
        if not _inside(box, dst):
            skip(e, "移動先が整理済み／隔離フォルダの外になるため無視"); continue
        base, n = dst, 2
        while os.path.normcase(dst) in taken or os.path.lexists(dst):
            stem, ext = os.path.splitext(base)
            dst = f"{stem}_{n}{ext}"; n += 1
        taken.add(os.path.normcase(dst))
        moves.append({"kind": kind, "src": src, "dst": dst, "size": st.st_size})
    return moves, skipped


def _file_sha(path: str) -> str:
    return rules.sha256(path)


def apply_plan(plan_dict: dict, *, execute: bool = False, cfg: dict | None = None,
               log_dir: str | None = None, progress=_noop) -> dict:
    """計画を実行する。execute=False（既定）は一覧を作るだけで何も動かさない。
    execute=True のとき、移動ごとにハッシュを確認し、ログCSV（元パス・新パス・SHA-256）を書く。
    完全削除はしない。結果 {"moved": n, "failed": n, "skipped": [...], "log": path|None, "moves": [...]}。"""
    cfg = cfg or load_config()
    moves, skipped = plan_moves(plan_dict, cfg)
    res = {"executed": execute, "moved": 0, "failed": 0, "skipped": skipped, "log": None, "moves": moves}
    if not execute:
        return res
    import csv, shutil
    log_dir = log_dir or os.path.join(HERE, "out")
    os.makedirs(log_dir, exist_ok=True)
    res["log"] = os.path.join(log_dir, f"apply_log_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.csv")
    with open(res["log"], "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["kind", "src", "dst", "size", "sha256", "status"])
        for k, m in enumerate(moves, 1):
            status, sha = "ok", ""
            try:
                sha = _file_sha(m["src"])
                os.makedirs(os.path.dirname(m["dst"]), exist_ok=True)
                dst = _unique(m["dst"])               # 実行直前にもう一度、上書きを避ける
                m["dst"] = dst
                shutil.move(m["src"], dst)
                if os.path.getsize(dst) != m["size"] or _file_sha(dst) != sha:
                    status = "VERIFY_FAILED"          # 戻さず記録だけ残す（undo では戻せる）
                    res["failed"] += 1
                else:
                    res["moved"] += 1
            except Exception as ex:
                status = f"error: {type(ex).__name__}: {ex}"
                res["failed"] += 1
            w.writerow([m["kind"], m["src"], m["dst"], m["size"], sha, status])
            f.flush()
            if k % 20 == 0 or k == len(moves):
                progress(f"      {k}/{len(moves)}")
    return res


def undo(log_path: str, *, progress=_noop) -> dict:
    """apply のログCSVを元に、移動を逆に戻す。元の場所にすでに別ファイルがあれば戻さず報告する。"""
    import csv, shutil
    done, skipped = 0, []
    with open(log_path, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["status"] in ("ok", "VERIFY_FAILED")]
    for r in reversed(rows):
        src, dst = r["src"], r["dst"]
        if not os.path.exists(dst):
            skipped.append({"path": dst, "reason": "移動先に見つからない"}); continue
        if os.path.lexists(src):
            skipped.append({"path": src, "reason": "元の場所に別のファイルがある"}); continue
        if r["sha256"] and _file_sha(dst) != r["sha256"]:
            skipped.append({"path": dst, "reason": "移動後に内容が変わっている"}); continue
        os.makedirs(os.path.dirname(src), exist_ok=True)
        shutil.move(dst, src)
        done += 1
    progress(f"      {done}/{len(rows)} 件を元に戻した")
    return {"restored": done, "skipped": skipped}


def load_plan(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        p = json.load(f)
    if p.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"未対応の計画バージョン: {p.get('schema_version')}")
    if not isinstance(p.get("root"), str) or not isinstance(p.get("entries"), list):
        raise ValueError("root（文字列）と entries（配列）が必要")
    return p
