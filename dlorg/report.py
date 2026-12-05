"""dry-run の結果を CSV と、ブラウザで開ける1枚のHTMLにする。"""
from __future__ import annotations
import csv, html, json, os

COLS = ["判定", "テーマ", "年", "現在のパス", "提案フォルダ", "提案ファイル名", "命名元", "理由", "種類", "サイズMB", "更新日"]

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
"""

TABLE_JS = """
const rows=DATA, cols=COLS; let sortKey=null, asc=true;
const $=s=>document.querySelector(s);
function uniq(k){return [...new Set(rows.map(r=>r[k]))].filter(x=>x!=='').sort()}
for(const [id,k] of [['f-v','判定'],['f-t','テーマ'],['f-y','年'],['f-s','命名元']]){
  const s=$('#'+id); for(const v of uniq(k)){const o=document.createElement('option');o.value=o.textContent=v;s.appendChild(o)}
  s.onchange=draw}
$('#q').oninput=draw;
function draw(){
  const fv=$('#f-v').value,ft=$('#f-t').value,fy=$('#f-y').value,fs=$('#f-s').value,q=$('#q').value.toLowerCase();
  let r=rows.filter(x=>(!fv||x['判定']==fv)&&(!ft||x['テーマ']==ft)&&(!fy||x['年']==fy)&&(!fs||(fs=='(改名あり)'?x['提案ファイル名']:x['命名元']==fs))
    &&(!q||(x['現在のパス']+' '+x['提案ファイル名']+' '+x['理由']).toLowerCase().includes(q)));
  if(sortKey) r.sort((a,b)=>{const A=a[sortKey],B=b[sortKey];return (typeof A=='number'?A-B:String(A).localeCompare(String(B),'ja'))*(asc?1:-1)});
  $('#n').textContent=r.length+' 件';
  const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  $('#tb').innerHTML=r.slice(0,3000).map(x=>'<tr>'+cols.map(c=>{
    const v=esc(x[c]);
    if(c=='判定')return `<td class="v-${v}">${v}</td>`;
    if(c=='現在のパス')return `<td class="path">${v}</td>`;
    if(c=='提案ファイル名')return `<td class="new">${v}</td>`;
    if(c=='サイズMB')return `<td class="num">${v}</td>`;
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
        w.writeheader()
        w.writerows(rows)


def write_plan_html(rows, path, title, subtitle, roles=None):
    RL = {"sensitive": "機密・認証情報", "other": "その他", **(roles or {})}
    n = len(rows)
    def cnt(k, v): return sum(1 for r in rows if r[k] == v)
    def gb(v): return round(sum(r["サイズMB"] for r in rows if r["判定"] == v) / 1024, 2)
    renamed = sum(1 for r in rows if r["提案ファイル名"])
    cards = [("全件", n, ""), ("削除候補", cnt("判定", "削除候補"), f"{gb('削除候補')} GB"),
             ("要確認", cnt("判定", "要確認"), ""), ("改名の提案", renamed,
             f"LLM {cnt('命名元', 'LLM')} / ルール {cnt('命名元', 'ルール')}"),
             ("機密の疑い", cnt("テーマ", RL["sensitive"]), f"個人情報の可能性 {sum(1 for r in rows if '個人情報を含む可能性' in r['理由'])}"), ("その他（未分類）", cnt("テーマ", RL["other"]), "")]
    card_html = "".join(f'<div class="card"><span>{html.escape(a)}</span><b>{b}</b><span>{html.escape(str(c))}</span></div>'
                        for a, b, c in cards)
    head = "".join(f'<th data-k="{c}">{c}</th>' for c in COLS)
    page = f"""<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>{CSS}</style></head><body><header><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}　※dry-run：ファイルは一切変更していません</p></header>
<main><div class="cards">{card_html}</div>
<div class="bar"><select id="f-v"><option value="">判定：すべて</option></select>
<select id="f-t"><option value="">テーマ：すべて</option></select>
<select id="f-y"><option value="">年：すべて</option></select>
<select id="f-s"><option value="">命名：すべて</option><option>(改名あり)</option></select>
<input id="q" placeholder="名前・理由で検索" size="30"><span id="n"></span></div>
<table><thead><tr>{head}</tr></thead><tbody id="tb"></tbody></table></main>
<script>const DATA={json.dumps(rows, ensure_ascii=False)};const COLS={json.dumps(COLS, ensure_ascii=False)};{TABLE_JS}</script></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


def write_plan_outputs(items, extra, root, model, meta, base):
    """整理レポート一式（CSV と HTML）を base.csv / base.html に書く。HTML のパスを返す。"""
    import datetime
    rows = item_rows(items, extra, root)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    write_csv(rows, base + ".csv")
    write_plan_html(rows, base + ".html", f"整理レポート（{os.path.basename(root)}）",
                    f"モデル: {model} ／ {stamp} ／ {len(rows)} 件 ／ {meta['seconds']:.0f} 秒", roles=meta.get("roles"))
    return base + ".html"


STATUS_LABEL = {"ok": ("完了", "good"), "skipped": ("実行しなかった", "warn"), "error": ("エラー", "bad")}
RUN_CSS = CSS + """
.banner{padding:10px 14px;border-radius:8px;margin-bottom:16px;font-weight:600}
.banner.good{background:#e7f6ec;color:#0b6b3a}.banner.warn{background:#fff4e0;color:#8a4b00}.banner.bad{background:#fde8e6;color:#b42318}
pre{background:#1d2330;color:#e8ecf3;padding:10px 14px;border-radius:8px;overflow-x:auto}
td.kind{white-space:nowrap}.cap{color:#5b6475;margin:4px 0 12px}
h2 small{font-weight:400;color:#5b6475;font-size:13px}h2{margin:24px 0 8px}h3{margin:16px 0 6px;font-size:15px}
"""


def _target_section(t, preview, prefix, cap):
    esc = html.escape
    label, cls = STATUS_LABEL.get(t["status"], (t["status"], "warn"))
    reason = f"：{t['reason']}" if t.get("reason") else ""
    s, pv = t.get("summary") or {}, t.get("preview") or {}
    out = (f'<h2>{esc(t["label"])} <small>{esc(t["target"])}（{esc(t.get("profile", ""))}）</small></h2>'
           f'<div class="banner {cls}">{esc(label)}{esc(reason)}</div>')
    if s:
        cards = [("全件", s.get("total", 0)), ("整理して移動", pv.get("would_move", 0)),
                 ("隔離（削除候補）", pv.get("would_quarantine", 0)), ("要確認", s.get("review", 0)),
                 ("機密の疑い", s.get("sensitive", 0)), ("見送り", pv.get("skipped", 0))]
        out += '<div class="cards">' + "".join(
            f'<div class="card"><span>{esc(a)}</span><b>{b}</b></div>' for a, b in cards) + "</div>"
    files = t.get("files") or {}
    if files:
        out += "<p>" + " ／ ".join(
            f'<a href="{esc(prefix + files[k])}">{esc(name)}</a>'
            for k, name in (("plan_html", "全件レポート"), ("plan_csv", "CSV"), ("plan_json", "計画JSON")) if k in files) + "</p>"
    if preview:
        root = preview.get("root", "")

        def rel(p):
            try:
                return os.path.relpath(p, root)
            except ValueError:
                return p
        moves, skipped = preview["moves"], preview["skipped"]
        mrows = "".join(
            f'<tr><td class="kind">{"隔離" if m["kind"] == "quarantine" else "移動"}</td>'
            f'<td class="path">{esc(rel(m["src"]))}</td><td class="new">{esc(rel(m["dst"]))}</td></tr>'
            for m in moves[:cap])
        more = f'<p class="cap">…ほか {len(moves) - cap} 件（全件は計画JSON／全件レポート）</p>' if len(moves) > cap else ""
        srows = "".join(f'<tr><td class="path">{esc(x["path"])}</td><td>{esc(x["reason"])}</td></tr>' for x in skipped[:cap])
        smore = f'<p class="cap">…ほか {len(skipped) - cap} 件</p>' if len(skipped) > cap else ""
        out += (f'<h3>動かす予定（dry-run。まだ何も動かしていません）</h3>'
                f'<table><thead><tr><th>種別</th><th>今の場所</th><th>移動先（_整理済み／_to_delete の中）</th></tr></thead><tbody>{mrows}</tbody></table>{more}'
                f'<h3>見送り（動かさない）</h3>'
                f'<table><thead><tr><th>ファイル</th><th>理由</th></tr></thead><tbody>{srows}</tbody></table>{smore}')
    if t.get("plan"):
        out += ("<h3>実行するには</h3><p>内容を確認してから、次を実行します（先に dry-run の一覧が出ます）。</p>"
                f"<pre>seiton apply &quot;{esc(t['plan'])}&quot;\nseiton apply &quot;{esc(t['plan'])}&quot; --execute</pre>"
                "<p class=\"cap\">計画の作成後に変わったファイルは自動で見送られます。undo で元に戻せます。</p>")
    return out


def write_run_html(rec, previews, path, prefix="", cap=200):
    """定期実行（run）の結果ページ。previews = {対象の label: {"moves", "skipped", "root"}}（無い対象は省略可）。
    prefix は、このページから見た run フォルダへの相対パス（out\\latest.html なら "runs/<時刻>/"）。"""
    esc = html.escape
    label, cls = STATUS_LABEL.get(rec["status"], (rec["status"], "warn"))
    reason = f"：{rec['reason']}" if rec.get("reason") else ""
    names = "・".join(t["label"] for t in rec.get("targets", []))
    title = f"定期実行の結果（{names}）" if names else "定期実行の結果"
    sections = "".join(_target_section(t, (previews or {}).get(t["label"]), prefix, cap) for t in rec.get("targets", []))
    page = f"""<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>{RUN_CSS}</style></head><body><header><h1>{esc(title)}</h1>
<p>{esc(rec['started_at'])} ／ モデル: {esc(str(rec.get('model')))} ／ ファイルは一切変更していません（レポートのみ）</p></header>
<main><div class="banner {cls}">{esc(label)}{esc(reason)}</div>{sections}</main></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)

def write_compare_html(summary, details, models, path, plan_links):
    def pct(x): return f"{x*100:.0f}%" if x is not None else "-"
    srows = ""
    for m in models:
        s = summary[m]
        link = plan_links.get(m)
        link_html = f'<a href="{html.escape(link)}">全件レポート</a>' if link else "-"
        srows += (f"<tr><td><b>{html.escape(m)}</b></td><td class=num>{pct(s['theme'])}</td><td class=num>{pct(s['date'])}</td>"
                  f"<td class=num>{pct(s['title'])}</td><td class=num>{pct(s['sensitive_recall'])}</td>"
                  f"<td class=num>{pct(s['json_ok'])}{'<br><span class=bad>エラー '+str(s.get('errors',0))+'件</span>' if s.get('errors') else ''}</td><td class=num>{s['sec']:.1f}</td><td class=num>{s['n']}</td>"
                  f"<td>{link_html}</td></tr>")
    drows = ""
    for d in details:
        cells = ""
        for m in models:
            r = d["by_model"].get(m, {})
            ok_t = "good" if r.get("theme_ok") else "bad"
            ok_d = "good" if r.get("date_ok") else "bad"
            cells += (f"<td><span class='{ok_t}'>{html.escape(r.get('theme', ''))}</span><br>"
                      f"<span class='{ok_d}'>{html.escape(r.get('doc_date', '') or '（日付なし）')}</span><br>"
                      f"{html.escape(r.get('title', ''))} <span class=tag>{r.get('title_sim', 0):.2f}</span></td>")
        g = d["gold"]
        drows += (f"<tr><td class=path>{html.escape(g['path'])}</td><td><b>{html.escape(g['theme'])}</b><br>"
                  f"{html.escape(g.get('date') or '（日付なし）')}<br>{html.escape(g.get('title', ''))}</td>{cells}</tr>")
    mh = "".join(f"<th>{html.escape(m)}</th>" for m in models)
    page = f"""<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>モデル比較</title><style>{CSS}</style></head>
<body><header><h1>軽量LLM 比較（ダウンロード整理）</h1><p>正解データ eval/gold.jsonl に対する採点　※dry-run</p></header><main>
<table><thead><tr><th>モデル</th><th>テーマ正解</th><th>日付正解</th><th>名前の近さ</th><th>機密の検出</th><th>JSON成功</th><th>秒/件</th><th>件数</th><th></th></tr></thead><tbody>{srows}</tbody></table>
<details><summary>指標の意味</summary><ul>
<li>テーマ正解：11テーマのうち正解と一致した割合</li>
<li>日付正解：文書の日付（無い場合は「なし」と答えられたか）が一致した割合。ダウンロード日を答えると不正解</li>
<li>名前の近さ：提案名と正解名の文字列類似度（0〜1）の平均</li>
<li>機密の検出：正解で機密扱いのファイルを is_sensitive=true と答えた割合</li></ul></details>
<h2 style="font-size:16px">1件ごとの答え（緑＝正解、赤＝不正解）</h2>
<table><thead><tr><th>ファイル</th><th>正解</th>{mh}</tr></thead><tbody>{drows}</tbody></table></main></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
