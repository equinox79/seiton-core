"""ルール関数ごとの固定の正解（tests/golden/rules.json）。Python 版（dlorg/rules.py）の入出力を記録する。

    python -m tests.golden.gen_rules           # 書き直す
    python -m tests.golden.gen_rules --check   # 保存済みと同じかだけ確かめる

Rust 版（rust/crates/core/src/rules.rs）は同じ入力で同じ出力を返すこと。入力は端の例を多めに選んである。
"""
from __future__ import annotations
import json, os, sys

from dlorg import messages, rules
from tests.golden.util import ROOT

PATH = os.path.join(ROOT, "tests", "golden", "rules.json")

# year_of は名前から決まらないと更新時刻の年を返す。2つの更新時刻（1980・1990 年）で結果が同じなら名前から決まった年。
_MTIME_A, _MTIME_B = 315576000, 631195200


def _item(name, ext="", cat="other", mtime=0.0):
    return rules.Item(name, name, ext, cat, 0, mtime, 0, "")


DATE_NAMES = [
    "20240105_請求書.pdf", "2024-01-05 請求書.pdf", "2024_01_05_x.pdf", "2024.1.5メモ.txt", "2024年1月5日の案内.pdf",
    "2024年01月05日.pdf", "20240105.pdf", "2024115_x", "202401_x", "2024-13-05_x", "2024-02-32_x", "2024-00-10_x",
    "19990101_old.txt", "18990101_x", "2024010_x", "20240105123456_x", "20240105-1.txt", "2024,01,05",
    "2024-01,05", "2024-01-05", "2024-01-5", "2024-1-05_a", "20240-1-05", "24.01.05_議事録.txt", "24.1.5 メモ",
    "24.1.123", "99.12.31_x", "240105_メモ.txt", "240105 メモ.txt", "240105-メモ", "240105.txt", "240105メモ.txt",
    "250230_x", "130105_x", "２０２４０１０５_全角.txt", "２０２４年１月５日.pdf", "2024-01-05～2024-01-07_合宿.pdf",
    "x_20240105.pdf", "", "2024", "2024-01", "20241231x", "2024-12-31x", "2024_1231", "2024.0105", "1999年12月31日",
    "2000-01-01　全角空白.txt",
]

SANITIZE = [
    ("a/b:c*d?e\"f<g>h|i.txt", ".txt"), ("name.PDF", ".pdf"), ("  . name . ", ""), ("a   b", ""), ("a__b___c", ""),
    ("x" * 130, ""), ("日本語" * 50, ""), ("a\tb\nc\rd", ""), ("report.txt", ".TXT"), ("...", ""), ("a.txt.txt", ".txt"),
    ("..hidden", ""), ("end.", ""), ("ファイル：名前？.docx", ".docx"), ("", ".txt"), (".txt", ".txt"),
]

# (name, 同じフォルダにある名前の小文字セット)
NORMALIZE = [
    ("report (1).pdf", []), ("report (1).pdf", ["report.pdf"]), ("report (12).pdf", []), ("report (1234).pdf", []),
    ("report(1).pdf", []), ("report (1)", []), ("a (1).b (2).txt", []), ("a (1).b.c", []), ("a (1) (2).txt", []),
    ("20200517_ハンドリング練習.pds", []), ("2020-05-17 memo.txt", []), ("2020-05-17_memo.txt", []), ("2020-05-17", []),
    ("2020-05-17.txt", []), ("2020-05-17～2020-05-18_合宿.pdf", []), ("240105 メモ.txt", []), ("20240105-メモ.txt", []),
    ("12345678-1234-1234-1234-123456789abc_議事録.md", []), ("12345678-1234-1234-1234-123456789ABC_議事録.md", []),
    ("12345678-1234-1234-1234-123456789abc_", []), ("12345678-1234-1234-1234-123456789abc_20240105 x (1).txt", []),
    ("普通の名前.txt", []), ("download (3).txt", []), ("download (3).txt", ["download.txt"]), ("", []),
    ("2024年1月5日 議事録.docx", []), ("2024-01-05__x.txt", []), ("2024-01-05 - x.txt", []),
]

LUHN = ["4111111111111111", "4111111111111112", "0", "00", "79927398713", "5500005555555559", "378282246310005",
        "１２３４", "4111１11111111111"]

CARDS = [
    "カード 4111 1111 1111 1111 です", "4111-1111-1111-1111", "4111111111111111", "4111111111111112", "no digits",
    "1234567890123456", "3782 822463 10005", "x4111111111111111", "4111111111111111x", "44111111111111111",
    "4111 1111 1111 1111 1111", "4111  1111 1111 1111", "5500 0055 5555 5559 / 4111 1111 1111 1111", "1111111111111111",
    "4111 1111 1111 111", "541234567890123456789", "ID 4111-1111-1111-1111-", "電話 03-1234-5678 番号 090-1234-5678",
    "４１１１１１１１１１１１１１１１", "a 5500005555555559 b 4111111111111111", "",
    # 異なる数字が4種類より多いテスト番号（Luhn に合う）で、true 側と端の挙動を固定する
    "4012 8888 8888 1881", "4012-8888-8888-1881", "4012888888881881", "6011111111111117", "3530111333300000",
    "x4012888888881881", "4012888888881881x", "04012888888881881", "4012888888881882", "ID 4012-8888-8888-1881-",
    "1234 4012888888881881", "4012 8888 8888 1881 1234", "4012888888881881 4012888888881881",
    "4012888888881881\n4012888888881881", "番号は 4012 8888 8888 1881 です", "4012  8888 8888 1881", "4012 8888-8888 1881",
    "378282246310005", "3782 8224 6310 005", "40128888888818", "4012888888881881 1", "4012 8888 8888 1881-1",
    "4012888888881881-", "(4012888888881881)",
]

YEAR_NAMES = [
    "20240105_x", "report 2023.pdf", "report_2019_final.pdf", "report2023.pdf", "report 20233.pdf", "契約書 令和5年.pdf",
    "令和 6年度", "令和6", "令和", "令和x", "no year.txt", "1999 memo", "2030 plan", "2009 plan", "請求 2021-3月", "x2024",
    "２０２４年の記録", "令和１２年",
]

EXTS = sorted(set(e for s in rules.CATS.values() for e in s)) + [".unknown", "", ".EXE", ".PDF", ".txt.bak", ".ダウンロード"]


def build():
    messages.set_language("ja")
    why_of = {messages.tr("why.notion"): "notion", messages.tr("why.copy_suffix"): "copy_suffix",
              messages.tr("why.date_prefix"): "date_prefix"}
    join = messages.tr("why.join")
    out = {"_about": "tests/golden/gen_rules.py が Python 版から作る。手で書き換えない。"}
    r = []
    for n in DATE_NAMES:
        d, end = rules.date_from_name(n)
        r.append({"name": n, "date": d, "rest": n[end:] if d else None})
    out["date_from_name"] = r
    out["sanitize"] = [{"name": n, "ext": e, "out": rules.sanitize(n, e)} for n, e in SANITIZE]
    r = []
    for n, ex in NORMALIZE:
        nn, why = rules.normalize_name(_item(n), set(ex))
        keys = [why_of[w] for w in why.split(join)] if why else []
        r.append({"name": n, "existing": ex, "new_name": nn or None, "why": keys})
    out["normalize_name"] = r
    out["luhn_ok"] = [{"digits": d, "out": rules.luhn_ok(d)} for d in LUHN]
    out["has_card_number"] = [{"text": t, "out": rules.has_card_number(t)} for t in CARDS]
    r = []
    for n in YEAR_NAMES:
        a, b = rules.year_of(_item(n, mtime=_MTIME_A)), rules.year_of(_item(n, mtime=_MTIME_B))
        r.append({"name": n, "year": a if a == b else None})
    out["year_from_name"] = r
    out["category"] = [{"ext": e, "category": rules.EXT2CAT.get(e.lower(), "other")} for e in EXTS]
    return out


def render() -> str:
    return json.dumps(build(), ensure_ascii=False, indent=1) + "\n"


def main(argv):
    text = render()
    if "--check" in argv:
        old = open(PATH, encoding="utf-8").read() if os.path.exists(PATH) else None
        if old != text:
            print("違う:", PATH)
            return 1
        return 0
    with open(PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print("書いた:", PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
