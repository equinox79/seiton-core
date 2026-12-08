"""定期実行（OS のスケジューラーから呼ぶ）用。plan → apply の dry-run → HTMLレポート、までを1回で行う。

**ファイルは動かさない**（レポートを残すだけ。動かすのは、内容を確認した人が `apply --execute` する）。
対象は複数（ダウンロード・デスクトップなど）。対象ごとに計画を作り、結果は1つのレポートにまとめる。
次のときは何もせず（計画も作らず）理由を記録して終了する:
  - LLM（Ollama など）が止まっている、モデルが無い
  - 前の実行がまだ続いている（out/run.lock）
結果は out/ に残る:
  last_run.json        … 直近の実行の状態。全体の status / exit_code と、対象ごとの記録（targets）。schema/run.schema.json
  latest.html          … 直近の結果ページ（実行しなかった・エラーのときも理由を表示する）
  run_history.jsonl    … 実行ごとの1行の履歴
  runs/<時刻>/          … その回の report.html（全対象）と、対象ごとのフォルダ <label>/（plan.json・全件レポート）。
                          古いものは keep_runs 件を残して消す
"""
from __future__ import annotations
import datetime, json, os, re, shutil, time, traceback

from . import api, llm, paths, report
from .messages import tr

SCHEMA_VERSION = 2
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
    line = {k: rec.get(k) for k in ("started_at", "status", "reason", "exit_code", "model")}
    line["targets"] = [t["target"] for t in rec.get("targets", [])]
    with open(os.path.join(out_dir, "run_history.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def _fail(rec, code, reason):
    rec.update(status=ERROR, exit_code=code, reason=reason)


def _write_traceback(directory):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "error.txt"), "w", encoding="utf-8") as f:
        f.write(traceback.format_exc())


def _overall(rec):
    """対象ごとの結果から、全体の status / exit_code / reason を決める（全体が既に skipped / error ならそのまま）。"""
    if rec["status"] != OK:
        return
    bad = [t for t in rec["targets"] if t["status"] == ERROR]
    if bad:
        rec["status"] = ERROR
        rec["exit_code"] = max(t["exit_code"] for t in bad)               # 最も大きい終了コード
        rec["reason"] = tr("runner.sep").join(f"{t['label']}: {t['reason']}" for t in bad)


def run(cfg, targets, model, *, out_dir=None, images=False, confirm=None, progress=_noop, now=None) -> dict:
    """1回分の実行。結果の記録（last_run.json と同じ形の dict）を返す。例外は投げず、記録に残す。
    targets は対象フォルダ（文字列／{"path", "profile", ...}）のリスト。None なら config の targets。
    rec["exit_code"]: 0 完了／実行しなかった、1 想定外のエラー、3 入力・設定、4 LLMが全部失敗、5 クラウド送信が未確認
    （複数の対象でエラーが重なったときは最も大きいコード）。"""
    sc = cfg.get("schedule", {})
    started = now or datetime.datetime.now()
    out_dir = out_dir or paths.out_dir()
    if isinstance(targets, (str, dict)):
        targets = [targets]
    rec = {"schema_version": SCHEMA_VERSION, "status": OK, "reason": "", "exit_code": EXIT_OK,
           "started_at": _iso(started), "finished_at": None, "model": model, "provider": None, "cloud": None,
           "run_dir": None, "report": None, "targets": []}
    os.makedirs(out_dir, exist_ok=True)
    lock = os.path.join(out_dir, "run.lock")
    if not _acquire_lock(lock, sc.get("lock_stale_hours", 6) * 3600):
        rec.update(status=SKIPPED, reason=tr("runner.busy"),
                   finished_at=_iso(datetime.datetime.now()))
        _history(out_dir, rec)                 # 実行中の方が last_run.json を書くので、ここでは触らない
        return rec
    previews = {}
    stamp = started.strftime("%Y%m%d-%H%M%S")
    try:
        _run_locked(cfg, targets, model, out_dir, images, confirm, progress, rec, stamp, sc, previews)
        _overall(rec)
    except llm.ProviderError as ex:
        _fail(rec, EXIT_INPUT, str(ex))
    except llm.ConsentRequired as ex:
        _fail(rec, EXIT_CONSENT, str(ex))
    except Exception as ex:                    # 想定外。スケジュール実行でも原因が残るようにする
        _fail(rec, EXIT_ERROR, f"{type(ex).__name__}: {ex}")
        _write_traceback(os.path.join(out_dir, "runs", stamp))
        rec["run_dir"] = rec["run_dir"] or os.path.join(out_dir, "runs", stamp)
    finally:
        _release_lock(lock)
    rec["finished_at"] = _iso(datetime.datetime.now())
    # 直近の結果として out/ に残す（実行しなかった・エラーのときも latest.html に理由を出す）
    prefix = f"runs/{stamp}/" if rec["run_dir"] else ""
    report.write_run_html(rec, previews, os.path.join(out_dir, "latest.html"), prefix=prefix)
    with open(os.path.join(out_dir, "last_run.json"), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    _history(out_dir, rec)
    return rec


def _run_locked(cfg, targets, model, out_dir, images, confirm, progress, rec, stamp, sc, previews):
    resolved = api.resolve_targets(cfg, targets)
    client = llm.make_client(cfg, model)       # 設定の誤り（ProviderError）はここで分かる
    rec["provider"], rec["cloud"] = getattr(client, "name", "ollama"), bool(getattr(client, "is_cloud", False))
    # 既定は、LLM を使えなくてもルールだけで計画を作る（計画ごとに確かめ、理由を対象の記録に残す, #34）。
    # llm.require が真のときだけ、従来どおり何もせずに終える。
    require = bool(cfg.get("llm", {}).get("require", False))
    ok, why = client.health(sc.get("health_timeout_sec", 3)) if require and hasattr(client, "health") else (True, "")
    if not ok:
        progress(tr("runner.llm_down", why=why))
        rec.update(status=SKIPPED, reason=why)
        return

    run_dir = os.path.join(out_dir, "runs", stamp)
    os.makedirs(run_dir, exist_ok=True)
    rec["run_dir"] = run_dir
    for t in resolved:
        trec = {"target": t["path"], "label": t["label"], "profile": t["options"]["profile"], "status": OK,
                "reason": "", "exit_code": EXIT_OK, "summary": None, "preview": None, "plan": None, "files": None}
        rec["targets"].append(trec)
        progress(tr("cli.target_header", label=t["label"], path=t["path"], profile=t["options"]["profile"]))
        try:
            previews[t["label"]] = _run_target(cfg, t, model, out_dir, run_dir, images, confirm, progress, trec, sc)
        except llm.ProviderError as ex:
            _fail(trec, EXIT_INPUT, str(ex))
        except llm.ConsentRequired as ex:
            _fail(trec, EXIT_CONSENT, str(ex))
        except Exception as ex:
            _fail(trec, EXIT_ERROR, f"{type(ex).__name__}: {ex}")
            _write_traceback(os.path.join(run_dir, t["label"]))
    report_path = os.path.join(run_dir, "report.html")
    report.write_run_html(rec, previews, report_path)
    rec["report"] = report_path
    _prune(os.path.join(out_dir, "runs"), sc.get("keep_runs", 30), stamp)


def _run_target(cfg, t, model, out_dir, run_dir, images, confirm, progress, trec, sc):
    root, label = t["path"], t["label"]
    if not os.path.isdir(root):
        _fail(trec, EXIT_INPUT, tr("runner.no_folder", root=root))
        return None
    tdir = os.path.join(run_dir, label)
    os.makedirs(tdir, exist_ok=True)
    items, extra, meta = api.plan_items(root, model, cfg=cfg, out_dir=out_dir, images=images,
                                        progress=progress, confirm=confirm, options=t["options"])
    plan = api.to_plan(items, extra, meta)
    plan_json = api.save_plan(plan, os.path.join(tdir, "plan.json"))
    base = os.path.join(tdir, f"plan_{label}_{api._safe(model)}")
    plan_html = report.write_plan_outputs(items, extra, root, model, meta, base)

    res = api.apply_plan(plan, execute=False, cfg=cfg)       # dry-run のみ。何も動かさない
    moves, skipped = res["moves"], res["skipped"]
    trec["summary"] = plan["summary"]
    trec["preview"] = {"would_move": sum(m["kind"] == "organize" for m in moves),
                       "would_quarantine": sum(m["kind"] == "quarantine" for m in moves), "skipped": len(skipped)}
    trec["plan"] = plan_json
    trec["files"] = {"plan_json": f"{label}/plan.json", "plan_html": f"{label}/{os.path.basename(plan_html)}",
                     "plan_csv": f"{label}/{os.path.basename(base + '.csv')}"}
    if meta["llm_targets"] and meta["llm_errors"] == meta["llm_targets"]:
        _fail(trec, EXIT_LLM, tr("runner.llm_failed", n=meta["llm_targets"]))
    elif meta.get("llm_unavailable"):                       # ルールだけで判定した（失敗にはしない。レポートに理由を出す）
        trec["reason"] = tr("runner.llm_offline", n=meta["llm_offline"], why=meta["llm_unavailable"])
    return {"moves": moves, "skipped": skipped, "root": root}
