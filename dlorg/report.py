"""dry-run の結果を CSV と、ブラウザで開ける1枚のHTMLにする。"""
from __future__ import annotations
import csv, html, json, os

from .messages import language, tr

COLS = ["判定", "テーマ", "年", "現在のパス", "提案フォルダ", "提案ファイル名", "命名元", "理由", "種類", "サイズMB", "更新日"]
# 行のキー・判定の値は内部の名前（日本語のまま）。表に出す見出し・値だけを messages で言語に合わせる。
_COL_KEY = dict(zip(COLS, ("rp.c_verdict", "rp.c_theme", "rp.c_year", "rp.c_path", "rp.c_folder", "rp.c_name",
                           "rp.c_source", "rp.c_reason", "rp.c_kind", "rp.c_size", "rp.c_date")))
_VAL_KEY = {"削除候補": "rp.v_delete", "要確認": "rp.v_review", "残す": "rp.v_keep", "ルール": "rp.s_rule"}


def col_label(c):
    return tr(_COL_KEY[c])


def _labels():
    """HTML の JS へ渡す表示名。"""
    return {"cols": {c: col_label(c) for c in COLS}, "vals": {k: tr(v) for k, v in _VAL_KEY.items()},
            "renamed": tr("rp.renamed_opt"), "count": tr("rp.count", n="%N%"), "lang": language()}

CSS = """
body{font-family:"Yu Gothic UI","Meiryo",system-ui,sans-serif;margin:0;background:#f6f7f9;color:#1d2330;font-size:14px}
header{background:#1d2330;color:#fff;padding:16px 24px}header h1{margin:0;font-size:20px}header p{margin:4px 0 0;opacity:.8}
main{padding:16px 24px}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:16px}
.card{background:#fff;border-radius:8px;padding:12px 16px;min-width:150px;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.card b{display:block;font-size:22px}.card span{color:#5b6475;font-size:12px}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0}
select,input{padding:6px 8px;border:1px solid #c9ced8;border-radius:6px;font:inherit}
table{border-collapse:collapse;width:100%;background:#fff;border-radius:8px;overflow:hidden}
th,td{padding:6px 8px;border-bottom:1px solid #eceef2;text-align:left;vertical-align:top}
th{background:#eef0f4;position:sticky;top:0;cursor:pointer;white-space:nowrap}
td.path{word-break:break-all;max-width:360px}td.new{color:#0b6b3a;word-break:break-all;max-width:320px}
.v-削除候補{color:#b42318;font-weight:600}.v-要確認{color:#b54708;font-weight:600}.v-残す{color:#344054}
.tag{display:inline-block;padding:1px 6px;border-radius:10px;background:#eef0f4;font-size:12px}
.good{color:#0b6b3a}.bad{color:#b42318}.num{text-align:right;font-variant-numeric:tabular-nums}
details{background:#fff;border-radius:8px;padding:8px 12px;margin:8px 0}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px;margin-bottom:16px}
.chart{background:#fff;border-radius:8px;padding:10px 14px;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.chart h3{margin:0 0 8px;font-size:13px}
.crow{display:flex;align-items:center;gap:8px;margin:3px 0;font-size:12px}
.crow .l{width:170px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.crow .b{flex:1;background:#eef0f4;height:10px;border-radius:3px}.crow .b i{display:block;height:100%;border-radius:3px}
.crow .n{width:56px;text-align:right;font-variant-numeric:tabular-nums}
"""


def _bars(title, counts, color, limit=12):
    """件数の横棒グラフ（HTML/CSS のみ）。counts は [(ラベル, 件数)]。"""
    counts = counts[:limit]
    if not counts:
        return ""
    m = max(v for _, v in counts) or 1
    body = "".join(
        f'<div class="crow"><span class="l" title="{html.escape(str(k), quote=True)}">{html.escape(str(k))}</span>'
        f'<span class="b"><i style="width:{v / m * 100:.1f}%;background:{color}"></i></span><span class="n">{v:,}</span></div>'
        for k, v in counts)
    return f'<div class="chart"><h3>{html.escape(title)}</h3>{body}</div>'


def _charts(rows):
    from collections import Counter
    import re
    def top(r):
        parts = r["現在のパス"].replace("\\", "/").strip("/").split("/")
        return parts[0] if len(parts) > 1 else tr("rp.ch_root")
    dele = [r for r in rows if r["判定"] == "削除候補"]
    theme = Counter(r["テーマ"] for r in rows if r["テーマ"]).most_common()
    year = sorted(Counter(r["年"] for r in rows if r["年"]).items())
    reason = Counter((re.split(r"[（( ]", r["理由"])[0] or "-") for r in dele).most_common()
    folder = Counter(top(r) for r in dele).most_common()
    return "".join((_bars(tr("rp.ch_theme"), theme, "#4a7bd0"), _bars(tr("rp.ch_year"), year[-12:], "#5aa469"),
                    _bars(tr("rp.ch_del_reason"), reason, "#d0584a"), _bars(tr("rp.ch_del_folder"), folder, "#d0584a")))

TABLE_JS = """
const rows=DATA, cols=COLS; let sortKey=null, asc=true;
const $=s=>document.querySelector(s);
const lab=v=>(L.vals[v]!==undefined?L.vals[v]:v);
function uniq(k){return [...new Set(rows.map(r=>r[k]))].filter(x=>x!=='').sort()}
for(const [id,k] of [['f-v','判定'],['f-t','テーマ'],['f-y','年'],['f-s','命名元']]){
  const s=$('#'+id); for(const v of uniq(k)){const o=document.createElement('option');o.value=v;o.textContent=lab(v);s.appendChild(o)}
  s.onchange=draw}
$('#q').oninput=draw;
function draw(){
  const fv=$('#f-v').value,ft=$('#f-t').value,fy=$('#f-y').value,fs=$('#f-s').value,q=$('#q').value.toLowerCase();
  let r=rows.filter(x=>(!fv||x['判定']==fv)&&(!ft||x['テーマ']==ft)&&(!fy||x['年']==fy)&&(!fs||(fs=='(改名あり)'?x['提案ファイル名']:x['命名元']==fs))
    &&(!q||(x['現在のパス']+' '+x['提案ファイル名']+' '+x['理由']).toLowerCase().includes(q)));
  if(sortKey) r.sort((a,b)=>{const A=a[sortKey],B=b[sortKey];return (typeof A=='number'?A-B:String(A).localeCompare(String(B),L.lang))*(asc?1:-1)});
  $('#n').textContent=L.count.replace('%N%',r.length);
  const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  $('#tb').innerHTML=r.slice(0,3000).map(x=>'<tr>'+cols.map(c=>{
    const v=esc(x[c]);
    if(c=='判定')return `<td class="v-${v}">${esc(lab(x[c]))}</td>`;
    if(c=='現在のパス')return `<td class="path">${v}</td>`;
    if(c=='提案ファイル名')return `<td class="new">${v}</td>`;
    if(c=='サイズMB')return `<td class="num">${v}</td>`;
    if(c=='命名元')return `<td>${esc(lab(x[c]))}</td>`;
    return `<td>${v}</td>`}).join('')+'</tr>').join('');
}
document.querySelectorAll('th').forEach(th=>th.onclick=()=>{const k=th.dataset.k;asc=sortKey==k?!asc:true;sortKey=k;draw()});
draw();
"""


def item_rows(items, extra, root_label):
    rows = []
    for it in sorted(items, key=lambda x: x.rel):
        folder = "" if it.verdict == "削除候補" else (
            f"{it.year}\\{it.theme}" if it.depth == 0 else f"{it.year}\\{it.theme}\\{it.top}")
        rows.append({"判定": it.verdict, "テーマ": it.theme, "年": it.year, "現在のパス": it.rel,
                     "提案フォルダ": folder, "提案ファイル名": it.new_name, "命名元": it.name_source,
                     "理由": " / ".join(r for r in it.reasons if r), "種類": it.cat,
                     "サイズMB": round(it.size / 1048576, 2), "更新日": it.date_str})
    for verdict, d, why in extra:
        rows.append({"判定": verdict, "テーマ": "", "年": "", "現在のパス": d + "\\", "提案フォルダ": "",
                     "提案ファイル名": "", "命名元": "", "理由": why, "種類": "folder", "サイズMB": 0, "更新日": ""})
    return rows


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writerow({c: col_label(c) for c in COLS})            # 見出しだけ言語に合わせる（行のキーは内部名）
        w.writerows(rows)


def write_plan_html(rows, path, title, subtitle, roles=None, notice=""):
    RL = {"sensitive": "機密・認証情報", "other": "その他", **(roles or {})}      # 役割名は config のテーマ名（データ）
    n = len(rows)
    def cnt(k, v): return sum(1 for r in rows if r[k] == v)
    def gb(v): return round(sum(r["サイズMB"] for r in rows if r["判定"] == v) / 1024, 2)
    renamed = sum(1 for r in rows if r["提案ファイル名"])
    cards = [(tr("rp.card_all"), n, ""), (tr("rp.card_delete"), cnt("判定", "削除候補"), f"{gb('削除候補')} GB"),
             (tr("rp.card_review"), cnt("判定", "要確認"), ""), (tr("rp.card_rename"), renamed,
             tr("rp.card_rename_sub", llm=cnt("命名元", "LLM"), rule=cnt("命名元", "ルール"))),
             (tr("rp.card_sensitive"), cnt("テーマ", RL["sensitive"]),
              tr("rp.card_sensitive_sub", n=sum(1 for r in rows if tr("why.personal") in r["理由"]))),
             (tr("rp.card_other"), cnt("テーマ", RL["other"]), "")]
    card_html = "".join(f'<div class="card"><span>{html.escape(a)}</span><b>{b}</b><span>{html.escape(str(c))}</span></div>'
                        for a, b, c in cards)
    head = "".join(f'<th data-k="{c}">{html.escape(col_label(c))}</th>' for c in COLS)
    page = f"""<!DOCTYPE html><html lang="{language()}"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>{CSS}</style></head><body><header><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}{html.escape(tr("rp.dryrun_note"))}</p></header>
<main>{f'<p class="notice" style="background:#fff4d6;border:1px solid #e0b84a;padding:8px 12px;border-radius:6px">{html.escape(notice)}</p>' if notice else ""}<div class="cards">{card_html}</div>
<div class="charts">{_charts(rows)}</div>
<div class="bar"><select id="f-v"><option value="">{html.escape(tr("rp.f_verdict"))}</option></select>
<select id="f-t"><option value="">{html.escape(tr("rp.f_theme"))}</option></select>
<select id="f-y"><option value="">{html.escape(tr("rp.f_year"))}</option></select>
<select id="f-s"><option value="">{html.escape(tr("rp.f_naming"))}</option><option value="(改名あり)">{html.escape(tr("rp.renamed_opt"))}</option></select>
<input id="q" placeholder="{html.escape(tr("rp.search"), quote=True)}" size="30"><span id="n"></span></div>
<table><thead><tr>{head}</tr></thead><tbody id="tb"></tbody></table></main>
<script>const DATA={json.dumps(rows, ensure_ascii=False)};const COLS={json.dumps(COLS, ensure_ascii=False)};const L={json.dumps(_labels(), ensure_ascii=False)};{TABLE_JS}</script></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


def write_plan_outputs(items, extra, root, model, meta, base):
    """整理レポート一式（CSV と HTML）を base.csv / base.html に書く。HTML のパスを返す。"""
    import datetime
    rows = item_rows(items, extra, root)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    write_csv(rows, base + ".csv")
    write_plan_html(rows, base + ".html", tr("rp.title", name=os.path.basename(root)),
                    tr("rp.subtitle", model=model, stamp=stamp, n=len(rows), sec=f"{meta['seconds']:.0f}"), roles=meta.get("roles"),
                    notice=tr("rp.llm_offline", n=meta.get("llm_offline", 0), why=meta["llm_unavailable"])
                    if meta.get("llm_unavailable") else "")
    return base + ".html"


STATUS_LABEL = {"ok": ("rp.st_ok", "good"), "skipped": ("rp.st_skipped", "warn"), "error": ("rp.st_error", "bad")}


def _status(st):
    key, cls = STATUS_LABEL.get(st, (None, "warn"))
    return (tr(key) if key else st), cls
RUN_CSS = CSS + """
.banner{padding:10px 14px;border-radius:8px;margin-bottom:16px;font-weight:600}
.banner.good{background:#e7f6ec;color:#0b6b3a}.banner.warn{background:#fff4e0;color:#8a4b00}.banner.bad{background:#fde8e6;color:#b42318}
pre{background:#1d2330;color:#e8ecf3;padding:10px 14px;border-radius:8px;overflow-x:auto}
td.kind{white-space:nowrap}.cap{color:#5b6475;margin:4px 0 12px}
h2 small{font-weight:400;color:#5b6475;font-size:13px}h2{margin:24px 0 8px}h3{margin:16px 0 6px;font-size:15px}
"""


def _target_section(t, preview, prefix, cap):
    esc = html.escape
    label, cls = _status(t["status"])
    reason = tr("rp.reason_sep", reason=t["reason"]) if t.get("reason") else ""
    s, pv = t.get("summary") or {}, t.get("preview") or {}
    out = (f'<h2>{esc(t["label"])} <small>{esc(tr("rp.target_sub", target=t["target"], profile=t.get("profile", "")))}</small></h2>'
           f'<div class="banner {cls}">{esc(label)}{esc(reason)}</div>')
    if s:
        cards = [(tr("rp.card_all"), s.get("total", 0)), (tr("rp.t_move"), pv.get("would_move", 0)),
                 (tr("rp.t_quarantine"), pv.get("would_quarantine", 0)), (tr("rp.card_review"), s.get("review", 0)),
                 (tr("rp.card_sensitive"), s.get("sensitive", 0)), (tr("rp.t_skipped"), pv.get("skipped", 0))]
        out += '<div class="cards">' + "".join(
            f'<div class="card"><span>{esc(a)}</span><b>{b}</b></div>' for a, b in cards) + "</div>"
    files = t.get("files") or {}
    if files:
        out += "<p>" + tr("rp.sep").join(
            f'<a href="{esc(prefix + files[k])}">{esc(name)}</a>'
            for k, name in (("plan_html", tr("rp.l_html")), ("plan_csv", "CSV"), ("plan_json", tr("rp.l_json"))) if k in files) + "</p>"
    if preview:
        root = preview.get("root", "")

        def rel(p):
            try:
                return os.path.relpath(p, root)
            except ValueError:
                return p
        moves, skipped = preview["moves"], preview["skipped"]
        mrows = "".join(
            f'<tr><td class="kind">{tr("rp.k_quarantine") if m["kind"] == "quarantine" else tr("rp.k_move")}</td>'
            f'<td class="path">{esc(rel(m["src"]))}</td><td class="new">{esc(rel(m["dst"]))}</td></tr>'
            for m in moves[:cap])
        more = f'<p class="cap">{esc(tr("rp.more_moves", n=len(moves) - cap))}</p>' if len(moves) > cap else ""
        srows = "".join(f'<tr><td class="path">{esc(x["path"])}</td><td>{esc(x["reason"])}</td></tr>' for x in skipped[:cap])
        smore = f'<p class="cap">{esc(tr("rp.more_skipped", n=len(skipped) - cap))}</p>' if len(skipped) > cap else ""
        out += (f'<h3>{esc(tr("rp.h_moves"))}</h3>'
                f'<table><thead><tr><th>{esc(tr("rp.th_kind"))}</th><th>{esc(tr("rp.th_src"))}</th><th>{esc(tr("rp.th_dst"))}</th></tr></thead><tbody>{mrows}</tbody></table>{more}'
                f'<h3>{esc(tr("rp.h_skipped"))}</h3>'
                f'<table><thead><tr><th>{esc(tr("rp.th_file"))}</th><th>{esc(tr("rp.c_reason"))}</th></tr></thead><tbody>{srows}</tbody></table>{smore}')
    if t.get("plan"):
        out += (f"<h3>{esc(tr('rp.h_apply'))}</h3><p>{esc(tr('rp.p_apply'))}</p>"
                f"<pre>seiton apply &quot;{esc(t['plan'])}&quot;\nseiton apply &quot;{esc(t['plan'])}&quot; --execute</pre>"
                f"<p class=\"cap\">{esc(tr('rp.p_apply_note'))}</p>")
    return out


def write_run_html(rec, previews, path, prefix="", cap=200):
    """定期実行（run）の結果ページ。previews = {対象の label: {"moves", "skipped", "root"}}（無い対象は省略可）。
    prefix は、このページから見た run フォルダへの相対パス（out\\latest.html なら "runs/<時刻>/"）。"""
    esc = html.escape
    label, cls = _status(rec["status"])
    reason = tr("rp.reason_sep", reason=rec["reason"]) if rec.get("reason") else ""
    names = tr("rp.names_sep").join(t["label"] for t in rec.get("targets", []))
    title = tr("rp.run_title", names=names) if names else tr("rp.run_title0")
    sections = "".join(_target_section(t, (previews or {}).get(t["label"]), prefix, cap) for t in rec.get("targets", []))
    page = f"""<!DOCTYPE html><html lang="{language()}"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>{RUN_CSS}</style></head><body><header><h1>{esc(title)}</h1>
<p>{esc(tr("rp.run_sub", started=rec["started_at"], model=str(rec.get("model"))))}</p></header>
<main><div class="banner {cls}">{esc(label)}{esc(reason)}</div>{sections}</main></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)

def write_compare_html(summary, details, models, path, plan_links):
    def pct(x): return f"{x*100:.0f}%" if x is not None else "-"
    srows = ""
    for m in models:
        s = summary[m]
        link = plan_links.get(m)
        link_html = f'<a href="{html.escape(link)}">{html.escape(tr("rp.l_html"))}</a>' if link else "-"
        err_html = "<br><span class=bad>" + html.escape(tr("rp.cmp_errors", n=s["errors"])) + "</span>" if s.get("errors") else ""
        srows += (f"<tr><td><b>{html.escape(m)}</b></td><td class=num>{pct(s['theme'])}</td><td class=num>{pct(s['date'])}</td>"
                  f"<td class=num>{pct(s['title'])}</td><td class=num>{pct(s['sensitive_recall'])}</td>"
                  f"<td class=num>{pct(s['json_ok'])}{err_html}</td><td class=num>{s['sec']:.1f}</td><td class=num>{s['n']}</td>"
                  f"<td>{link_html}</td></tr>")
    drows = ""
    nodate = tr("rp.cmp_nodate")
    for d in details:
        cells = ""
        for m in models:
            r = d["by_model"].get(m, {})
            ok_t = "good" if r.get("theme_ok") else "bad"
            ok_d = "good" if r.get("date_ok") else "bad"
            cells += (f"<td><span class='{ok_t}'>{html.escape(r.get('theme', ''))}</span><br>"
                      f"<span class='{ok_d}'>{html.escape(r.get('doc_date', '') or nodate)}</span><br>"
                      f"{html.escape(r.get('title', ''))} <span class=tag>{r.get('title_sim', 0):.2f}</span></td>")
        g = d["gold"]
        drows += (f"<tr><td class=path>{html.escape(g['path'])}</td><td><b>{html.escape(g['theme'])}</b><br>"
                  f"{html.escape(g.get('date') or nodate)}<br>{html.escape(g.get('title', ''))}</td>{cells}</tr>")
    mh = "".join(f"<th>{html.escape(m)}</th>" for m in models)
    e = lambda k: html.escape(tr(k))
    page = f"""<!DOCTYPE html><html lang="{language()}"><head><meta charset="utf-8"><title>{e("rp.cmp_title")}</title><style>{CSS}</style></head>
<body><header><h1>{e("rp.cmp_h1")}</h1><p>{e("rp.cmp_sub")}</p></header><main>
<table><thead><tr><th>{e("rp.cmp_th_model")}</th><th>{e("rp.cmp_th_theme")}</th><th>{e("rp.cmp_th_date")}</th><th>{e("rp.cmp_th_title")}</th><th>{e("rp.cmp_th_sens")}</th><th>{e("rp.cmp_th_json")}</th><th>{e("rp.cmp_th_sec")}</th><th>{e("rp.cmp_th_n")}</th><th></th></tr></thead><tbody>{srows}</tbody></table>
<details><summary>{e("rp.cmp_meaning")}</summary><ul>
<li>{e("rp.cmp_m1")}</li>
<li>{e("rp.cmp_m2")}</li>
<li>{e("rp.cmp_m3")}</li>
<li>{e("rp.cmp_m4")}</li></ul></details>
<h2 style="font-size:16px">{e("rp.cmp_each")}</h2>
<table><thead><tr><th>{e("rp.th_file")}</th><th>{e("rp.cmp_th_gold")}</th>{mh}</tr></thead><tbody>{drows}</tbody></table></main></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
