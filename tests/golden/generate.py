"""固定の正解データ（golden）を作る。Python 版の mock モデルでの計画を「正解の見本」として保存する。

    python -m tests.golden.generate           # tests/golden/cases/*.json を書き直す
    python -m tests.golden.generate --check   # 書き直さず、いまの出力と保存済みが同じかだけ確かめる

1 ケース = 1 つの JSON（言語に依存しない）。Rust など別の実装は、同じ JSON から入力を作って同じ計画を出せばよい。
  {"name", "description", "language", "model": "mock",
   "files":  [{"path", "text" | "base64", "mtime"(UNIX秒)}],
   "dirs":   ["空フォルダの相対パス"],
   "expected": 計画JSON（下の normalize を通したもの）}
注意：これは「Python 版がいまこう出す」の記録で、正しさの保証ではない（正しさは eval の gold で測る）。
"""
from __future__ import annotations
import base64, json, os, sys, tempfile

from tests.golden.util import CASES_DIR, ROOT, run_case, SAMPLES_EN

# 2024-03-05 12:00:00 UTC（どのタイムゾーンでも同じ日付になる。90日より十分に古い）
T0 = 1709640000
DAY = 86400


def _t(days_ago_from_t0=0):
    return T0 - days_ago_from_t0 * DAY


def ja_basic():
    files = [
        ("請求書_2024.txt", "請求書 2024-01-05 保険料 契約", _t(60)),
        ("dup.txt", "same", _t(30)),
        ("dup (1).txt", "same", _t(30)),
        ("pw.txt", "パスワード: abc", _t(30)),
        ("sub/note.txt", "メモ", _t(30)),
        ("sub/nested/議事録.txt", "議事録 2023-11-20 定例会議 決定事項", _t(120)),
        ("20200517_ハンドリング練習.txt", "練習メニュー", _t(900)),
        ("お知らせ.txt", "運動会のお知らせ 開催日 2024-10-12 小学校 体育館", _t(40)),
        ("download (3).txt", "領収書 2024-02-14 病院 診察料 保険診療", _t(25)),
        ("setup_app_v1.0.exe", None, _t(400)),
        ("setup_app_v2.0.exe", None, _t(300)),
        ("movie.mp4.crdownload", None, _t(5)),
        ("photo.jpg", None, _t(200)),
        ("空白だけ.txt", "", _t(20)),
    ]
    return {
        "name": "ja_basic", "language": "ja",
        "description": "日本語の既定設定。重複・機密・改名・インストーラ・ダウンロード途中・空フォルダ・入れ子",
        "files": [_file(p, c, m) for p, c, m in files], "dirs": ["空", "sub/空2"],
    }


def en_samples():
    files = []
    for fn in sorted(os.listdir(SAMPLES_EN)):
        if fn == "gold.jsonl":
            continue
        with open(os.path.join(SAMPLES_EN, fn), "rb") as f:
            raw = f.read()
        files.append({"path": fn, "text": raw.decode("utf-8"), "mtime": T0 - 40 * DAY})
    return {"name": "en_samples", "language": "en",
            "description": "英語ロケール。samples/en の合成サンプル35件（人が付けた gold が samples/en/gold.jsonl にある）",
            "files": files, "dirs": []}


def _file(path, content, mtime):
    if content is None:                                                   # 中身を読まないバイナリ（拡張子だけで決まる）
        data = b"\x00\x01binary:" + path.encode("utf-8")                  # ファイルごとに内容を変える（意図しない重複を避ける）
        return {"path": path, "base64": base64.b64encode(data).decode(), "mtime": mtime}
    return {"path": path, "text": content, "mtime": mtime}


CASES = [ja_basic, en_samples]


def main(argv):
    check = "--check" in argv
    os.makedirs(CASES_DIR, exist_ok=True)
    bad = 0
    for make in CASES:
        case = make()
        case["model"] = "mock"
        case["expected"] = run_case(case)
        path = os.path.join(CASES_DIR, case["name"] + ".json")
        text = json.dumps(case, ensure_ascii=False, indent=1) + "\n"
        if check:
            old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
            if old != text:
                bad += 1
                print("違う:", path)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            print("書いた:", path, f"({len(case['files'])} ファイル, {len(case['expected']['entries'])} エントリ)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
