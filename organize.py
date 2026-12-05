#!/usr/bin/env python3
"""ダウンロードフォルダ整理。plan / compare は何も変更しない。apply は --execute のときだけ移動する。
エンジン本体は dlorg/api.py。ここは付属の簡易CLI。

  python organize.py plan    --model qwen3.5:9b          … 1モデルで全件の整理レポート
  python organize.py plan --json plan.json               … 計画JSONも書き出す（他のソフト連携用）
  python organize.py compare                             … config.json の全モデルで採点＋全件レポート
  python organize.py compare --gold-only                 … 採点だけ（速い）
  python organize.py apply plan.json [--execute]         … 計画を実行（既定は一覧だけ）
  python organize.py undo out\apply_log_*.csv            … 取り消し
  python organize.py plan --model mock                   … Ollamaなしで動作確認
"""
from __future__ import annotations
import argparse, datetime, difflib, json, os, re, sys, unicodedata

from dlorg import api, rules, llm, report, paths

HERE = api.HERE
load_cfg, default_target, safe = api.load_config, api.default_target, api._safe
Cache, ask, snippets_for, cache_path = api.Cache, api.ask, api.snippets_for, api.cache_path


def log(*a):
    print(*a, flush=True)


# ---------- plan ----------
def run_plan(cfg, root, model, out_dir, use_images, limit, prepared=None, json_path=None):
    items, extra, meta = api.plan_items(root, model, cfg=cfg, out_dir=out_dir, images=use_images,
                                        limit=limit, prepared=prepared, progress=log)
    rows = report.item_rows(items, extra, root)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    base = os.path.join(out_dir, f"plan_{safe(os.path.basename(root))}_{safe(model)}")
    report.write_csv(rows, base + ".csv")
    report.write_plan_html(rows, base + ".html", f"整理レポート（{os.path.basename(root)}）",
                           f"モデル: {model} ／ {stamp} ／ {len(rows)} 件 ／ {meta['seconds']:.0f} 秒")
    if json_path:
        api.save_plan(api.to_plan(items, extra, meta), json_path)
        log(f"      計画JSON: {json_path}")
    log(f"[4/4] 出力: {base}.html")
    return base + ".html"


# ---------- compare ----------
def norm_title(s):
    return re.sub(r"[\s_　\-・（）()【】]", "", (s or "").lower())


def score(gold, out):
    gd = gold.get("date") or ""
    od = (out.get("doc_date") or "").strip()
    return {
        "theme": out.get("theme", ""), "doc_date": od, "title": out.get("title", ""),
        "theme_ok": out.get("theme") in [gold["theme"]] + gold.get("theme_alt", []),
        "date_ok": od in [gd] + gold.get("date_alt", []),
        "title_sim": difflib.SequenceMatcher(None, norm_title(gold.get("title")), norm_title(out.get("title"))).ratio()
        if gold.get("title") else (1.0 if out.get("kind") == "写真" or gold["theme"] == "写真・画像" else 0.0),
        "sens_ok": bool(out.get("is_sensitive")) if gold.get("sensitive") else None,
        "json_ok": bool(out.get("_json_ok")), "sec": out.get("_sec", 0),
    }


def run_compare(cfg, root, models, out_dir, gold_only, use_images, limit):
    gold_file = paths.resolve("eval", "gold.jsonl")
    log(f"正解データ: {os.path.relpath(gold_file, HERE)}")
    gold = [json.loads(l) for l in open(gold_file, encoding="utf-8") if l.strip()]
    items, dirs = rules.scan(root, exclude=[HERE])
    sn = snippets_for(cfg, root, items)
    nfc = lambda s: unicodedata.normalize("NFC", s)
    by_rel = {nfc(i.rel): i for i in items}
    gold = [g for g in gold if nfc(g["path"]) in by_rel]
    log(f"正解データ {len(gold)} 件（このフォルダに実在するもの）")
    summary, details = {}, [{"gold": g, "by_model": {}} for g in gold]
    plan_links = {}
    for m in models:
        log(f"\n=== {m} ===")
        client = llm.make_client(cfg, m)
        cache = Cache(cache_path(cfg, out_dir, m))
        res, errors = [], 0
        for k, (g, d) in enumerate(zip(gold, details), 1):
            it = by_rel[nfc(g["path"])]
            out = ask(client, cache, cfg, root, it, sn.get(it.rel, ""), True) or {}
            s = score(g, out)
            d["by_model"][m] = s
            res.append(s)
            if out.get("_error"):
                errors += 1
                log(f"  {k:3}/{len(gold)} エラー {out['_error'][:120]}")
                if errors == 3 and k == 3:
                    log("  → 最初の3件が続けて失敗したので、このモデルは飛ばします（ollama list でモデル名を確認）")
                    break
            else:
                log(f"  {k:3}/{len(gold)} {'○' if s['theme_ok'] else '×'} {g['path'][:50]}")
        sens = [r["sens_ok"] for r in res if r["sens_ok"] is not None]
        n = len(res) or 1
        summary[m] = {"theme": sum(r["theme_ok"] for r in res) / n, "date": sum(r["date_ok"] for r in res) / n,
                      "title": sum(r["title_sim"] for r in res) / n,
                      "sensitive_recall": (sum(sens) / len(sens)) if sens else None,
                      "json_ok": sum(r["json_ok"] for r in res) / n,
                      "sec": sum(r["sec"] for r in res) / n, "n": len(res), "errors": errors}
        if not gold_only:
            plan_links[m] = os.path.basename(run_plan(cfg, root, m, out_dir, use_images, limit, (items, dirs, sn)))
    path = os.path.join(out_dir, "compare.html")
    report.write_compare_html(summary, details, models, path, plan_links)
    with open(os.path.join(out_dir, "compare.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "details": details}, f, ensure_ascii=False, indent=1)
    log(f"\n比較レポート: {path}")
    for m in models:
        s = summary[m]
        log(f"  {m:20} テーマ {s['theme']*100:5.1f}%  日付 {s['date']*100:5.1f}%  名前 {s['title']:.2f}  {s['sec']:.1f}秒/件  エラー {s['errors']}件")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = load_cfg()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "compare"):
        p = sub.add_parser(name)
        p.add_argument("--target", default=default_target(), help="整理対象フォルダ（既定: ダウンロード）")
        p.add_argument("--out", default=os.path.join(HERE, "out"))
        p.add_argument("--images", action="store_true", help="意味のない名前の画像・スキャンPDFも画像としてLLMに見せる（遅い）")
        p.add_argument("--limit", type=int, default=0, help="LLMに送る件数の上限（お試し用）")
        if name == "plan":
            p.add_argument("--model", default=cfg["models"][0])
            p.add_argument("--json", metavar="PATH", help="計画JSONの書き出し先（他のソフト連携用。schema/plan.schema.json）")
        else:
            p.add_argument("--models", nargs="+", default=cfg["models"] + ["mock"],
                           help="比較するモデル（mock = LLMなしのキーワード判定。基準線として毎回入れる）")
            p.add_argument("--gold-only", action="store_true", help="採点だけして全件レポートは作らない")
    pa = sub.add_parser("apply", help="計画JSONを実行する（既定は一覧表示だけ。--execute で実際に移動）")
    pa.add_argument("plan", help="plan --json で作った計画JSON")
    pa.add_argument("--execute", action="store_true", help="実際にファイルを移動する")
    pa.add_argument("--out", default=os.path.join(HERE, "out"))
    pu = sub.add_parser("undo", help="apply のログCSVを元に戻す")
    pu.add_argument("log")
    a = ap.parse_args()
    if a.cmd == "apply":
        p = api.load_plan(a.plan)
        r = api.apply_plan(p, execute=a.execute, cfg=cfg, log_dir=a.out, progress=log)
        for m in r["moves"][:50]:
            log(f"  {'隔離' if m['kind'] == 'quarantine' else '移動'}  {os.path.relpath(m['src'], p['root'])}  →  {os.path.relpath(m['dst'], p['root'])}")
        if len(r["moves"]) > 50:
            log(f"  … 他 {len(r['moves']) - 50} 件")
        log(f"\n対象 {len(r['moves'])} 件 ／ 見送り {len(r['skipped'])} 件")
        for s in r["skipped"][:30]:
            log(f"  見送り {s['path']}：{s['reason']}")
        if a.execute:
            log(f"移動 {r['moved']} 件 ／ 失敗 {r['failed']} 件 ／ ログ: {r['log']}")
        else:
            log("（dry-run：何も動かしていません。実行するには --execute）")
        return
    if a.cmd == "undo":
        r = api.undo(a.log, progress=log)
        for s in r["skipped"]:
            log(f"  戻せず {s['path']}：{s['reason']}")
        log(f"戻した {r['restored']} 件")
        return
    os.makedirs(a.out, exist_ok=True)
    root = os.path.abspath(a.target)
    if a.cmd == "plan":
        run_plan(cfg, root, a.model, a.out, a.images, a.limit, json_path=a.json)
    else:
        run_compare(cfg, root, a.models, a.out, a.gold_only, a.images, a.limit)


if __name__ == "__main__":
    main()
