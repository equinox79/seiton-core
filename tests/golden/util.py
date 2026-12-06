"""golden の入力を一時フォルダに作り、Python 版の mock で計画を出して、揺れる項目を除く。"""
from __future__ import annotations
import base64, json, os, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CASES_DIR = os.path.join(ROOT, "tests", "golden", "cases")
SAMPLES_EN = os.path.join(ROOT, "samples", "en")

# 実行のたびに変わる・実装ごとに違ってよい項目（計画のトップ階層）。entries と summary は完全一致を求める。
VOLATILE = ("generated_at", "seconds", "root", "prompt_version")


def public_config_path() -> str:
    return os.path.join(ROOT, "dlorg", "data", "config.json")


def materialize(case: dict, root: str) -> None:
    for d in case.get("dirs", []):
        os.makedirs(os.path.join(root, *d.split("/")), exist_ok=True)
    for f in case["files"]:
        p = os.path.join(root, *f["path"].split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        data = base64.b64decode(f["base64"]) if "base64" in f else f["text"].encode("utf-8")
        with open(p, "wb") as fh:
            fh.write(data)
        os.utime(p, (f["mtime"], f["mtime"]))


def normalize(plan: dict) -> dict:
    return {k: v for k, v in plan.items() if k not in VOLATILE}


def run_case(case: dict, progress: list | None = None) -> dict:
    """case の入力から計画を作る。設定は同梱の公開データだけ（個人用 *.local.* と出力先は一時フォルダに隔離）。
    progress にリストを渡すと、進捗の通知 [done, total, current] が順に入る。"""
    from dlorg import api, extract, messages
    keys = ("SEITON_HOME", "SEITON_LANGUAGE")
    fitz, extract.fitz = extract.fitz, None        # PDF は pypdf で読む（PyMuPDF は任意で、入っている環境と無い環境で結果が揺れるため）
    # 注意：api.load_config() を引数なしで呼ぶと、SEITON_HOME を空にしても「リポジトリ直下の config.local.json」を読んで
    # しまう（個人のテーマが混ざる）。同梱の config.json のパスを渡すと、隣の .local 版だけを探す＝公開データだけになる。
    saved = {k: os.environ.get(k) for k in keys}
    try:
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as work:
            os.environ["SEITON_HOME"] = home
            os.environ["SEITON_LANGUAGE"] = case["language"]
            root = os.path.join(work, case.get("root_name", "target"))
            os.makedirs(root)
            materialize(case, root)
            cfg = api.load_config(public_config_path())
            cancel = threading.Event()
            after = case.get("cancel_after")           # この件数を判定したら中断する（中断の正解を作る）

            def on_progress(done, total, current):
                if progress is not None:
                    progress.append([done, total, current])
                if after is not None and done >= after:
                    cancel.set()

            plan = api.plan(root, case.get("model", "mock"), cfg=cfg, out_dir=os.path.join(home, "out"),
                            on_progress=on_progress, cancel=cancel)
    finally:
        extract.fitz = fitz
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        messages.set_language("ja")
    return normalize(plan)
