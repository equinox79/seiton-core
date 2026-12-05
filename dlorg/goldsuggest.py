"""評価セット（正解データ）の拡充を手伝う。正解そのものは人が決める。ここでは候補の用意と、確認済みの取り込みだけ。

流れ:
  1. `seiton gold-suggest`            … 正解データに無い画像・スキャンPDF・zip を種類ごとに均等に選び、
                                         ローカルのモデルの提案つきで eval/gold.candidates.local.jsonl に書く（confirmed: false）
  2. 人が candidates を開いて直し、正しいものを "confirmed": true にする
  3. `seiton gold-suggest --adopt`    … confirmed のものだけを gold.local.jsonl に追記し、candidates から外す

モデルの提案が、確認なしに正解へ混ざらないようにするのが目的。クラウドのモデルは使わない（個人のファイルを送らないため）。
"""
from __future__ import annotations
import json, os, unicodedata

from . import api, llm, paths, rules

KINDS = ("image", "scan", "archive")
KEEP = ("path", "theme", "theme_alt", "date", "date_alt", "title", "sensitive")      # 正解データに残す項目


def gold_path() -> str:
    """個人用の正解データ（読み書きする場所）。SEITON_HOME があればその中だけ（他の場所の実データを巻き込まない）。
    無ければ、あるものを探し、どこにも無ければ書き込み先になる場所（clone ならリポジトリ直下の eval/）。"""
    if os.environ.get("SEITON_HOME"):
        return paths.local_variant(os.path.join(os.environ["SEITON_HOME"], "eval", "gold.jsonl"))
    return paths.local_file("eval", "gold.jsonl") or paths.local_variant(os.path.join(paths.local_bases()[0], "eval", "gold.jsonl"))


def candidates_path() -> str:
    return paths.local_variant(os.path.join(os.path.dirname(gold_path()), "gold.candidates.jsonl"))


def _read(path) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def _write(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _nfc(s):
    return unicodedata.normalize("NFC", s)


def kind_of(it, text) -> str | None:
    """評価セットで足りない種類のどれか。画像／テキストの無い PDF（スキャン）／zip。"""
    if it.cat in ("image", "raw"):
        return "image"
    if it.ext == ".pdf" and len(text.strip()) < 20:
        return "scan"
    if it.ext == ".zip":
        return "archive"
    return None


def pick(candidates, n):
    """並びを保ったまま、均等に n 件を選ぶ（毎回同じ結果。先頭だけに偏らない）。"""
    if n <= 0 or not candidates:
        return []
    if len(candidates) <= n:
        return list(candidates)
    return [candidates[(i * len(candidates)) // n] for i in range(n)]


def counts(rows) -> dict:
    """正解データの種類別の件数（拡張子から。スキャンPDFは本文を読まないと分からないので pdf に含める）。"""
    c = {"image": 0, "archive": 0, "pdf": 0, "other": 0}
    for r in rows:
        ext = os.path.splitext(r["path"])[1].lower()
        c["image" if ext in rules.CATS["image"] | rules.CATS["raw"] else "archive" if ext == ".zip"
          else "pdf" if ext == ".pdf" else "other"] += 1
    return c


def suggest(cfg, root, model, *, kinds=KINDS, per_kind=10, out_dir=None, progress=lambda *a: None) -> dict:
    """候補を作って candidates に書く。{"written", "skipped", "by_kind", "path"} を返す。
    すでに正解データか candidates にあるファイル、機密の疑いのあるファイルは除く。"""
    client = llm.make_client(cfg, model)
    if getattr(client, "is_cloud", False):
        raise llm.ProviderError("gold-suggest はローカルのモデルだけで使えます（個人のファイルをクラウドへ送らないため）")
    out_dir = out_dir or paths.out_dir()
    items, dirs = rules.scan(root, exclude=paths.self_dirs() + api._own_dirs(cfg, root))
    sn = api.snippets_for(cfg, root, items)
    judged = items
    rules.apply_rules(cfg, root, judged, dirs, sn)
    known = {_nfc(r["path"]) for r in _read(gold_path()) + _read(candidates_path())}
    pool = {k: [] for k in KINDS}
    for it in sorted(judged, key=lambda i: i.rel):
        if it.depth != 0 or _nfc(it.rel) in known or it.theme == rules.roles(cfg)["sensitive"]:
            continue                                   # 本文の機密判定はモデルの結果で見る（下）
        k = kind_of(it, sn.get(it.rel, ""))
        if k in kinds:
            pool[k].append(it)
    cache = api.Cache(api.client_cache_path(cfg, out_dir, client, model))
    rows, skipped, by_kind = _read(candidates_path()), 0, {}
    for k in kinds:
        for it in pick(pool[k], per_kind):
            progress(f"  [{k}] {it.rel}")
            out = api.ask(client, cache, cfg, root, it, sn.get(it.rel, ""), True) or {}
            if out.get("_error") or out.get("_skipped") or not out:
                skipped += 1
                progress(f"      提案できず: {out.get('_error') or out.get('_skipped') or '画像を見ない設定'}")
                continue
            if out.get("is_sensitive"):                # 機密は正解データに入れない（評価セットを公開側へ流用する人もいる）
                skipped += 1
                progress("      機密の疑いがあるため候補から外した")
                continue
            rows.append({"path": it.rel,
                         "theme": out.get("theme", ""), "date": (out.get("doc_date") or "").strip(),
                         "title": out.get("title", ""), "sensitive": False,
                         "kind": k, "proposed_by": model, "confirmed": False})
            by_kind[k] = by_kind.get(k, 0) + 1
    _write(candidates_path(), rows)
    return {"written": sum(by_kind.values()), "skipped": skipped, "by_kind": by_kind, "path": candidates_path(),
            "available": {k: len(v) for k, v in pool.items()}}


def adopt(*, themes=None) -> dict:
    """confirmed: true の候補を gold.local.jsonl に追記し、candidates から外す。
    themes を渡すと、一覧にないテーマの候補は取り込まずに拒否する（綴りの間違いを正解にしない）。"""
    cands = _read(candidates_path())
    gold = _read(gold_path())
    have = {_nfc(g["path"]) for g in gold}
    taken, rest, rejected = [], [], []
    for c in cands:
        if c.get("confirmed") is not True:
            rest.append(c)
        elif themes is not None and c.get("theme") not in themes:
            rejected.append({"path": c["path"], "reason": f"テーマ「{c.get('theme')}」は config の themes にありません"})
            rest.append(c)
        elif _nfc(c["path"]) in have:
            continue                                   # 既に正解データにある。候補からは外す
        else:
            taken.append({k: c[k] for k in KEEP if k in c})
            have.add(_nfc(c["path"]))
    if taken:
        _write(gold_path(), gold + taken)
    _write(candidates_path(), rest)
    return {"adopted": len(taken), "remaining": len(rest), "rejected": rejected, "gold": gold_path()}
