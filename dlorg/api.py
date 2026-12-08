"""公開API。他のソフトからはこのモジュールだけを使う（CLI の organize.py も同じ関数を呼ぶだけ）。

    from dlorg import api
    plan = api.plan(r"C:\\Users\\me\\Downloads", model="qwen3.5:4b")   # 計画JSON（dict）
    api.save_plan(plan, "plan.json")

ファイルの移動・改名・削除は一切しない（計画を作るだけ）。計画の形は schema/plan.schema.json。
"""
from __future__ import annotations
import copy, datetime, functools, hashlib, json, os, re, time

from . import detect, extract, learn, llm, messages, paths, rules
from .messages import tr

HERE = paths.ROOT                  # clone 時のリポジトリ直下（互換用の別名）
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


# 言語別の設定で、重ねずに丸ごと置き換えるキー（日本語のキーワードが英語に混ざらないように）。それ以外の辞書は重ねる
REPLACED_BY_LOCALE = {"theme_keywords"}


def load_config(path: str | None = None) -> dict:
    """同梱の config.json を読み、config.local.json があれば重ねる（個人用の上書き。探す場所は paths.py）。
    path を渡したときは、その隣の `.local` 版だけを重ねる。"""
    with open(path or paths.public("config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    lp = paths.local_variant(path) if path else paths.local_file("config.json")
    local = {}
    if lp and os.path.exists(lp):
        with open(lp, encoding="utf-8") as f:
            local = json.load(f)
    # 言語（環境変数 SEITON_LANGUAGE > 個人用 config.local.json > 同梱）。ja 以外は、同梱の言語別設定をまず重ねる
    # （テーマ・役割名・種類名・保護するテーマなど。theme_keywords だけは丸ごと置き換える）。個人用の上書きはその上に重ねる
    lang = os.environ.get("SEITON_LANGUAGE") or local.get("language") or cfg.get("language", "ja")
    cfg["language"] = lang
    messages.set_language(lang)                      # CLI・API のメッセージの言語（messages.py）
    ld = paths.locale_dir(lang)
    if lang != "ja" and not ld:
        others = tr("cli.list_sep").join(sorted(d for d in os.listdir(os.path.join(paths.DATA, "locales")) if os.path.isdir(os.path.join(paths.DATA, "locales", d))))
        raise llm.ProviderError(tr("api.lang_missing", lang=lang, others=others))
    if ld and os.path.exists(os.path.join(ld, "config.json")):
        with open(os.path.join(ld, "config.json"), encoding="utf-8") as f:
            over = json.load(f)
        cfg = _merge({k: v for k, v in cfg.items() if k not in over or k not in REPLACED_BY_LOCALE}, over)
    # theme_keywords_extra（訂正から取り込んだ語など。#19）はテーマの順を変えずに各テーマの末尾へ足す
    return learn.apply_extra(_merge(cfg, local) if local else cfg)


def default_target() -> str:
    return os.path.join(os.path.expanduser("~"), "Downloads")


# ---------- 整理の対象（複数・対象ごとの設定） ----------
def _expand(p: str) -> str:
    """%VAR% や $VAR や ~ を展開して絶対パスにする（PowerShell は引数の %VAR% を展開しない。Windows 以外では os.path が %VAR% を
    展開しないので、ここで全OS共通にする。%USERPROFILE% は無ければホームフォルダ）。"""
    def var(m):
        v = os.environ.get(m.group(1))
        if v is None and m.group(1).upper() == "USERPROFILE":
            v = os.path.expanduser("~")
        return v if v is not None else m.group(0)
    p = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", var, p)
    return os.path.abspath(os.path.expandvars(os.path.expanduser(p)))


def target_options(cfg: dict, root: str, entry: dict | None = None) -> dict:
    """対象フォルダごとの扱い。{"profile", "keep_ext", "keep_folders"}。
    プロファイルは entry の "profile"、無ければフォルダ名が Desktop のとき desktop、それ以外は default。
    desktop は、ショートカット（.lnk .url）を動かさず、直下のフォルダには触らない。
    entry の "keep_ext" / "keep_folders" があればそれが優先。"""
    entry = entry or {}
    profiles = cfg.get("profiles") or {}
    base = os.path.basename(os.path.normpath(root)).lower()
    name = entry.get("profile") or ("desktop" if base == "desktop" else
                                    "documents" if base in ("documents", "my documents", "ドキュメント") else "default")
    if name not in profiles:
        raise llm.ProviderError(tr("api.profile_undefined", name=name, root=root))
    prof = profiles[name]
    return {"profile": name,
            "keep_ext": list(entry.get("keep_ext", prof.get("keep_ext", []))),
            "keep_folders": bool(entry.get("keep_folders", prof.get("keep_folders", False))),
            "exclude_folders": list(entry.get("exclude_folders", prof.get("exclude_folders", [])))}


def resolve_targets(cfg: dict, targets=None) -> list[dict]:
    """整理する対象の一覧 [{"path", "label", "options"}]。targets は文字列／{"path", "profile", ...} のリスト。
    省略すると config の "targets"、それも無ければダウンロード。同じフォルダは1つにまとめ、
    label（出力ファイル名に使う。フォルダ名。重なれば _2 を付ける）は一意にする。"""
    entries = targets or cfg.get("targets") or [default_target()]
    out, seen, labels = [], set(), set()
    for e in entries:
        e = {"path": e} if isinstance(e, str) else dict(e)
        path = _expand(e["path"])
        if os.path.normcase(path) in seen:
            continue
        seen.add(os.path.normcase(path))
        base = _safe(os.path.basename(path.rstrip("\\/")) or path.rstrip(":\\/") or "root")
        label, n = base, 2
        while label.lower() in labels:
            label, n = f"{base}_{n}", n + 1
        labels.add(label.lower())
        out.append({"path": path, "label": label, "options": target_options(cfg, path, e)})
    return out


# ---------- キャッシュ ----------
def _safe(s: str) -> str:
    return re.sub(r"[^\w.-]+", "_", s)


def prompt_version(cfg: dict, public: bool = False) -> str:
    """プロンプト・few-shot・テーマ一覧が変わったら別のキャッシュを使う（古い回答を使い回さない）。
    public=True は個人用（*.local.*）を見ない（クラウドLLMが実際に使うプロンプトに合わせる）。"""
    lang = cfg.get("language")
    pick = (lambda *r: paths.public(*r, lang=lang)) if public else (lambda *r: paths.resolve(*r, lang=lang))
    h = hashlib.sha1()
    for p in (pick("prompts", "system.md"), pick("prompts", "fewshot.jsonl")):
        with open(p, "rb") as f:
            h.update(f.read())
    h.update(json.dumps([cfg["themes"], cfg["llm"], cfg.get("kinds")], ensure_ascii=False).encode())
    if lang and lang != "ja":              # 問い合わせ文の枠組みもキャッシュの版に含める（ja は従来のまま＝既存のキャッシュを使い続ける）
        h.update(json.dumps({k: messages.tr_in(lang, k) for k in sorted(messages.EN) if k.startswith("prompt.")}).encode())
    rules = llm.user_rules(cfg, public)
    if rules:                              # 自然言語ルール（#19）。無ければ従来の版のまま
        h.update(json.dumps([messages.tr_in(lang, "llm.rules_heading"), rules], ensure_ascii=False).encode())
    return h.hexdigest()[:8]


def cache_path(cfg: dict, out_dir: str, label: str, public: bool = False) -> str:
    """label はモデル名（ollama）または client.label（プロバイダ名_モデル名）。"""
    return os.path.join(out_dir, f"cache_{_safe(label)}_{prompt_version(cfg, public)}.jsonl")


def client_cache_path(cfg: dict, out_dir: str, client, fallback: str) -> str:
    return cache_path(cfg, out_dir, getattr(client, "label", fallback), getattr(client, "public_prompts", False))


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
    """対象直下のファイルの本文（相対パス → 文字列）。読み取りの結果は it.content に残す（#27。計画の content）。"""
    sn = {}
    for it in items:
        if it.depth != 0:
            continue
        if it.cat in ("pdf", "office", "text") or it.ext == ".zip":
            sn[it.rel], it.content = extract.read(os.path.join(root, it.rel), it.ext, cfg["llm"]["text_chars"])
        else:
            it.content = {"status": extract.IMAGE if it.cat == "image" else extract.UNSUPPORTED}
    return sn


def wants_image(it, text) -> bool:
    return it.cat == "image" or (it.ext == ".pdf" and len(text.strip()) < 20)


# ---------- クラウドLLMの安全策 ----------
def cloud_guard(cfg, it, text) -> str | None:
    """クラウドへ送ってはいけない理由（送ってよければ None）。ルールだけで判定する（LLMは使わない）。
    名前・本文の機密判定（テーマ＝機密・認証情報、カード番号のLuhn、パスワード語）に当たるものは送らない。"""
    if it.theme == rules.roles(cfg)["sensitive"]:
        return tr("api.cloud_sensitive")
    if text and (re.search(cfg["sensitive_content_patterns"][1], text, re.I) or rules.has_card_number(text)):
        return tr("api.cloud_sensitive")
    return None


def cloud_stats(cfg, client, pairs, images) -> dict:
    """送る予定の件数。pairs=[(Item, 本文)]。ask() と同じ判定を使う（表示と実際がずれないように）。"""
    files = imgs = blocked = withheld = 0
    for it, text in pairs:
        if cloud_guard(cfg, it, text):
            blocked += 1
            continue
        if wants_image(it, text):
            if images and client.allow_images:
                imgs += 1
            elif it.cat == "image":
                withheld += 1
                continue
        files += 1
    return {"files": files, "images": imgs, "blocked_sensitive": blocked, "images_withheld": withheld}


def _consent_fingerprint(d: dict) -> str:
    keys = ("provider", "type", "host", "model", "allow_images", "text_chars", "prompts")
    return hashlib.sha1(json.dumps([d.get(k) for k in keys], ensure_ascii=False).encode()).hexdigest()[:16]


def format_disclosure(d: dict) -> str:
    """初回に表示する「何が送られるか」。"""
    lines = [
        tr("api.disc_title"),
        tr("api.disc_dest", provider=d["provider"], type=d["type"], host=d["host"], model=d["model"]),
        tr("api.disc_sends", text_chars=d["text_chars"]),
        tr("api.disc_prompt", prompts=d["prompts"]),
        tr("api.disc_images_yes") if d["allow_images"] else tr("api.disc_images_no"),
        tr("api.disc_count", files=d["files"], images=d["images"], blocked=d["blocked_sensitive"]),
        tr("api.disc_key", env=d["api_key_env"] or tr("api.disc_none")),
        tr("api.disc_note"),
    ]
    return "\n".join(lines)


def authorize(client, cfg, out_dir, stats, confirm=None, progress=_noop) -> None:
    """クラウドのクライアントに送信を許可する。確認済みの記録（out/cloud_consent.json）が無ければ、
    送る内容を confirm(d) で確認する。送るものが無ければ何もしない。許可されなければ ConsentRequired。
    送信先・モデル・画像・文字数・プロンプトが変わったら、また確認する。"""
    if not getattr(client, "is_cloud", False) or stats["files"] == 0:
        return
    d = {**client.describe(), **stats}
    fp = _consent_fingerprint(d)
    path = os.path.join(out_dir, "cloud_consent.json")
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    if rec.get(client.name, {}).get("fingerprint") == fp:
        progress(tr("api.consented", provider=d["provider"], host=d["host"], files=d["files"], blocked=d["blocked_sensitive"]))
        client.consented = True
        return
    if confirm is None or not confirm(d):
        raise llm.ConsentRequired(tr("api.consent_required", provider=d["provider"], host=d["host"]))
    os.makedirs(out_dir, exist_ok=True)
    rec[client.name] = {"fingerprint": fp, "at": datetime.datetime.now().isoformat(timespec="seconds")}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    client.consented = True


def ask(client, cache, cfg, root, it, text, use_images, offline=False):
    """1件をLLMに問い合わせる（キャッシュ付き）。エラー時は {"_error": ...}（キャッシュしない）。
    クラウドで送らない理由があれば {"_skipped": 理由}（ここが唯一の出口なので plan / compare 共通で守られる）。
    offline=True（LLM に接続できない、#34）はキャッシュにあるものだけ返し、無ければ {"_offline": True}。"""
    cloud = getattr(client, "is_cloud", False)
    if cloud:
        why = cloud_guard(cfg, it, text)
        if why:
            return {"_skipped": why}
        use_images = use_images and client.allow_images
    wants_img = wants_image(it, text)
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
    if offline:
        return {"_offline": True}
    img = None
    if it.cat == "image":
        img = extract.image_b64(os.path.join(root, it.rel), cfg["llm"]["image_px"])
    elif wants_img and use_images:
        img = extract.pdf_page_png_b64(os.path.join(root, it.rel), cfg["llm"]["image_px"])
    try:
        out = client.classify(it.name, it.date_str, it.cat, text, img)
    except llm.ConsentRequired:
        raise                                   # 確認なしの送信は「エラー扱いで続行」にしない
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}", "_json_ok": False, "_sec": 0}
    cache.put(key, out)
    return out


# ---------- 計画 ----------
def plan_items(root, model=None, *, cfg=None, out_dir=None, images=False, limit=0,
               prepared=None, progress=_noop, confirm=None, options=None, on_progress=None, cancel=None,
               require_llm=None):
    """走査→ルール→LLM→確定。(items, extra, meta) を返す。レポート作成など内部用。
    prepared=(items, dirs, snippets) を渡すと走査と本文取り出しを省く（compare 用）。
    options は target_options() の結果（省略すると対象のフォルダ名から決める）。
    model は "qwen3.5:4b"（ollama）/ "lmstudio/モデル" / "claude" など（llm.resolve）。
    クラウドのプロバイダは confirm(disclosure)->bool で「何が送られるか」の確認を取る（記録済みなら不要）。
    on_progress(done, total, current): LLM に1件問い合わせるごとに呼ぶ（current = 対象からの相対パス）。
    cancel: is_set() を持つもの（threading.Event など）。立てると、次の1件の前で止めて、そこまでの計画を返す
    （未判定のものは「要確認」にするので、apply は動かさない。同じ条件で作り直せば、キャッシュで続きから進む）。
    require_llm: 偽（既定は設定の llm.require、それも無ければ偽）なら、問い合わせの前に疎通を確かめ、
    LLM に接続できなければ問い合わせずにルールだけで判定する（キャッシュにある答えは使う。meta に
    llm_unavailable＝理由・llm_offline＝ルールだけで判定した件数。#34）。真なら確かめない（従来どおり、
    全件の失敗は llm_errors に残る）。クラウドは確かめない（送信先へアクセスしない）。"""
    steps = _plan_steps(root, model, cfg=cfg, out_dir=out_dir, images=images, limit=limit, prepared=prepared,
                        progress=progress, confirm=confirm, options=options, cancel=cancel, require_llm=require_llm)
    while True:
        try:
            ev = next(steps)
        except StopIteration as stop:
            return stop.value
        if on_progress:
            on_progress(ev["done"], ev["total"], ev["current"])


def llm_unavailable(client, cfg, require_llm=None) -> str:
    """問い合わせの前の疎通確認（#34）→ 使えない理由（使えるなら ""）。require_llm（既定は設定の llm.require）が
    真なら確かめない。クラウドと health を持たない判定器も確かめない（クラウドは送信先へアクセスしない）。"""
    if require_llm is None:
        require_llm = bool(cfg.get("llm", {}).get("require", False))
    if require_llm or getattr(client, "is_cloud", False) or not hasattr(client, "health"):
        return ""
    ok, why = client.health(cfg.get("schedule", {}).get("health_timeout_sec", 3))
    return "" if ok else (why or "?")


def _plan_steps(root, model, *, cfg, out_dir, images, limit, prepared, progress, confirm, options, cancel,
                require_llm=None):
    """plan_items の本体。LLM に1件問い合わせるごとに {"done", "total", "current"} を yield し、
    終わると (items, extra, meta) を return する（plan_items / plan_iter がこれを進める）。"""
    cfg = cfg or load_config()
    model = model or cfg["models"][0]
    out_dir = out_dir or paths.out_dir()
    os.makedirs(out_dir, exist_ok=True)
    root = os.path.abspath(root)
    t0 = time.time()
    options = options or target_options(cfg, root)
    client = llm.make_client(cfg, model)            # 設定の誤り（ProviderError）は走査の前に分かるように
    template = dest_template(cfg, options["profile"])
    if prepared is None:
        progress(tr("api.scanning", root=root))
        items, dirs = rules.scan(root, exclude=paths.self_dirs() + _own_dirs(cfg, root),
                                 keep_ext=options["keep_ext"], keep_folders=options["keep_folders"],
                                 exclude_folders=options.get("exclude_folders", []),
                                 detectors=detect.load(cfg))
        progress(tr("api.nfiles", n=len(items)))
        progress(tr("api.extracting"))
        sn = snippets_for(cfg, root, items)
    else:
        items, dirs, sn = prepared
    items = copy.deepcopy(items)
    extra = rules.apply_rules(cfg, root, items, dirs, sn)
    targets = [i for i in items if i.needs_llm and (images or i.cat != "image")]
    if limit:
        targets = targets[:limit]
    unavailable = llm_unavailable(client, cfg, require_llm) if targets else ""
    if unavailable:
        progress(tr("api.llm_offline", model=model, why=unavailable))
    else:
        progress(tr("api.querying", model=model, n=len(targets)))
    cloud = getattr(client, "is_cloud", False)
    if cloud:
        authorize(client, cfg, out_dir, cloud_stats(cfg, client, [(i, sn.get(i.rel, "")) for i in targets], images),
                  confirm, progress)
        if images and not client.allow_images:
            progress(tr("api.no_images"))
    cache = Cache(client_cache_path(cfg, out_dir, client, model))
    llm_errors = skipped = offline = done = 0
    cancelled = False
    for k, it in enumerate(targets, 1):
        if cancel is not None and cancel.is_set():
            cancelled = True
            progress(tr("api.cancelled", done=done, total=len(targets)))
            break
        out = ask(client, cache, cfg, root, it, sn.get(it.rel, ""), images, offline=bool(unavailable))
        done = k
        if out and out.get("_offline"):
            offline += 1
            it.reasons.append(tr("api.llm_offline_reason"))
        elif out and out.get("_skipped"):
            skipped += 1
            it.reasons.append(out["_skipped"])
        elif out and not out.get("_error"):
            it.llm = out
        elif out:
            llm_errors += 1
            it.reasons.append(tr("api.llm_error_reason", err=out["_error"][:80]))
        if k % 10 == 0 or k == len(targets):
            progress(f"      {k}/{len(targets)}")
        yield {"done": k, "total": len(targets), "current": it.rel.replace("\\", "/")}
    rules.finalize(items, cfg, sn)
    unfinished = targets[done:] if cancelled else []
    for it in unfinished:                              # 中断で未判定のもの：動かさない（apply は「要確認」を見送る）
        it.verdict = "要確認"
        it.reasons.append(tr("api.not_judged"))
    meta = {"root": root, "model": model, "provider": getattr(client, "name", "ollama"), "cloud": cloud,
            "profile": options["profile"], "language": cfg.get("language", "ja"), "roles": rules.roles(cfg),
            "prompt_version": prompt_version(cfg, getattr(client, "public_prompts", False)),
            "images": bool(images), "limit": limit, "seconds": round(time.time() - t0, 1),
            "llm_targets": done - skipped - offline, "llm_errors": llm_errors, "llm_skipped": skipped,
            "cancelled": cancelled, "llm_unfinished": len(unfinished)}
    if unavailable:                                    # LLM に接続できず、ルールだけで判定した（#34）
        meta["llm_unavailable"], meta["llm_offline"] = unavailable, offline
    if template != DEST_TEMPLATE:                      # 既定と違うときだけ計画に書く（どの形で dest_dir を作ったか）
        meta["dest_template"] = template
    return items, extra, meta


DEST_TEMPLATE = "{year}/{theme}"
_DEST_FIELDS = ("year", "theme", "category")


def dest_template(cfg: dict, profile: str) -> str:
    """移動先フォルダの形（整理済みフォルダの中、/ 区切り）。プロファイルの dest_template → apply.dest_template → 既定。
    使える置き換え：{year} {theme} {category}。".." や絶対パス、知らない {名前} は設定の誤り（ProviderError）。"""
    t = ((cfg.get("profiles") or {}).get(profile, {}).get("dest_template")
         or (cfg.get("apply") or {}).get("dest_template") or DEST_TEMPLATE)
    names = re.findall(r"\{([^{}]*)\}", t) if isinstance(t, str) else None
    parts = t.split("/") if isinstance(t, str) else []
    if (names is None or not t.strip("/") or any(n not in _DEST_FIELDS for n in names) or "\\" in t or ":" in t
            or t.startswith("/") or any(p in (".", "..") for p in parts) or re.sub(r"\{[^{}]*\}", "", t).count("{")
            or re.sub(r"\{[^{}]*\}", "", t).count("}")):
        raise llm.ProviderError(tr("api.dest_template_bad", template=t, fields=" ".join("{%s}" % f for f in _DEST_FIELDS)))
    return t


def dest_dir(it, template: str = DEST_TEMPLATE) -> str:
    """提案フォルダ（対象フォルダからの相対、区切りは /）。削除候補は空。対象の下のフォルダの中のものは、その最上位フォルダ名を足す。"""
    if it.verdict == "削除候補":
        return ""
    vals = {"year": it.year, "theme": it.theme, "category": it.cat}
    base = re.sub(r"\{(year|theme|category)\}", lambda m: str(vals[m.group(1)]).replace("/", "_").replace("\\", "_"), template)
    return base if it.depth == 0 else f"{base}/{it.top}"


def to_plan(items, extra, meta) -> dict:
    """items を言語非依存の計画JSON（dict）にする。形は schema/plan.schema.json。"""
    entries = []
    for it in sorted(items, key=lambda x: x.rel):
        entries.append(e := {
            "path": it.rel.replace("\\", "/"),
            "type": "file",
            "category": it.cat,
            "size": it.size,
            "modified": it.date_str,
            "sha256": it.sha256 or None,
            "action": ACTION[it.verdict],
            "theme": it.theme,
            "year": it.year,
            "dest_dir": dest_dir(it, meta.get("dest_template") or DEST_TEMPLATE).replace("\\", "/"),
            "new_name": it.new_name or None,
            "name_source": SOURCE.get(it.name_source),
            "sensitive": it.theme == rules.roles({"roles": meta.get("roles")})["sensitive"] or bool((it.llm or {}).get("is_sensitive")),
            "reasons": [r for r in it.reasons if r],
        })
        if it.content:                                  # 対象直下のファイルだけ（#27。中身を読めたか。任意項目）
            e["content"] = it.content
        if it.evidence:                                 # LLM の提案名だけ（#25。照合の結果。任意項目）
            e["evidence"] = it.evidence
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


def plan(root=None, model=None, *, cfg=None, out_dir=None, images=False, limit=0, progress=_noop,
         confirm=None, on_progress=None, cancel=None) -> dict:
    """対象フォルダの整理計画（dict）を返す。何も変更しない。
    クラウドのプロバイダでは confirm(disclosure)->bool が必要（確認済みの記録があれば不要）。
    on_progress(done, total, current) と cancel（threading.Event など）は plan_items を参照。
    中断した計画は meta の cancelled が true になり、未判定の分（llm_unfinished 件）は「要確認」になる。"""
    items, extra, meta = plan_items(root or default_target(), model, cfg=cfg, out_dir=out_dir,
                                    images=images, limit=limit, progress=progress, confirm=confirm,
                                    on_progress=on_progress, cancel=cancel)
    return to_plan(items, extra, meta)


MAX_FILES = 50


def plan_files(root, files, model=None, *, cfg=None, out_dir=None, images=False, progress=_noop,
               confirm=None, on_progress=None, cancel=None) -> dict:
    """選んだファイル（数件）だけの計画（dict）。フォルダ全体の走査を省く（ファイラーで選んだ数件・プレビューの1件など, #24）。
    files は root からの相対パス（/ 区切り）か、root の中の絶対パス。root の外・存在しない・フォルダ・重複は ValueError。
    フォルダ全体を見ないので、選んだもの同士の重複しか分からず、「旧版のインストーラ」のような兄弟との比較も、選んだ中だけで行う。
    LLM への問い合わせは plan と同じ出口（ask）を通る＝機密・クラウドの安全策も同じ。計画の files に、選んだパスが入る。"""
    cfg = cfg or load_config()
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise ValueError(tr("api.files_no_root", root=root))
    if not isinstance(files, (list, tuple)) or not files or not all(isinstance(f, str) and f for f in files):
        raise ValueError(tr("api.files_type"))
    if len(files) > MAX_FILES:
        raise ValueError(tr("api.files_many", max=MAX_FILES))
    rels = []
    for f in files:
        p = os.path.normpath(f if os.path.isabs(f) else os.path.join(root, *f.replace("\\", "/").split("/")))
        if not _inside(root, p) or os.path.normcase(p) == os.path.normcase(root):
            raise ValueError(tr("api.files_outside", path=f))
        if not os.path.isfile(p):
            raise ValueError(tr("api.files_missing", path=f))
        rel = os.path.relpath(p, root)
        if rel in rels:
            raise ValueError(tr("api.files_dup", path=f))
        rels.append(rel)
    items = rules.scan_files(root, rels, detectors=detect.load(cfg))
    sn = snippets_for(cfg, root, items)
    plan_dict = to_plan(*plan_items(root, model, cfg=cfg, out_dir=out_dir, images=images, prepared=(items, {}, sn),
                                    progress=progress, confirm=confirm, on_progress=on_progress, cancel=cancel))
    plan_dict["files"] = sorted(r.replace(os.sep, "/") for r in rels)
    return plan_dict


def plan_iter(root=None, model=None, *, cfg=None, out_dir=None, images=False, limit=0, progress=_noop,
              confirm=None, cancel=None):
    """plan のジェネレータ版。1件判定が終わるごとに {"event": "progress", "done", "total", "current"} を流し、
    最後に {"event": "done", "plan": 計画(dict)} を1つ流す。GUI が結果を順に描くときに使う。"""
    steps = _plan_steps(root or default_target(), model, cfg=cfg, out_dir=out_dir, images=images, limit=limit,
                        prepared=None, progress=progress, confirm=confirm, options=None, cancel=cancel)
    while True:
        try:
            ev = next(steps)
        except StopIteration as stop:
            items, extra, meta = stop.value
            yield {"event": "done", "plan": to_plan(items, extra, meta)}
            return
        yield {"event": "progress", **ev}


def save_plan(plan_dict: dict, path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan_dict, f, ensure_ascii=False, indent=1)
    return path


def _own_dirs(cfg: dict, root: str) -> list[str]:
    """整理済み・隔離フォルダは再整理しない（走査から除外）。"""
    a = cfg.get("apply", {})
    names = [a.get("organized_dir", "_整理済み"), a.get("quarantine_dir", "_to_delete")]
    for n in _locale_box_names():                      # language を切り替えても、別の言語で作られた整理済みフォルダを再整理しない
        if n not in names:
            names.append(n)
    return [os.path.join(root, n) for n in names]


@functools.lru_cache(maxsize=1)
def _locale_box_names() -> tuple[str, ...]:
    """同梱のロケール（locales/*/config.json）が使う整理済み・隔離フォルダ名。"""
    out = ["_整理済み", "_to_delete"]                  # 既定（ja）の名前
    base = os.path.join(paths.DATA, "locales")
    for d in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        try:
            with open(os.path.join(base, d, "config.json"), encoding="utf-8") as f:
                a = json.load(f).get("apply", {})
        except (OSError, ValueError):
            continue
        out += [n for n in (a.get("organized_dir"), a.get("quarantine_dir")) if n and n not in out]
    return tuple(out)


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
            skip(e, tr("api.skip_review")); continue
        if e["sensitive"]:
            skip(e, tr("api.skip_sensitive")); continue
        src = os.path.normpath(os.path.join(root, e["path"]))
        if not _inside(root, src):
            skip(e, tr("api.skip_outside")); continue
        try:
            st = os.stat(src)
        except OSError:
            skip(e, tr("api.skip_missing")); continue
        if st.st_size != e["size"] or datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d") != e["modified"]:
            skip(e, tr("api.skip_changed")); continue
        if e.get("sha256"):                           # 指紋があるもの（重複判定で計算済み）は中身も照合。同じ日に同じ大きさで書き換えられた場合も見つける
            try:
                changed = _file_sha(src) != e["sha256"]
            except OSError:
                changed = True
            if changed:
                skip(e, tr("api.skip_changed")); continue
        if (now - st.st_mtime) / 86400 < min_age:
            skip(e, tr("api.skip_recent", days=min_age)); continue
        if e["action"] == "delete_candidate":
            dst = os.path.join(root, quar, e["path"])
            kind = "quarantine"
        else:
            parts = e["path"].split("/")
            name = e["new_name"] or parts[-1]
            if name in ("", ".", "..") or "/" in name or "\\" in name or ":" in name:
                skip(e, tr("api.skip_badname")); continue
            sub = parts[1:-1] if len(parts) > 1 else []          # 最上位フォルダの中の構造は保つ
            dst = os.path.join(root, org, *e["dest_dir"].split("/"), *sub, name)
            kind = "organize"
        dst = os.path.normpath(dst)
        # 移動先は必ず「整理済み」または「隔離」フォルダの中（計画JSONが外部ツール製でも範囲を越えさせない）
        box = os.path.join(root, quar if kind == "quarantine" else org)
        if not _inside(box, dst):
            skip(e, tr("api.skip_outbox")); continue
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
    log_dir = log_dir or paths.out_dir()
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
            skipped.append({"path": dst, "reason": tr("api.undo_gone")}); continue
        if os.path.lexists(src):
            skipped.append({"path": src, "reason": tr("api.undo_occupied")}); continue
        if r["sha256"] and _file_sha(dst) != r["sha256"]:
            skipped.append({"path": dst, "reason": tr("api.undo_changed")}); continue
        os.makedirs(os.path.dirname(src), exist_ok=True)
        shutil.move(dst, src)
        done += 1
    progress(tr("api.undone", done=done, total=len(rows)))
    return {"restored": done, "skipped": skipped}


# ---------- 訂正から学ぶ（#19） ----------
def record_correction(plan_dict: dict, path: str, after: dict, *, cfg: dict | None = None) -> dict:
    """計画の1行（path）への人の訂正を記録する（learn/corrections.local.jsonl）。設定は書き換えない。
    after は直した項目だけ：{"theme", "title", "doc_date"（YYYY-MM-DD）, "kind"}。テーマが一覧に無い・行が無いと ValueError。
    記録した内容を返す。候補づくりと取り込みは `seiton learn` / `learn.suggest()` / `learn.adopt()`（人が確認したものだけ）。"""
    cfg = cfg or load_config()
    c = learn.correction(plan_dict, path, after, cfg=cfg)
    learn.record(c)
    return c


def validate_plan(p) -> dict:
    """計画JSONの最低限の形を確かめる（ValueError）。apply の前に使う。"""
    if not isinstance(p, dict):
        raise ValueError(tr("api.plan_not_object"))
    if p.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(tr("api.plan_version", version=p.get("schema_version")))
    if not isinstance(p.get("root"), str) or not isinstance(p.get("entries"), list):
        raise ValueError(tr("api.plan_fields"))
    return p


def load_plan(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return validate_plan(json.load(f))
