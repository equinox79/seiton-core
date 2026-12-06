"""固定の正解データ（golden）を作る。Python 版の mock モデルでの計画を「正解の見本」として保存する。

    python -m tests.golden.generate           # tests/golden/cases/*.json を書き直す
    python -m tests.golden.generate --check   # 書き直さず、いまの出力と保存済みが同じかだけ確かめる

1 ケース = 1 つの JSON（言語に依存しない）。Rust など別の実装は、同じ JSON から入力を作って同じ計画を出せばよい。
  {"name", "description", "language", "model": "mock",
   "files":  [{"path", "text" | "base64", "mtime"(UNIX秒)}],
   "dirs":   ["空フォルダの相対パス"],
   "root_name": "対象フォルダの名前（省略すると target。Desktop / Documents でプロファイルが変わる）",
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


def ja_rules():
    files = [
        # ドライバ展開フォルダ（.inf/.sys/.dll が4割以上）
        ("driver_pack/setup.inf", "x", _t(300)), ("driver_pack/a.sys", "y", _t(300)),
        ("driver_pack/b.dll", "z", _t(300)), ("driver_pack/readme.txt", "r", _t(300)),
        # 保存した Web ページの付属
        ("記事.html", "<html><body>天気 記事 本文</body></html>", _t(100)),
        ("記事_files/style.css", "body{}", _t(100)), ("記事_files/logo.png", None, _t(100)),
        # zip と、同名の展開済みフォルダ
        ("pack.zip", None, _t(100)), ("pack/a.txt", "a", _t(100)), ("pack/b.txt", "b", _t(100)),
        # Notion の書き出し・先頭日付の統一・ブラウザ連番
        ("0a1b2c3d-1111-2222-3333-444455556666_議事メモ.txt", "メモ", _t(100)),
        ("2024.1.5_作業メモ.txt", "メモ", _t(100)),
        ("20240105 申込書.txt", "申込", _t(100)),
        ("報告 (1).txt", "報告 本文", _t(100)), ("報告.txt", "報告", _t(100)),
        ("案内 (2).txt", "案内", _t(100)),
        # 重要書類は削除候補にしない（ダウンロード途中でも、テーマが保護対象なら残す）
        ("健康診断.crdownload", None, _t(10)),
        # 機密（カード番号・パスワード語）
        ("カード.txt", "番号 4012888888881881 有効期限", _t(100)),
        ("memo_secret.txt", "PASSWORD is here", _t(100)),
        # 意味のない名前（LLM＝mock の提案名。日付あり・なし・同名の連番）
        ("download.txt", "2024-03-01 町内会 総会 議事録 出席者", _t(100)),
        ("download (1).txt", "2024/3/1 町内会 総会 議事録 出席者", _t(100)),
        ("無題.txt", "", _t(100)),
        ("1a2b3c4d5e6f7a8b9c0d.txt", "旅行 2023年8月5日 家族 旅行 宿泊 ホテル", _t(500)),
        # 写真の書き出し zip・無視するファイル・保存先の箱
        ("Photos-001.zip", None, _t(100)), ("Thumbs.db", "t", _t(100)), ("desktop.ini", "d", _t(100)),
        ("_整理済み/2023/その他/済み.txt", "済み", _t(100)), ("_to_delete/old.txt", "旧", _t(100)),
        # 仮名フォルダ
        ("新しいフォルダー/中身.txt", "中身", _t(100)), ("New folder (2)/x.txt", "x", _t(100)),
        # 古いインストーラ（旧版・古い）
        ("tool-1.0.msi", None, _t(500)), ("tool-2.0.msi", None, _t(400)),
        # 令和・年の推定
        ("令和5年度 予算.txt", "予算", _t(100)), ("report 2022 final.txt", "最終", _t(100)),
        # フォルダの中の重複（深いほうが削除候補）
        ("sub/same.txt", "完全に同じ中身", _t(100)), ("same copy.txt", "完全に同じ中身", _t(100)),
    ]
    return {"name": "ja_rules", "language": "ja",
            "description": "日本語のルール網羅。ドライバ・保存ページ・展開済み zip・改名・保護テーマ・機密・LLM 改名と連番・箱の除外・仮名フォルダ・旧版",
            "files": [_file(p, c, m) for p, c, m in files], "dirs": ["empty1", "empty2/inner_empty"]}


def en_rules():
    files = [
        ("download.txt", "2024-03-01 Neighborhood association annual meeting minutes attendees", _t(100)),
        ("download (1).txt", "2024-03-01 Neighborhood association annual meeting minutes attendees", _t(100)),
        ("invoice (1).txt", "invoice", _t(100)), ("invoice.txt", "invoice", _t(100)),
        ("login.txt", "password: hunter2", _t(100)),
        ("Photos-002.zip", None, _t(100)),
        ("setup-1.0.exe", None, _t(500)), ("setup-2.0.exe", None, _t(400)),
        ("a.crdownload", None, _t(1)),
        ("untitled.txt", "", _t(100)),
        ("sub/inner.txt", "inner note", _t(100)),
    ]
    return {"name": "en_rules", "language": "en",
            "description": "英語ロケールのルール（連番・LLM 改名・旧版・機密・途中ファイル）",
            "files": [_file(p, c, m) for p, c, m in files], "dirs": ["empty"]}


def ja_documents():
    files = [
        ("My Games/save.txt", "セーブ", _t(100)), ("Adobe/x.txt", "x", _t(100)),
        ("Visual Studio 2022/p.txt", "p", _t(100)), ("Universe Sandbox/s.txt", "s", _t(100)),
        ("履歴書.txt", "履歴書", _t(100)), ("仕事/見積書 2024-02-01.txt", "見積", _t(100)),
        ("memo.docx", None, _t(100)),
    ]
    return {"name": "ja_documents", "language": "ja", "root_name": "Documents",
            "description": "documents プロファイル：アプリ・ゲームのデータ置き場（exclude_folders）は走査しない",
            "files": [_file(p, c, m) for p, c, m in files], "dirs": []}


def ja_desktop():
    files = [
        ("アプリ.lnk", None, _t(100)), ("サイト.url", None, _t(100)),
        ("メモ.txt", "メモ", _t(100)), ("資料フォルダ/a.txt", "a", _t(100)),
        ("資料フォルダ/b.txt", "b", _t(100)),
    ]
    return {"name": "ja_desktop", "language": "ja", "root_name": "Desktop",
            "description": "desktop プロファイル：ショートカットと直下のフォルダには触らない（keep_ext / keep_folders）",
            "files": [_file(p, c, m) for p, c, m in files], "dirs": ["空フォルダ"]}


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


CASES = [ja_basic, ja_rules, en_rules, ja_documents, ja_desktop, en_samples]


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
