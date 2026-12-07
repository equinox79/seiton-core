"""訂正から学ぶ（#19）。計画への人の訂正を記録し、そこから「候補」を作る。設定を黙って書き換えない。

流れ（計画 → 確認 → 適用 を、学習にも当てはめる）:
  1. 記録   `api.record_correction(plan, path, {"theme": ...})` / `seiton learn --record PLAN --path P --theme T`
             … learn/corrections.local.jsonl に「元のファイルの特徴 → 訂正後の判定」を1行ずつ足す
  2. 候補   `seiton learn` … 訂正からキーワードと few-shot の候補を作り、learn/candidates.local.jsonl に書く（confirmed: false）
             キーワードの候補は、正解データ（gold）でルールだけの判定を比べ、正解が減るもの（broken > 0）を印す
  3. 確定   人が candidates を見て、正しいものを "confirmed": true にする
  4. 取り込み `seiton learn --adopt` … confirmed のものだけを書く:
             キーワード → config.local.json の theme_keywords_extra（テーマの順＝優先順位は変えずに語を足す）
             few-shot  → prompts/fewshot.local.jsonl（無ければ同梱のものを写してから足す。プロンプトの版が変わり、キャッシュも切り替わる）
             正解データにあるファイルは few-shot に入れない（採点が甘くなる）。正解が減るキーワードは入れない。

置き場所は個人用（`*.local.*`。git にも配布物にも入らない）。SEITON_HOME があればその中だけを読み書きする。
機密（計画の sensitive、または訂正後のテーマが機密）は、本文を記録せず few-shot の候補にもしない。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import unicodedata

from . import extract, paths, rules
from .messages import tr

SCHEMA_VERSION = 1
FIELDS = ("theme", "title", "doc_date", "kind")
_DATED = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)$")


# ---------- 置き場所 ----------
def _base() -> str:
    return os.environ.get("SEITON_HOME") or paths.local_bases()[0]


def corrections_path() -> str:
    return paths.local_variant(os.path.join(_base(), "learn", "corrections.jsonl"))


def candidates_path() -> str:
    return paths.local_variant(os.path.join(_base(), "learn", "candidates.jsonl"))


def _local(*rel) -> str:
    """書き込み先の個人用ファイル。SEITON_HOME があればその中だけ、無ければ既存のものか、最初の置き場所。"""
    if not os.environ.get("SEITON_HOME"):
        found = paths.local_file(*rel)
        if found:
            return found
    return paths.local_variant(os.path.join(_base(), *rel))


def _read(path) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip() and not l.lstrip().startswith("//")]


def _write(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


# ---------- 1. 記録 ----------
def _before(entry: dict) -> dict:
    """計画の行から、訂正前の判定（テーマ・提案名を日付と題に分けたもの）。"""
    stem = os.path.splitext(entry.get("new_name") or "")[0]
    m = _DATED.match(stem)
    return {"theme": entry.get("theme", ""), "title": m.group(2) if m else stem,
            "doc_date": m.group(1) if m else "", "new_name": entry.get("new_name"),
            "name_source": entry.get("name_source")}


def correction(plan: dict, path: str, after: dict, *, cfg: dict) -> dict:
    """計画の1行への訂正を、記録の形（schema_version 1）にする。after は theme / title / doc_date / kind のうち直したもの。"""
    entry = next((e for e in plan.get("entries", []) if _nfc(e["path"]) == _nfc(path.replace("\\", "/"))), None)
    if entry is None or entry.get("type") != "file":
        raise ValueError(tr("learn.no_entry", path=path))
    after = {k: str(v).strip() for k, v in after.items() if k in FIELDS and v is not None}
    if not after:
        raise ValueError(tr("learn.nothing", fields=", ".join(FIELDS)))
    if "theme" in after and after["theme"] not in cfg["themes"]:
        raise ValueError(tr("learn.theme_unknown", theme=after["theme"]))
    if after.get("doc_date") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", after["doc_date"]):
        raise ValueError(tr("learn.bad_date", date=after["doc_date"]))
    sensitive = bool(entry.get("sensitive")) or after.get("theme") == rules.roles(cfg)["sensitive"]
    text = ""
    root = plan.get("root")
    if not sensitive and root and os.path.isfile(os.path.join(root, entry["path"])):
        ext = os.path.splitext(entry["path"])[1].lower()
        if entry.get("category") in ("pdf", "office", "text") or ext == ".zip":
            text = extract.read(os.path.join(root, entry["path"]), ext, cfg["llm"]["text_chars"])[0]
    return {"schema_version": SCHEMA_VERSION, "at": datetime.datetime.now().isoformat(timespec="seconds"),
            "root": root, "path": entry["path"], "name": os.path.basename(entry["path"]),
            "category": entry.get("category"), "modified": entry.get("modified"), "sensitive": sensitive,
            "text": text, "before": _before(entry), "after": after}


def record(c: dict) -> str:
    """訂正を記録に足す。同じファイル（root と path）の前の訂正は、新しいもので置き換える。記録のパスを返す。"""
    key = (c.get("root"), _nfc(c["path"]))
    rows = [r for r in _read(corrections_path()) if (r.get("root"), _nfc(r["path"])) != key]
    _write(corrections_path(), rows + [c])
    return corrections_path()


# ---------- 2. 候補 ----------
def _gold_rows(cfg) -> list[dict]:
    return _read(paths.resolve("eval", "gold.jsonl", lang=cfg.get("language")))


def _fewshot_names(cfg) -> set[str]:
    return {_nfc(r.get("name", "")) for r in _read(paths.resolve("prompts", "fewshot.jsonl", lang=cfg.get("language")))}


def _with_extra(cfg: dict, theme: str, word: str) -> dict:
    tk = dict(cfg["theme_keywords"])
    tk[theme] = tk[theme] + "|" + re.escape(word)
    return {**cfg, "theme_keywords": tk}


def gold_check(cfg: dict, root: str, theme: str, word: str) -> dict:
    """ルールだけの判定（rules.keyword_theme）で、語を足す前と後を正解データと比べる。LLM は使わない。
    {"gold": 比べた件数, "fixed": 正解になった件数, "broken": 正解でなくなった件数}。"""
    after_cfg = _with_extra(cfg, theme, word)
    out = {"gold": 0, "fixed": 0, "broken": 0}
    for g in _gold_rows(cfg):
        rel = g["path"].replace("/", os.sep)
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            continue
        st = os.stat(p)
        name = os.path.basename(rel)
        ext = os.path.splitext(name)[1].lower()
        it = rules.Item(rel, name, ext, rules.EXT2CAT.get(ext, "other"), st.st_size, st.st_mtime,
                        rel.count(os.sep), rel.split(os.sep)[0])
        text = ""
        if it.depth == 0 and (it.cat in ("pdf", "office", "text") or ext == ".zip"):
            text = extract.read(p, ext, cfg["llm"]["text_chars"])[0]
        ok = [g["theme"]] + g.get("theme_alt", [])
        was, now = rules.keyword_theme(cfg, it, text) in ok, rules.keyword_theme(after_cfg, it, text) in ok
        out["gold"] += 1
        out["fixed"] += now and not was
        out["broken"] += was and not now
    return out


def suggest(cfg: dict, root: str | None = None) -> dict:
    """訂正から候補を作って candidates に書く。前の候補の confirmed は引き継ぐ。
    root（正解データのファイルがあるフォルダ）を渡すと、キーワードの候補を正解データで確かめる（gold_check）。"""
    from .rulecheck import name_words                 # 循環 import を避ける
    corrections = _read(corrections_path())
    old = {c["id"]: c for c in _read(candidates_path())}
    themes = cfg["theme_keywords"]
    meaningless = re.compile(cfg["meaningless_name_pattern"])
    sensitive = rules.roles(cfg)["sensitive"]

    # キーワード：テーマを直したファイルの名前の語。もう辞書に当たる語・意味のない語は除く。別のテーマにも出る語は除く。
    by_word: dict[str, dict[str, list[str]]] = {}
    for c in corrections:
        t = c["after"].get("theme")
        if not t or t == c["before"].get("theme") or t not in themes:
            continue
        for w in name_words(c["name"]):
            if meaningless.match(w) or any(re.search(p, w) for p in themes.values()):
                continue
            by_word.setdefault(w, {}).setdefault(t, []).append(c["path"])
    cands = []
    for w, per in sorted(by_word.items()):
        if len(per) != 1:
            continue                                     # 訂正どうしで行き先が食い違う語は候補にしない
        (t, rels), = per.items()
        cand = {"id": f"keyword:{t}:{w}", "type": "keyword", "theme": t, "keyword": w, "from": rels}
        if root:
            cand["check"] = gold_check(cfg, root, t, w)
        cands.append(cand)

    # few-shot：本文のある訂正を、問い合わせの例にする。正解データにあるファイル・機密・もう入っている例は除く。
    gold_names = {_nfc(os.path.basename(g["path"])) for g in _gold_rows(cfg)}
    have = _fewshot_names(cfg)
    rl = rules.roles(cfg)
    for c in corrections:
        if c.get("sensitive") or not c.get("text") or c["after"].get("theme") == sensitive:
            continue
        if _nfc(c["name"]) in gold_names or _nfc(c["name"]) in have:
            continue
        b, a = c["before"], c["after"]
        theme = a.get("theme") or b.get("theme")
        if theme not in cfg["themes"]:
            continue
        kind = a.get("kind") or (rl["photo_kind"] if c.get("category") in ("image", "raw") else (cfg.get("kinds") or [""])[0])
        cands.append({"id": f"fewshot:{_nfc(c['name'])}", "type": "fewshot", "from": [c["path"]],
                      "example": {"name": c["name"], "mtime": c.get("modified") or "", "cat": c.get("category") or "",
                                  "text": c["text"],
                                  "answer": {"theme": theme, "doc_date": a.get("doc_date", b.get("doc_date", "")),
                                             "title": a.get("title") or b.get("title") or "", "kind": kind,
                                             "is_sensitive": False, "confidence": 0.9}}})
    for c in cands:
        c["confirmed"] = bool(old.get(c["id"], {}).get("confirmed"))
    _write(candidates_path(), cands)
    return {"corrections": len(corrections), "keyword": sum(c["type"] == "keyword" for c in cands),
            "fewshot": sum(c["type"] == "fewshot" for c in cands), "path": candidates_path(), "candidates": cands}


# ---------- 4. 取り込み ----------
def adopt(cfg: dict) -> dict:
    """confirmed: true の候補だけを個人用の設定に書く。書かなかった候補は candidates に残る。"""
    cands = _read(candidates_path())
    gold_names = {_nfc(os.path.basename(g["path"])) for g in _gold_rows(cfg)}
    conf_path, shot_path = _local("config.json"), _local("prompts", "fewshot.jsonl")
    local = {}
    if os.path.exists(conf_path):
        with open(conf_path, encoding="utf-8") as f:
            local = json.load(f)
    extra = local.get("theme_keywords_extra") or {}
    shots = []
    rest, rejected = [], []
    kw = 0
    for c in cands:
        if c.get("confirmed") is not True:
            rest.append(c); continue
        if c["type"] == "keyword":
            if c["theme"] not in cfg["theme_keywords"]:
                rejected.append({"id": c["id"], "reason": tr("learn.theme_unknown", theme=c["theme"])})
                rest.append(c); continue
            if (c.get("check") or {}).get("broken"):
                rejected.append({"id": c["id"], "reason": tr("learn.breaks_gold", n=c["check"]["broken"])})
                rest.append(c); continue
            word = re.escape(c["keyword"])
            if word not in extra.get(c["theme"], []):
                extra.setdefault(c["theme"], []).append(word)
            kw += 1
        elif c["type"] == "fewshot":
            ex = c["example"]
            if _nfc(ex["name"]) in gold_names:
                rejected.append({"id": c["id"], "reason": tr("learn.in_gold")})
                rest.append(c); continue
            shots.append(ex)
        else:
            rest.append(c)
    if kw:
        local["theme_keywords_extra"] = extra
        os.makedirs(os.path.dirname(conf_path), exist_ok=True)
        with open(conf_path, "w", encoding="utf-8") as f:
            json.dump(local, f, ensure_ascii=False, indent=2)
            f.write("\n")
    if shots:
        if not os.path.exists(shot_path):              # 個人用はファイルごと差し替えになるので、同梱の例を写してから足す
            os.makedirs(os.path.dirname(shot_path), exist_ok=True)
            with open(paths.public("prompts", "fewshot.jsonl", lang=cfg.get("language")), encoding="utf-8") as src:
                base = src.read()
            with open(shot_path, "w", encoding="utf-8") as f:
                f.write(base if base.endswith("\n") or not base else base + "\n")
        with open(shot_path, "a", encoding="utf-8") as f:
            for ex in shots:
                f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    _write(candidates_path(), rest)
    return {"keyword": kw, "fewshot": len(shots), "rejected": rejected, "remaining": len(rest),
            "config": conf_path if kw else None, "fewshot_file": shot_path if shots else None}


def apply_extra(cfg: dict) -> dict:
    """theme_keywords_extra（テーマ → 足す語の正規表現の並び）を theme_keywords の各テーマの末尾に `|` でつなぐ。
    テーマの順（優先順位）は変えない。辞書に無いテーマの分は使わない。"""
    extra = cfg.get("theme_keywords_extra") or {}
    if not extra:
        return cfg
    tk = dict(cfg["theme_keywords"])
    for theme, words in extra.items():
        if theme in tk and words:
            tk[theme] = tk[theme] + "|" + "|".join(words)
    return {**cfg, "theme_keywords": tk}
