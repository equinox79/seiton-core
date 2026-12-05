"""定期実行（タスクスケジューラー）用。plan → apply の dry-run → HTMLレポート、までを1回で行う。

**ファイルは動かさない**（レポートを残すだけ。動かすのは、内容を確認した人が `apply --execute` する）。
次のときは何もせず（計画も作らず）理由を記録して終了する:
  - LLM（Ollama など）が止まっている、モデルが無い
  - 前の実行がまだ続いている（out/run.lock）
結果は out/ に残る:
  last_run.json        … 直近の実行の状態（status / reason / exit_code / 件数）。schema/run.schema.json
  latest.html          … 直近の結果ページ（実行しなかった・エラーのときも理由を表示する）
  run_history.jsonl    … 実行ごとの1行の履歴
  runs/<時刻>/          … その回の report.html・plan.json・全件レポート（古いものは keep_runs 件を残して消す）
"""
from __future__ import annotations
import datetime, json, os, re, shutil, time, traceback

from . import api, llm, paths, report

SCHEMA_VERSION = 1
RUN_DIR = re.compile(r"^\d{8}-\d{6}$")
OK, SKIPPED, ERROR = "ok", "skipped", "error"
EXIT_OK, EXIT_ERROR, EXIT_INPUT, EXIT_LLM, EXIT_CONSENT = 0, 1, 3, 4, 5


def _noop(*_a, **_k):
    pass


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _acquire_lock(path, stale_sec) -> bool:
    """同時に2つ動かさない。古い（stale_sec 秒より前の）ロックは、落ちた実行の残りとみなして無視する。"""
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) < stale_sec:
                    return False
                os.remove(path)
            except OSError:
                return False
            continue
        with os.fdopen(fd, "w") as f:
            f.write(f"pid={os.getpid()} started={_iso(datetime.datetime.now())}\n")
        return True
    return False


def _release_lock(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _prune(runs_dir, keep, current):
    """runs/ の中の古い結果を消す（時刻の名前のフォルダだけ。current と新しい keep 件は残す）。"""
    if keep <= 0 or not os.path.isdir(runs_dir):
        return
    names = sorted((n for n in os.listdir(runs_dir)
                    if RUN_DIR.match(n) and os.path.isdir(os.path.join(runs_dir, n))), reverse=True)
    for n in names[keep:]:
        if n != current:
            shutil.rmtree(os.path.join(runs_dir, n), ignore_errors=True)


def _history(out_dir, rec):
    line = {k: rec.get(k) for k in ("started_at", "status", "reason", "exit_code", "model", "target")}
    with open(os.path.join(out_dir, "run_history.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def _fail(rec, code, reason):
    rec.update(status=ERROR, exit_code=code, reason=reason)


def run(cfg, root, model, *, out_dir=None, images=False, confirm=None, progress=_noop, now=None) -> dict:
    """1回分の実行。結果の記録（last_run.json と同じ形の dict）を返す。例外は投げず、記録に残す。
    rec["exit_code"]: 0 完了／実行しなかった、1 想定外のエラー、3 入力・設定、4 LLMが途中で全部失敗、5 クラウド送信が未確認。"""
    sc = cfg.get("schedule", {})
    started = now or datetime.datetime.now()
    out_dir = out_dir or paths.out_dir()
    root = os.path.abspath(root)
    rec = {"schema_version": SCHEMA_VERSION, "status": OK, "reason": "", "exit_code": EXIT_OK,
           "started_at": _iso(started), "finished_at": None, "target": root, "model": model,
           "provider": None, "cloud": None, "summary": None, "preview": None,
           "report": None, "run_dir": None, "plan": None, "files": None}
    os.makedirs(out_dir, exist_ok=True)
    lock = os.path.join(out_dir, "run.lock")
    if not _acquire_lock(lock, sc.get("lock_stale_hours", 6) * 3600):
        rec.update(status=SKIPPED, reason="前回の実行がまだ続いている（out/run.lock）",
                   finished_at=_iso(datetime.datetime.now()))
        _history(out_dir, rec)                 # 実行中の方が last_run.json を書くので、ここでは触らない
        return rec
    preview = None
    stamp = started.strftime("%Y%m%d-%H%M%S")
    try:
        preview = _run_locked(cfg, root, model, out_dir, images, confirm, progress, rec, stamp, sc)
    except llm.ProviderError as ex:
        _fail(rec, EXIT_INPUT, str(ex))
    except llm.ConsentRequired as ex:
        _fail(rec, EXIT_CONSENT, str(ex))
    except Exception as ex:                    # 想定外。スケジュール実行でも原因が残るようにする
        _fail(rec, EXIT_ERROR, f"{type(ex).__name__}: {ex}")
        run_dir = os.path.join(out_dir, "runs", stamp)
        os.makedirs(run_dir, exist_ok=True)
        with open(os.path.join(run_dir, "error.txt"), "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())
    finally:
        _release_lock(lock)
    rec["finished_at"] = _iso(datetime.datetime.now())
    # 直近の結果として out/ に残す（実行しなかった・エラーのときも latest.html に理由を出す）
    prefix = f"runs/{stamp}/" if rec["run_dir"] else ""
    report.write_run_html(rec, preview, os.path.join(out_dir, "latest.html"), prefix=prefix)
    with open(os.path.join(out_dir, "last_run.json"), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    _history(out_dir, rec)
    return rec


def _run_locked(cfg, root, model, out_dir, images, confirm, progress, rec, stamp, sc):
    if not os.path.isdir(root):
        _fail(rec, EXIT_INPUT, f"対象フォルダが見つからない: {root}")
        return None
    client = llm.make_client(cfg, model)       # 設定の誤り（ProviderError）はここで分かる
    rec["provider"], rec["cloud"] = getattr(client, "name", "ollama"), bool(getattr(client, "is_cloud", False))
    ok, why = client.health(sc.get("health_timeout_sec", 3)) if hasattr(client, "health") else (True, "")
    if not ok:
        progress(f"LLM が使えないため、何もせず終了します: {why}")
        rec.update(status=SKIPPED, reason=why)
        return None

    run_dir = os.path.join(out_dir, "runs", stamp)
    os.makedirs(run_dir, exist_ok=True)
    rec["run_dir"] = run_dir
    items, extra, meta = api.plan_items(root, model, cfg=cfg, out_dir=out_dir, images=images,
                                        progress=progress, confirm=confirm)
    plan = api.to_plan(items, extra, meta)
    plan_json = api.save_plan(plan, os.path.join(run_dir, "plan.json"))
    base = os.path.join(run_dir, f"plan_{api._safe(os.path.basename(root))}_{api._safe(model)}")
    plan_html = report.write_plan_outputs(items, extra, root, model, meta, base)

    res = api.apply_plan(plan, execute=False, cfg=cfg)       # dry-run のみ。何も動かさない
    moves, skipped = res["moves"], res["skipped"]
    rec["summary"] = plan["summary"]
    rec["preview"] = {"would_move": sum(m["kind"] == "organize" for m in moves),
                      "would_quarantine": sum(m["kind"] == "quarantine" for m in moves), "skipped": len(skipped)}
    rec["plan"] = plan_json
    rec["files"] = {"plan_json": "plan.json", "plan_html": os.path.basename(plan_html),
                    "plan_csv": os.path.basename(base + ".csv")}
    if meta["llm_targets"] and meta["llm_errors"] == meta["llm_targets"]:
        _fail(rec, EXIT_LLM, f"LLM への問い合わせが全て失敗した（{meta['llm_targets']} 件）。名前・テーマの提案が不完全")
    preview = {"moves": moves, "skipped": skipped, "root": root}
    report_path = os.path.join(run_dir, "report.html")
    report.write_run_html(rec, preview, report_path)
    rec["report"] = report_path
    _prune(os.path.join(out_dir, "runs"), sc.get("keep_runs", 30), stamp)
    return preview
