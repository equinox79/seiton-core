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
from .messages import language, tr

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
        raise llm.ProviderError(tr("gs.cloud_refused"))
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
                progress(tr("gs.cannot_suggest", why=out.get("_error") or out.get("_skipped") or tr("gs.no_images")))
                continue
            if out.get("is_sensitive"):                # 機密は正解データに入れない（評価セットを公開側へ流用する人もいる）
                skipped += 1
                progress(tr("gs.sensitive_excluded"))
                continue
            rows.append({"path": it.rel,
                         "theme": out.get("theme", ""), "date": (out.get("doc_date") or "").strip(),
                         "title": out.get("title", ""), "sensitive": False,
                         "kind": k, "proposed_by": model, "confirmed": False})
            by_kind[k] = by_kind.get(k, 0) + 1
    _write(candidates_path(), rows)
    return {"written": sum(by_kind.values()), "skipped": skipped, "by_kind": by_kind, "path": candidates_path(),
            "available": {k: len(v) for k, v in pool.items()}}


REVIEW_JS = r"""
const ROWS = __ROWS__, THEMES = __THEMES__, L = __LABELS__;
const tb = document.getElementById("tb");
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c])); }
ROWS.forEach((r, i) => {
  const tr = document.createElement("tr");
  const themes = THEMES.includes(r.theme) ? THEMES : [r.theme].concat(THEMES);
  const prev = r.preview ? `<a href="${esc(r.url)}" target="_blank"><img src="${esc(r.url)}" loading="lazy"></a>` : "";
  tr.innerHTML = `<td class="n">${i + 1}</td>
    <td class="pv">${prev}<div class="k">${esc(r.kind)}</div></td>
    <td class="f"><a href="${esc(r.url)}" target="_blank">${esc(r.path)}</a></td>
    <td><select class="th">${themes.map(t => `<option${t === r.theme ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>
        <br><input class="dt" placeholder="${esc(L.date_ph)}" value="${esc(r.date || "")}" size="14">
        <br><input class="ti" value="${esc(r.title || "")}" size="36">
        <br><label><input type="checkbox" class="se"${r.sensitive ? " checked" : ""}> ${esc(L.sensitive)}</label></td>
    <td class="ok"><label><input type="checkbox" class="cf"${r.confirmed ? " checked" : ""}> ${esc(L.correct)}</label></td>`;
  tb.appendChild(tr);
});
function collect() {
  return ROWS.map((r, i) => {
    const tr = tb.children[i];
    return {path: r.path, theme: tr.querySelector(".th").value, date: tr.querySelector(".dt").value.trim(),
            title: tr.querySelector(".ti").value.trim(), sensitive: tr.querySelector(".se").checked,
            kind: r.kind, proposed_by: r.proposed_by, confirmed: tr.querySelector(".cf").checked};
  });
}
function count() { document.getElementById("cnt").textContent = L.count.replace("%N%", tb.querySelectorAll(".cf:checked").length).replace("%T%", ROWS.length); }
tb.addEventListener("change", count); count();
document.getElementById("dl").onclick = () => {
  const text = collect().map(o => JSON.stringify(o)).join("\n") + "\n";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], {type: "application/x-ndjson"}));
  a.download = "gold.candidates.reviewed.jsonl"; a.click();
};
"""

REVIEW_CSS = """body{font:14px/1.5 system-ui,"Yu Gothic UI",sans-serif;margin:0;background:#f6f7f9;color:#1d2433}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #d9dde5;padding:10px 20px;z-index:2}
h1{font-size:18px;margin:0 0 4px}main{padding:12px 20px}table{border-collapse:collapse;width:100%;background:#fff}
td{border:1px solid #e3e6ec;padding:6px 8px;vertical-align:top}.n{color:#5b6475;width:28px}.pv{width:150px}
.pv img{max-width:140px;max-height:110px;display:block}.k{color:#5b6475;font-size:12px}.f{word-break:break-all;max-width:260px}
.ok{white-space:nowrap}button{font-size:14px;padding:6px 14px}tr:has(.cf:checked){background:#eefbf1}"""


def write_review(cfg, root, path) -> int:
    """候補を確認するためのHTML（ブラウザの中だけで動く。何も外部へ送らない）を書く。件数を返す。
    画像はサムネイル、それ以外はファイルを開くリンク。直したものを JSONL でダウンロードし、`gold-suggest --adopt --from` で取り込む。"""
    import pathlib
    rows = []
    for c in _read(candidates_path()):
        p = os.path.join(root, c["path"])
        rows.append({**c, "url": pathlib.Path(p).as_uri(), "preview": c.get("kind") == "image" and os.path.exists(p)})
    data = lambda o: json.dumps(o, ensure_ascii=False).replace("</", "<\\/")
    labels = {"date_ph": tr("gr.date_ph"), "sensitive": tr("gr.sensitive"), "correct": tr("gr.correct"),
              "count": tr("gr.count", n="%N%", total="%T%")}
    js = REVIEW_JS.replace("__ROWS__", data(rows)).replace("__THEMES__", data(cfg["themes"])).replace("__LABELS__", data(labels))
    t = lambda k, **kw: tr(k, **kw)                               # gr.intro / gr.adopt_hint は、こちらで書いた HTML の断片
    page = f"""<!DOCTYPE html><html lang="{language()}"><head><meta charset="utf-8"><title>{t("gr.title")}</title>
<style>{REVIEW_CSS}</style></head><body><header><h1>{t("gr.h1", n=len(rows))}</h1>
<p>{t("gr.intro")}</p>
<button id="dl">{t("gr.download")}</button> <span id="cnt"></span>
<span class="k">{t("gr.adopt_hint")}</span></header>
<main><table><thead><tr><th></th><th>{t("gr.th_preview")}</th><th>{t("rp.th_file")}</th><th>{t("gr.th_fields")}</th><th>{t("gr.th_review")}</th></tr></thead><tbody id="tb"></tbody></table></main>
<script>{js}</script></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return len(rows)


def adopt(*, themes=None, from_path=None) -> dict:
    """confirmed: true の候補を gold.local.jsonl に追記し、candidates から外す。
    themes を渡すと、一覧にないテーマの候補は取り込まずに拒否する（綴りの間違いを正解にしない）。
    from_path（確認用ページからダウンロードした JSONL）を渡すと、それを候補として読む。取り込まなかった分は candidates に残る。"""
    cands = _read(from_path) if from_path else _read(candidates_path())
    if any(not isinstance(c, dict) or not isinstance(c.get("path"), str) for c in cands):
        raise ValueError(tr("gs.bad_candidate"))
    gold = _read(gold_path())
    have = {_nfc(g["path"]) for g in gold}
    taken, rest, rejected = [], [], []
    for c in cands:
        if c.get("confirmed") is not True:
            rest.append(c)
        elif themes is not None and c.get("theme") not in themes:
            rejected.append({"path": c["path"], "reason": tr("gs.theme_unknown", theme=c.get("theme"))})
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
