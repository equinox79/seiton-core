#!/usr/bin/env python3
"""雑多に置かれたファイルの整理整頓（既定の対象はダウンロード）。plan / compare は何も変更しない。apply は --execute のときだけ移動する。
エンジン本体は dlorg/api.py。ここは付属の簡易CLI。

  python organize.py plan    --model qwen3.5:9b          … 1モデルで全件の整理レポート
  python organize.py plan --json plan.json               … 計画JSONも書き出す（他のソフト連携用）
  python organize.py compare                             … config.json の全モデルで採点＋全件レポート
  python organize.py compare --gold-only                 … 採点だけ（速い）
  python organize.py apply plan.json [--execute]         … 計画を実行（既定は一覧だけ）
  python organize.py undo out\apply_log_*.csv            … 取り消し
  python organize.py plan --model mock                   … Ollamaなしで動作確認
  python organize.py run                                 … 定期実行用: plan → dry-run → HTMLレポート（ファイルは動かさない）
  python organize.py plan --target D:/Inbox C:/Users/me/Desktop   … 複数の対象（1つずつ計画を作る）

他のソフトから呼ぶとき（機械可読）:
  plan --json -        … 標準出力に計画JSONだけを出す（進捗・メッセージは標準エラー）。対象が複数なら対象の順の配列
  apply PLAN --json    … 標準出力に結果JSONだけを出す（schema/result.schema.json）
  run --json           … 標準出力に実行結果JSONだけを出す（schema/run.schema.json。out/last_run.json と同じ）
  undo LOG --json      … 同上

終了コード:
  0 成功   1 一部失敗（apply で移動に失敗／undo で戻せないものがあった）
  2 引数エラー   3 入力エラー（計画・ログ・対象フォルダが読めない／不正）
  4 LLM に接続できない（plan。LLMへの問い合わせが全部失敗。計画JSON自体は出力される）
    ※ 問い合わせの前の疎通確認で LLM を使えないと分かったときは、ルールだけで判定して 0（--require-llm なら確かめずに従来どおり）
  5 クラウドLLMへの送信が確認されていない（対話端末で確認するか --allow-cloud。何も送っていない）
  130 plan を Ctrl+C で中断した（そこまでの計画は書き出す。未判定の分は「要確認」で、apply は動かさない）
--json のとき入力エラーは {"error": {"code": 3, "message": "..."}} を標準出力に出す。

モデルの選び方（--model）: qwen3.5:4b（Ollama）／ lmstudio/モデル名（config.json の providers）／ claude（既定モデル）
  Claude など外部へ送るプロバイダは providers.<名前>.enabled=true が必要。機密と判定したファイルは送らず、
  画像は allow_images=true のときだけ、初回は送る内容を確認する。APIキーは環境変数（api_key_env）。
"""
from __future__ import annotations
import argparse, contextlib, copy, csv, datetime, difflib, json, os, re, signal, sys, threading, unicodedata

from dlorg import api, rules, llm, report, paths, runner, goldsuggest, learn, rulecheck, server
from dlorg.messages import tr, language

import dlorg

load_cfg, default_target, safe = api.load_config, api.default_target, api._safe
Cache, ask, snippets_for = api.Cache, api.ask, api.snippets_for

EXIT_OK, EXIT_PARTIAL, EXIT_USAGE, EXIT_INPUT, EXIT_LLM, EXIT_CONSENT = 0, 1, 2, 3, 4, 5
EXIT_INTERRUPTED = 130      # plan を Ctrl+C で中断した（そこまでの計画は書き出す。慣例どおり 128 + SIGINT）
_to_stderr = False          # JSONを標準出力に出すときは、人向けの表示を標準エラーへ回す


class CliError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def log(*a):
    print(*a, file=sys.stderr if _to_stderr else sys.stdout, flush=True)


def emit_json(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    sys.stdout.flush()


def make_confirm(allow_cloud):
    """クラウドへ送る内容の確認。--allow-cloud なら表示して通す。対話端末なら y/N を聞く。
    それ以外（自動実行）は通さない → 終了コード 5。表示と質問は標準エラー（JSON出力を汚さない）。"""
    def confirm(d):
        log(api.format_disclosure(d))
        if allow_cloud:
            log(tr("cli.allow_cloud_note"))
            return True
        if not sys.stdin.isatty():
            return False
        print(tr("cli.confirm_send"), end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip().lower() in ("y", "yes")
    return confirm


# ---------- plan ----------
@contextlib.contextmanager
def cancel_on_ctrl_c():
    """Ctrl+C を「中断の依頼」にする。1回目は、いまの1件が終わったら止まる（立てた Event を返す）。2回目は即時に終了。"""
    stop = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        yield stop
        return

    def handler(signum, frame):
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()
        log(tr("cli.interrupt_wait"))
    old = signal.signal(signal.SIGINT, handler)
    try:
        yield stop
    finally:
        signal.signal(signal.SIGINT, old)


def log_decisions(plan):
    """--verbose：全ファイルの判定を1行ずつ（action・パス・移動先・ルールかLLMか・理由）。"""
    files = [e for e in plan["entries"] if e["type"] == "file"]
    log(tr("cli.v_decisions", n=len(files)))
    for e in files:
        dest = ""
        if e["action"] == "keep":
            dest = "  →  " + "/".join(x for x in (e["dest_dir"], e["new_name"] or os.path.basename(e["path"])) if x)
        src = f" [{e['name_source']}]" if e["name_source"] else ""
        why = " | " + "; ".join(e["reasons"]) if e["reasons"] else ""
        log(f"  {e['action']:<16} {e['path']}{dest}{src}{why}")


def run_plan(cfg, target, model, out_dir, use_images, limit, prepared=None, confirm=None, cancel=None, verbose=False,
             require_llm=None):
    """HTML/CSV を書き、(HTMLのパス, meta, 計画dict) を返す。target は api.resolve_targets の1件。"""
    root = target["path"]
    on_progress = (lambda done, total, current: log(tr("cli.v_progress", done=done, total=total, name=current))) if verbose else None
    items, extra, meta = api.plan_items(root, model, cfg=cfg, out_dir=out_dir, images=use_images, limit=limit,
                                        prepared=prepared, progress=log, confirm=confirm, options=target["options"],
                                        on_progress=on_progress, cancel=cancel, require_llm=require_llm)
    base = os.path.join(out_dir, f"plan_{target['label']}_{safe(model)}")
    report.write_plan_outputs(items, extra, root, model, meta, base)
    log(tr("cli.plan_out", path=base + ".html"))
    log(tr("cli.out_dir", dir=os.path.abspath(out_dir)))
    plan = api.to_plan(items, extra, meta)
    if verbose:
        log_decisions(plan)
    return base + ".html", meta, plan


def plan_json_path(path, label, multi):
    """--json の書き出し先。対象が複数のときは、拡張子の前に対象の名前を入れる（plan.json → plan.Desktop.json）。"""
    if not multi:
        return path
    stem, ext = os.path.splitext(path)
    return f"{stem}.{label}{ext}"


# ---------- compare ----------
def norm_title(s):
    return re.sub(r"[\s_　\-・（）()【】]", "", (s or "").lower())


def score(gold, out, rl=None):
    rl = rules.roles({"roles": rl})
    gd = gold.get("date") or ""
    od = (out.get("doc_date") or "").strip()
    return {
        "theme": out.get("theme", ""), "doc_date": od, "title": out.get("title", ""),
        "theme_ok": out.get("theme") in [gold["theme"]] + gold.get("theme_alt", []),
        "date_ok": od in [gd] + gold.get("date_alt", []),
        "title_sim": difflib.SequenceMatcher(None, norm_title(gold.get("title")), norm_title(out.get("title"))).ratio()
        if gold.get("title") else (1.0 if out.get("kind") == rl["photo_kind"] or gold["theme"] == rl["photo"] else 0.0),
        "sens_ok": bool(out.get("is_sensitive")) if gold.get("sensitive") else None,
        "json_ok": bool(out.get("_json_ok")), "sec": out.get("_sec", 0),
    }


def run_compare(cfg, root, models, out_dir, gold_only, use_images, limit, confirm=None, gold_path=None):
    gold_file = gold_path or paths.resolve("eval", "gold.jsonl", lang=cfg.get("language"))
    log(tr("cli.gold_file", path=gold_file))
    gold = [json.loads(l) for l in open(gold_file, encoding="utf-8") if l.strip()]
    items, dirs = rules.scan(root, exclude=paths.self_dirs())
    sn = snippets_for(cfg, root, items)
    # 機密の判定（名前のキーワード）に使う theme を付けた写しで問い合わせる。クラウドへ送る前の除外に必要
    judged = copy.deepcopy(items)
    rules.apply_rules(cfg, root, judged, dirs, sn)
    nfc = lambda s: unicodedata.normalize("NFC", s)
    by_rel = {nfc(i.rel): i for i in judged}
    gold = [g for g in gold if nfc(g["path"]) in by_rel]
    log(tr("cli.gold_count", n=len(gold)))
    summary, details = {}, [{"gold": g, "by_model": {}} for g in gold]
    plan_links = {}
    for m in models:
        log(f"\n=== {m} ===")
        client = llm.make_client(cfg, m)
        if getattr(client, "is_cloud", False):
            pairs = [(by_rel[nfc(g["path"])], sn.get(by_rel[nfc(g["path"])].rel, "")) for g in gold]
            api.authorize(client, cfg, out_dir, api.cloud_stats(cfg, client, pairs, True), confirm, log)
        cache = Cache(api.client_cache_path(cfg, out_dir, client, m))
        res, errors, skipped = [], 0, 0
        for k, (g, d) in enumerate(zip(gold, details), 1):
            it = by_rel[nfc(g["path"])]
            out = ask(client, cache, cfg, root, it, sn.get(it.rel, ""), True) or {}
            if out.get("_skipped"):                  # クラウドへ送らなかったもの（採点しない）
                skipped += 1
                log(tr("cli.not_sent", k=k, n=len(gold), path=g["path"][:50], why=out["_skipped"]))
                continue
            s = score(g, out, rules.roles(cfg))
            d["by_model"][m] = s
            res.append(s)
            if out.get("_error"):
                errors += 1
                log(tr("cli.error_item", k=k, n=len(gold), err=out["_error"][:120]))
                if errors == 3 and k == 3:
                    log(tr("cli.skip_model"))
                    break
            else:
                log(f"  {k:3}/{len(gold)} {'○' if s['theme_ok'] else '×'} {g['path'][:50]}")
        sens = [r["sens_ok"] for r in res if r["sens_ok"] is not None]
        n = len(res) or 1
        summary[m] = {"theme": sum(r["theme_ok"] for r in res) / n, "date": sum(r["date_ok"] for r in res) / n,
                      "title": sum(r["title_sim"] for r in res) / n,
                      "sensitive_recall": (sum(sens) / len(sens)) if sens else None,
                      "json_ok": sum(r["json_ok"] for r in res) / n,
                      "sec": sum(r["sec"] for r in res) / n, "n": len(res), "errors": errors, "skipped": skipped}
        if not gold_only:
            plan_links[m] = os.path.basename(run_plan(cfg, api.resolve_targets(cfg, [root])[0], m, out_dir, use_images,
                                                      limit, (items, dirs, sn), confirm=confirm, require_llm=True)[0])
    path = os.path.join(out_dir, "compare.html")
    report.write_compare_html(summary, details, models, path, plan_links)
    with open(os.path.join(out_dir, "compare.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "details": details}, f, ensure_ascii=False, indent=1)
    log(tr("cli.compare_report", path=path))
    for m in models:
        s = summary[m]
        log(tr("cli.compare_row", m=m, theme=s["theme"] * 100, date=s["date"] * 100, title=s["title"], sec=s["sec"], errors=s["errors"]))


def _load_plan(path):
    try:
        return api.load_plan(path)
    except (OSError, ValueError) as ex:          # JSONの構文エラー・未対応バージョン・必須項目の欠け
        raise CliError(EXIT_INPUT, tr("cli.plan_unreadable", path=path, ex=ex))


def _show_rules_check(r, verbose):
    """rules-check の人向けの表示。-v なしでは、当たったキーワードは上位だけ・一覧は先頭だけ。"""
    log(tr("rc.summary", files=r["files"], **r["decided"]))
    for t in r["themes"]:
        log(tr("rc.theme", theme=t["theme"], path_files=t["path_files"], text_files=t["text_files"]))
        hit = sorted((k for k in t["keywords"] if k["path_hits"] or k["text_hits"]),
                     key=lambda k: -(k["path_hits"] + k["text_hits"]))
        for k in hit if verbose else hit[:5]:
            log(tr("rc.keyword", keyword=k["keyword"], path_hits=k["path_hits"], text_hits=k["text_hits"],
                   examples=", ".join(k["examples"])))
    n = None if verbose else 20
    for key, rows, line in (("rc.unused", r["unused"], "rc.unused_line"),
                            ("rc.overlaps", r["overlaps"], "rc.overlap_line"),
                            ("rc.suggestions", r["suggestions"], "rc.suggestion_line")):
        if not rows:
            continue
        log(tr(key, n=len(rows)))
        for x in rows[:n]:
            x = {k: ", ".join(v) if isinstance(v, list) else v for k, v in x.items()}
            log(tr(line, **x))
        if n is not None and len(rows) > n:
            log(tr("cli.more", n=len(rows) - n))


def _wants_json_on_stdout(args):
    """標準出力にJSONを出すか。apply / undo は --json、plan は --json -。"""
    if args[:1] in (["serve"], ["mcp"]):
        return True                       # serve は1行目に接続情報のJSON、mcp は標準出力がプロトコル専用。表示はすべて標準エラー
    if args[:1] in (["apply"], ["undo"], ["run"], ["gold-suggest"], ["rules-check"], ["learn"]):
        return "--json" in args
    if args[:1] == ["plan"]:
        return any(a == "--json" and b == "-" for a, b in zip(args, args[1:])) or "--json=-" in args
    return False


def main(argv=None):
    """終了コードを返す（0 成功 / 1 一部失敗 / 2 引数 / 3 入力・設定 / 4 LLM / 5 クラウド送信が未確認）。"""
    global _to_stderr
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:] if argv is None else list(argv)
    want_json = _wants_json_on_stdout(args)
    _to_stderr = want_json
    try:
        try:
            return _run(args) or EXIT_OK
        except llm.ProviderError as ex:
            raise CliError(EXIT_INPUT, str(ex))
        except llm.ConsentRequired as ex:
            raise CliError(EXIT_CONSENT, str(ex))
    except CliError as ex:
        print(tr("cli.error_prefix", message=ex.message), file=sys.stderr, flush=True)
        if want_json:
            emit_json({"error": {"code": ex.code, "message": ex.message}})
        return ex.code


def _run(args):
    cfg = load_cfg()
    ap = argparse.ArgumentParser(description=__doc__ if language() == "ja" else tr("cli.description"), formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"seiton-core {dlorg.__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    out_default = paths.out_dir()
    for name in ("plan", "compare", "run"):
        p = sub.add_parser(name, help=tr("help.run") if name == "run" else None)
        if name == "compare":
            p.add_argument("--target", default=default_target(), help=tr("help.compare_target"))
        else:
            p.add_argument("--target", nargs="+", metavar="DIR",
                           help=tr("help.target"))
        p.add_argument("--out", default=out_default, help=tr("help.out"))
        p.add_argument("--images", action="store_true", help=tr("help.images"))
        if name != "run":
            p.add_argument("--limit", type=int, default=0, help=tr("help.limit"))
        p.add_argument("--allow-cloud", action="store_true",
                       help=tr("help.allow_cloud"))
        if name != "compare":                         # compare は常に LLM が要る（ルールだけの採点にしない）
            p.add_argument("--require-llm", action="store_true", help=tr("help.require_llm"))
        if name == "run":
            p.add_argument("--model", default=cfg["models"][0], help=tr("help.run_model"))
            p.add_argument("--json", action="store_true", help=tr("help.json_stdout"))
        elif name == "plan":
            p.add_argument("-v", "--verbose", action="store_true", help=tr("help.verbose_plan"))
            p.add_argument("--model", default=cfg["models"][0],
                           help=tr("help.plan_model"))
            p.add_argument("--json", metavar="PATH",
                           help=tr("help.plan_json"))
        else:
            p.add_argument("--models", nargs="+", default=cfg["models"] + ["mock"],
                           help=tr("help.models"))
            p.add_argument("--gold-only", action="store_true", help=tr("help.gold_only"))
            p.add_argument("--gold", metavar="PATH", help=tr("help.gold"))
    pg =sub.add_parser("gold-suggest", help=tr("help.gs"))
    pg.add_argument("--target", default=default_target(), help=tr("help.gs_target"))
    pg.add_argument("--model", default=cfg["models"][0], help=tr("help.gs_model"))
    pg.add_argument("--kinds", nargs="+", choices=goldsuggest.KINDS, default=list(goldsuggest.KINDS), help=tr("help.gs_kinds"))
    pg.add_argument("--per-kind", type=int, default=10, help=tr("help.gs_per_kind"))
    pg.add_argument("--out", default=out_default)
    pg.add_argument("--adopt", action="store_true", help=tr("help.gs_adopt"))
    pg.add_argument("--from", dest="from_path", metavar="FILE", help=tr("help.gs_from"))
    pg.add_argument("--review", action="store_true", help=tr("help.gs_review"))
    pg.add_argument("--json", action="store_true", help=tr("help.json_stdout"))
    pr = sub.add_parser("rules-check", help=tr("help.rc"))
    pr.add_argument("--target", default=default_target(), help=tr("help.rc_target"))
    pr.add_argument("-v", "--verbose", action="store_true", help=tr("help.verbose"))
    pr.add_argument("--json", action="store_true", help=tr("help.json_stdout"))
    pl = sub.add_parser("learn", help=tr("help.learn"))
    pl.add_argument("--target", default=default_target(), help=tr("help.learn_target"))
    pl.add_argument("--adopt", action="store_true", help=tr("help.learn_adopt"))
    pl.add_argument("--record", metavar="PLAN", help=tr("help.learn_record"))
    pl.add_argument("--path", help=tr("help.learn_path"))
    pl.add_argument("--theme", help=tr("help.learn_theme"))
    pl.add_argument("--title", help=tr("help.learn_title"))
    pl.add_argument("--date", help=tr("help.learn_date"))
    pl.add_argument("--json", action="store_true", help=tr("help.json_stdout"))
    ps = sub.add_parser("serve", help=tr("help.serve"))
    ps.add_argument("--host", default="127.0.0.1", help=tr("help.host"))
    ps.add_argument("--port", type=int, default=8765, help=tr("help.port"))
    ps.add_argument("--out", default=out_default)
    ps.add_argument("--verbose", action="store_true", help=tr("help.verbose"))
    ps.add_argument("--print-openapi", action="store_true", help=tr("help.print_openapi"))
    pm = sub.add_parser("mcp", help=tr("help.mcp"))
    pm.add_argument("--out", default=out_default)
    pm.add_argument("--read-only", action="store_true", help=tr("help.mcp_read_only"))
    pm.add_argument("--allow-cloud", action="store_true", help=tr("help.mcp_allow_cloud"))
    pa = sub.add_parser("apply", help=tr("help.apply"))
    pa.add_argument("plan", help=tr("help.apply_plan"))
    pa.add_argument("--execute", action="store_true", help=tr("help.execute"))
    pa.add_argument("-v", "--verbose", action="store_true", help=tr("help.verbose_apply"))
    pa.add_argument("--out", default=out_default)
    pa.add_argument("--json", action="store_true", help=tr("help.json_stdout"))
    pu = sub.add_parser("undo", help=tr("help.undo"))
    pu.add_argument("log")
    pu.add_argument("--json", action="store_true", help=tr("help.json_stdout"))
    a = ap.parse_args(args)
    if getattr(a, "require_llm", False):              # LLM を使えないときはルールだけにせず、従来どおり 4（#34）
        cfg = {**cfg, "llm": {**cfg.get("llm", {}), "require": True}}
    if a.cmd == "apply":
        p = _load_plan(a.plan)
        try:
            r = api.apply_plan(p, execute=a.execute, cfg=cfg, log_dir=a.out, progress=log)
        except (KeyError, TypeError) as ex:       # 必須項目の欠けた entries など
            raise CliError(EXIT_INPUT, tr("cli.plan_malformed", path=a.plan, err=f"{type(ex).__name__}: {ex}"))
        shown_moves = len(r["moves"]) if a.verbose else 50
        shown_skipped = len(r["skipped"]) if a.verbose else 30
        for m in r["moves"][:shown_moves]:
            log(f"  {tr('cli.kind_quarantine') if m['kind'] == 'quarantine' else tr('cli.kind_move')}  {os.path.relpath(m['src'], p['root'])}  →  {os.path.relpath(m['dst'], p['root'])}")
        if len(r["moves"]) > shown_moves:
            log(tr("cli.more", n=len(r["moves"]) - shown_moves))
        log(tr("cli.apply_summary", moves=len(r["moves"]), skipped=len(r["skipped"])))
        for s in r["skipped"][:shown_skipped]:
            log(tr("cli.skipped_line", path=s["path"], reason=s["reason"]))
        if a.execute:
            log(tr("cli.moved_summary", moved=r["moved"], failed=r["failed"], log=r["log"]))
        else:
            log(tr("cli.dry_run"))
        if a.json:
            emit_json({"schema_version": api.SCHEMA_VERSION, "command": "apply", **r})
        return EXIT_PARTIAL if r["failed"] else EXIT_OK
    if a.cmd == "undo":
        try:
            r = api.undo(a.log, progress=log)
        except (OSError, KeyError, csv.Error) as ex:
            raise CliError(EXIT_INPUT, tr("cli.log_unreadable", path=a.log, ex=ex))
        for s in r["skipped"]:
            log(tr("cli.undo_skipped", path=s["path"], reason=s["reason"]))
        log(tr("cli.restored", n=r["restored"]))
        if a.json:
            emit_json({"schema_version": api.SCHEMA_VERSION, "command": "undo", **r})
        return EXIT_PARTIAL if r["skipped"] else EXIT_OK
    if a.cmd == "mcp":
        from dlorg import mcp_server
        ok, why = mcp_server.available()
        if not ok:
            raise CliError(EXIT_INPUT, tr("cli.mcp_missing", why=why))
        log(tr("cli.mcp_ready", ro=a.read_only, cloud=a.allow_cloud))
        try:
            mcp_server.serve_stdio(cfg, a.out, read_only=a.read_only, allow_cloud=a.allow_cloud)
        except KeyboardInterrupt:
            pass
        return EXIT_OK
    if a.cmd == "serve":
        if a.print_openapi:
            emit_json(server.openapi_spec())
            return EXIT_OK
        os.makedirs(a.out, exist_ok=True)
        httpd = server.make_server(cfg, a.out, host=a.host, port=a.port, token=os.environ.get("SEITON_TOKEN"),
                                   verbose=log if a.verbose else None)
        # 親プロセス（アプリ）が読む接続情報。標準出力の1行目。トークンは SEITON_TOKEN で渡すと固定できる（コマンドラインには出さない）
        sys.stdout.write(json.dumps({"url": httpd.url, "token": httpd.token, "pid": os.getpid(),
                                     "version": dlorg.__version__}, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        log(tr("cli.listening", url=httpd.url))
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
        log(tr("cli.stopped"))
        return EXIT_OK
    if a.cmd == "rules-check":
        root = api._expand(a.target)
        if not os.path.isdir(root):
            raise CliError(EXIT_INPUT, tr("cli.folder_missing", path=root))
        r = rulecheck.check(root, cfg, options=api.resolve_targets(cfg, [root])[0]["options"])
        _show_rules_check(r, a.verbose)
        if a.json:
            emit_json({"command": "rules-check", **r})
        return EXIT_OK
    if a.cmd == "learn":
        if a.record:
            if not a.path:
                raise CliError(EXIT_USAGE, tr("learn.nothing", fields="--path"))
            try:
                r = api.record_correction(_load_plan(a.record), a.path,
                                          {"theme": a.theme, "title": a.title, "doc_date": a.date}, cfg=cfg)
            except ValueError as ex:
                raise CliError(EXIT_INPUT, str(ex))
            log(tr("learn.recorded", path=r["path"], log=learn.corrections_path()))
        elif a.adopt:
            r = learn.adopt(cfg)
            for x in r["rejected"]:
                log(tr("learn.not_adopted", **x))
            log(tr("learn.adopted", **r))
        else:
            root = api._expand(a.target)
            r = learn.suggest(cfg, root if os.path.isdir(root) else None)
            log(tr("learn.suggested", **r))
            for c in r["candidates"]:
                if c["type"] == "keyword":
                    check = tr("learn.check", **c["check"]) if c.get("check") else ""
                    log(tr("learn.keyword_line", theme=c["theme"], keyword=c["keyword"], check=check))
                else:
                    ans = c["example"]["answer"]
                    log(tr("learn.fewshot_line", name=c["example"]["name"], theme=ans["theme"], title=ans["title"]))
            log(tr("learn.hint", path=r["path"]))
        if a.json:
            emit_json({"schema_version": api.SCHEMA_VERSION, "command": "learn", **r})
        return EXIT_OK
    if a.cmd == "gold-suggest":
        if a.review:
            root = api._expand(a.target)
            os.makedirs(a.out, exist_ok=True)
            page = os.path.join(a.out, "gold_review.html")
            n = goldsuggest.write_review(cfg, root, page)
            log(tr("cli.review_page", n=n, path=page))
            if n and os.name == "nt" and not a.json:
                os.startfile(page)
            r = {"review": page, "count": n}
        elif a.adopt:
            if a.from_path and not os.path.isfile(a.from_path):
                raise CliError(EXIT_INPUT, tr("cli.file_not_found", path=a.from_path))
            try:
                r = goldsuggest.adopt(themes=cfg["themes"], from_path=a.from_path)
            except (ValueError, OSError) as ex:
                raise CliError(EXIT_INPUT, tr("cli.cands_unreadable", ex=ex))
            for x in r["rejected"]:
                log(tr("cli.not_adopted", path=x["path"], reason=x["reason"]))
            log(tr("cli.adopted", adopted=r["adopted"], remaining=r["remaining"], gold=r["gold"]))
        else:
            root = api._expand(a.target)
            if not os.path.isdir(root):
                raise CliError(EXIT_INPUT, tr("cli.folder_missing", path=root))
            os.makedirs(a.out, exist_ok=True)
            r = goldsuggest.suggest(cfg, root, a.model, kinds=a.kinds, per_kind=a.per_kind, out_dir=a.out, progress=log)
            log(tr("cli.candidates", written=r["written"], by_kind=r["by_kind"], skipped=r["skipped"], available=r["available"]))
            log(tr("cli.candidates_hint", path=r["path"]))
        if a.json:
            emit_json({"schema_version": api.SCHEMA_VERSION, "command": "gold-suggest", **r})
        return EXIT_OK
    if a.cmd == "run":
        rec = runner.run(cfg, a.target, a.model, out_dir=a.out, images=a.images,
                         confirm=make_confirm(a.allow_cloud), progress=log)
        log(tr("cli.run_result", status=rec["status"]) + (tr("cli.run_result_reason", reason=rec["reason"]) if rec["reason"] else ""))
        if rec.get("run_dir"):
            log(tr("cli.report", path=os.path.join(a.out, "latest.html")))
        if a.json:
            emit_json(rec)
        return rec["exit_code"]
    if a.cmd == "plan":
        targets = api.resolve_targets(cfg, a.target)
        missing = [t["path"] for t in targets if not os.path.isdir(t["path"])]
        if missing:
            raise CliError(EXIT_INPUT, tr("cli.folder_missing", path=tr("cli.list_sep").join(missing)))
        os.makedirs(a.out, exist_ok=True)
        confirm, multi, plans, code = make_confirm(a.allow_cloud), len(targets) > 1, [], EXIT_OK
        with cancel_on_ctrl_c() as stop:
            for t in targets:
                if stop.is_set():
                    code = EXIT_INTERRUPTED
                    break
                if multi:
                    log(tr("cli.target_header", label=t["label"], path=t["path"], profile=t["options"]["profile"]))
                _, meta, plan = run_plan(cfg, t, a.model, a.out, a.images, a.limit, confirm=confirm, cancel=stop,
                                          verbose=a.verbose)
                plans.append(plan)
                if a.json and a.json != "-":
                    dest = plan_json_path(a.json, t["label"], multi)
                    api.save_plan(plan, dest)
                    log(tr("cli.plan_json", path=dest))
                if meta["cancelled"]:
                    log(tr("cli.plan_cancelled"))
                    code = EXIT_INTERRUPTED
                elif meta["llm_targets"] and meta["llm_errors"] == meta["llm_targets"]:
                    log(tr("cli.llm_unreachable", model=a.model, n=meta["llm_targets"]))
                    code = EXIT_LLM
                if meta.get("llm_unavailable"):         # 使えなかったのでルールだけで判定した（失敗にはしない, #34）
                    log(tr("cli.llm_offline", model=a.model, n=meta["llm_offline"], why=meta["llm_unavailable"]))
        if a.json == "-" and plans:
            emit_json(plans if multi else plans[0])         # 複数の対象のときは、対象の順の配列
        return code
    root = api._expand(a.target)
    if not os.path.isdir(root):
        raise CliError(EXIT_INPUT, tr("cli.folder_missing", path=root))
    os.makedirs(a.out, exist_ok=True)
    if a.gold and not os.path.isfile(a.gold):
        raise CliError(EXIT_INPUT, tr("cli.gold_missing", path=a.gold))
    run_compare(cfg, root, a.models, a.out, a.gold_only, a.images, a.limit, confirm=make_confirm(a.allow_cloud),
                gold_path=a.gold)


if __name__ == "__main__":
    sys.exit(main())
