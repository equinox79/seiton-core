"""ルール関数ごとの固定の正解（tests/golden/rules.json）。Python 版（dlorg/rules.py）の入出力を記録する。

    python -m tests.golden.gen_rules           # 書き直す
    python -m tests.golden.gen_rules --check   # 保存済みと同じかだけ確かめる

Rust 版（rust/crates/core/src/rules.rs）は同じ入力で同じ出力を返すこと。入力は端の例を多めに選んである。
"""
from __future__ import annotations
import json, os, sys

from dlorg import messages, rules
from tests.golden.util import ROOT, public_config_path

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


TITLES = ["", "請求書", "東京電力_でんき使用量のお知らせ", "2024-05-12_運動会のお知らせ", "ABC社 見積書（第2版）",
          "a_bb_ccc", "Invoice-ACME Corp", "請求書_請求書", "１２３_ＡＢＣ商事", "x/y／z・w「ab」【cd】",
          "一_二三_四五六_七八九十_AA_BB_CC_DD_EE_FF", "2024年5月_議事録", "R6.5.1"]
_BODY = "　ご案内　令和6年5月12日（日）に運動会を行います。東京電力 でんき使用量のお知らせ ＡＢＣ商事 Invoice from acme corp\n"
EVIDENCE = [
    ("運動会のお知らせ", "2024-05-12", _BODY),
    ("運動会のお知らせ", "2024-05-13", _BODY),
    ("運動会", "2024-05", _BODY),
    ("運動会", "2024-06", _BODY),
    ("ABC商事_INVOICE_ACME", None, _BODY),
    ("請求書", "2024-03-01", "請求日 2024/3/1 ご請求金額 12,000円 株式会社サンプル"),
    ("請求書", "2024-03-01", "請求日 ２０２４年３月１日 ご請求金額 12,000円 株式会社サンプル"),
    ("請求書", "2024-03-01", "請求日 20240301 ご請求金額 12,000円 株式会社サンプル"),
    ("請求書", "2024-03-01", "発行 12024/3/1 ご請求金額 12,000円 株式会社サンプル"),
    ("案内", "2024-03-01", "日程 3月1日（金） 会場は体育館です。持ち物は上履きです。"),
    ("案内", "2019-05-01", "令和元年5月1日 新しい時代の案内です。よろしくお願いします。"),
    ("案内", "2019-04-01", "平成31年4月1日 新年度の案内です。よろしくお願いします。"),
    ("案内", "2019-04-01", "H31.4.1 新年度の案内です。よろしくお願いします。よろしく。"),
    ("案内", "2024-10-01", "2024-10-10 の案内です。よろしくお願いします。よろしく。"),
    ("案内", "2024-01-01", "短い"),
    ("案内", None, "   " + "　" * 30),
    ("案内", "2024-01-01", ""),
]

# 本文の取り出し（extract.read。#27）：(拡張子, 中身のバイト列, 文字数の上限)。文字コードの判定と、末尾で切れた文字の扱い。
# PDF は入れない（pypdf と Rust の lopdf で文字の並びが揺れる。PDF は cases/ の計画で照合する）。
def _zip() -> bytes:
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("docs/", "docs/a.txt", "b.pdf"):
            zi = zipfile.ZipInfo(n, (2024, 1, 1, 0, 0, 0))
            zi.create_system = 0                  # 作った OS がヘッダーに入るので固定する（OS ごとにバイト列が変わらないように）
            zi.external_attr = 0
            z.writestr(zi, b"" if n.endswith("/") else b"x")
    return buf.getvalue()


_ZIP = _zip()
READ = [
    (".txt", "請求書 2024年3月1日\r\n  東京電力　でんき使用量\n\n".encode("utf-8"), 900),
    (".txt", ("あ" * 20).encode("utf-8"), 10),                       # 40バイトで切ると3バイト文字の途中
    (".txt", "請求書のお知らせ 令和6年".encode("cp932"), 900),
    (".txt", ("a" + "漢" * 20).encode("cp932"), 5),                  # 20バイトで切ると2バイト文字の途中
    (".csv", b"\xef\xbb\xbf" + "名前,金額\n電気,1200\n".encode("utf-8"), 900),
    (".txt", b"\xff\xfe" + "住民票の写し 2024-01-05".encode("utf-16-le"), 900),
    (".txt", b"\xfe\xff" + "領収書 No.12".encode("utf-16-be"), 900),
    (".log", "Invoice 2024-01-31 total 1200 yen".encode("utf-16-le"), 900),   # BOM の無い UTF-16
    (".txt", b"\xff\xfe" + "a\U0001F600b\U0001F600c\U0001F600".encode("utf-16-le"), 3),  # 切れたサロゲート
    (".txt", b"abc\x81 def", 900),                                    # どの文字コードでも不正 → unknown
    (".txt", b"", 900),
    (".html", "<html><body><h1>案内</h1><p>運動会は 5月12日</p></body></html>".encode("utf-8"), 900),
    (".docx", b"not a zip", 900),
    (".zip", _ZIP, 900),
    (".bin", b"\x00\x01", 900),
]
CONFIG_DIR = os.path.join(ROOT, "tests", "golden", "config")
# Rust 版が include_str! で埋め込むメッセージ表（生成物。手で書き換えない）
MESSAGES_PATH = os.path.join(ROOT, "rust", "crates", "core", "src", "messages.json")

KT_JA = [  # (パス, 本文)
    ("請求書_2024.pdf", ""), ("病院の領収書.pdf", ""), ("sub/請求/x.txt", ""), ("TRIP_2024.pdf", ""), ("Flight.pdf", ""),
    ("my.PEM", ""), ("backup.kdbx", ""), ("Resume_2024.docx", ""), ("memo.txt", ""), ("memo.txt", "病院 診察 の 請求"),
    ("memo.txt", "診療 病院 診療"), ("memo.txt", "password: abc"), ("memo.txt", "パスワードは secret"), ("memo.txt", "ドライバ ドライバ"),
    ("notes.txt", "模試 成績 卒業"), ("Photos-001.zip", ""), ("AmazonPhotos.zip", ""), ("Photos-3-001 (1).zip", ""),
    ("x-20240105T123456Z-1-001.zip", ""), ("backup-001.zip", ""), ("IMG_0001.jpg", ""), ("clip.mp4", ""), ("song.mp3", ""),
    ("setup_app.exe", ""), ("font.ttf", ""), ("script.py", ""), ("disk.iso", ""), ("data.bin", ""), ("留学のしおり.pdf", ""),
    ("マンション管理組合 理事会.pdf", ""), ("確定申告.pdf", ""), ("INVOICE.PDF", ""), ("税金.txt", ""),
    ("a.txt", "税 税"), ("a.txt", "保険 保険 病院"), ("a.txt", "x" * 50 + "年金"),
]
MEANINGLESS = [
    "download.pdf", "Download (1).pdf", "file.txt", "document1.pdf", "IMG.png", "untitled.docx", "無題.txt", "名称未設定 1",
    "scan0001.pdf", "Scan_2024.pdf", "12345678_001.pdf", "C123456789012345.pdf", "ABCDEFGHIJKL_x.pdf", "ABCDEFGHIJK_x.pdf",
    "1b4e28ba-2fa1-11d2-883f-0016d3cca427.pdf", "0123456789abcdef0123.jpg", "0123456789abcdef012.jpg", "請求書.pdf",
    "report.pdf", "my download.pdf", "Image_1.jpg", "２０２４.txt", "",
]
PHOTO_ZIP = ["Photos-001.zip", "Photos.zip", "AmazonPhotos.zip", "Photos-3-001.zip", "Photos (1).zip", "AmazonPhotos (2).zip",
             "x-20240105T123456Z-1-001.zip", "foo-001.zip", "foo-001 (1).zip", "foo-01.zip", "Photos-001.ZIP", "Photos.rar",
             "my-photos.zip", "a-20240105T123456Z-12-345.zip"]
SENSITIVE_TEXT = ["パスワード: abc", "Password: x", "PASSWORD", "暗証番号は1234", "recovery code: 1", "Recovery Code", "マイナンバー",
                  "個人番号", "passcode 1", "PIN 1234", "spinning", "backup codes", "social security number", "SSN 1", "no secrets",
                  "リカバリーコード", ""]


def _cfg(lang):
    """同梱の公開データだけ（個人用 *.local.* は隔離）で、言語ごとの設定を読む。"""
    import tempfile
    from dlorg import api
    saved = {k: os.environ.get(k) for k in ("SEITON_HOME", "SEITON_LANGUAGE")}
    try:
        with tempfile.TemporaryDirectory() as home:
            os.environ["SEITON_HOME"] = home
            os.environ["SEITON_LANGUAGE"] = lang
            return api.load_config(public_config_path())      # 引数なしだと config.local.json が混ざる（util.py の注意）
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        messages.set_language("ja")


def _kt_case(cfg, path, text):
    name = path.split("/")[-1]
    ext = os.path.splitext(name)[1].lower()
    cat = rules.EXT2CAT.get(ext, "other")
    it = rules.Item(path.replace("/", os.sep), name, ext, cat, 0, 0.0, 0, "")
    return {"path": path, "text": text, "cat": cat, "theme": rules.keyword_theme(cfg, it, text)}


def build_config(lang):
    return _cfg(lang)


def build_config_vectors(lang):
    import re
    cfg = _cfg(lang)
    kt = list(KT_JA)
    if lang == "en":
        sd = os.path.join(ROOT, "samples", "en")
        kt = [(fn, open(os.path.join(sd, fn), encoding="utf-8").read()) for fn in sorted(os.listdir(sd)) if fn != "gold.jsonl"]
        kt += [("W2.pdf", ""), ("w-2 form.pdf", ""), ("my cv.docx", ""), ("cvs.docx", ""), ("HOA rules.pdf", ""), ("Hoa.pdf", ""),
               ("TRIP.PDF", ""), ("sub/invoice/x.txt", ""), ("x.txt", "invoice tax"), ("x.txt", "tax"), ("x.txt", "password 1"),
               ("x.txt", "passcode"), ("IMG_1.jpg", ""), ("id_rsa", ""), ("private key.pem", "")]
    return {
        "language": lang,
        "keyword_theme": [_kt_case(cfg, p, t) for p, t in kt],
        "meaningless_name": [{"name": n, "out": bool(re.search(cfg["meaningless_name_pattern"], n))} for n in MEANINGLESS],
        "photo_zip": [{"name": n, "out": bool(re.search(cfg["photo_zip_pattern"], n))} for n in PHOTO_ZIP],
        "sensitive_words": [{"text": t, "out": bool(re.compile(cfg["sensitive_content_patterns"][1], re.I).search(t))}
                            for t in SENSITIVE_TEXT],
    }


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
    out["title_terms"] = [{"title": t, "out": rules.title_terms(t)} for t in TITLES]
    out["name_evidence"] = [{"title": t, "date": d, "text": x, "out": rules.name_evidence(t, d, x)} for t, d, x in EVIDENCE]
    out["extract_read"] = [_read_case(e, b, n) for e, b, n in READ]
    return out


def _read_case(ext, data, limit):
    import base64, tempfile
    from dlorg import extract
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "f" + ext)
        with open(p, "wb") as f:
            f.write(data)
        text, info = extract.read(p, ext, limit)
    return {"ext": ext, "base64": base64.b64encode(data).decode(), "limit": limit, "text": text, "content": info}


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def render_all() -> dict:
    """{書くパス: 中身}。rules.json（関数ごとの入出力）と、言語ごとの設定（config/<言語>.json＝読み込み後の設定）と
    設定の正規表現のベクトル（config/<言語>.vectors.json）。"""
    out = {PATH: _dump(build())}
    for lang in ("ja", "en"):
        out[os.path.join(CONFIG_DIR, f"{lang}.json")] = _dump(build_config(lang))
        out[os.path.join(CONFIG_DIR, f"{lang}.vectors.json")] = _dump(build_config_vectors(lang))
    out[MESSAGES_PATH] = _dump(build_messages())
    return out


def build_messages() -> dict:
    """Rust 版が使うメッセージ表（言語 → {鍵: 文}）。理由（why.*・api.*）・問い合わせ文（prompt.*）・LLM の設定エラー（llm.*）。
    置換する {名前} は {名前} のまま。言語ごとの欠けは日本語・英語で補った完成形（tr_in と同じ引き方）。"""
    prefixes = ("why.", "api.", "prompt.", "llm.")
    keys = sorted(k for k in set(messages.EN) | set(messages.JA) if k.startswith(prefixes))
    return {lang: {k: messages.tr_in(lang, k) for k in keys} for lang in ("ja", "en")}

def render() -> str:          # 互換：rules.json だけ
    return _dump(build())


def main(argv):
    files = render_all()
    bad = 0
    os.makedirs(CONFIG_DIR, exist_ok=True)
    for path, text in files.items():
        if "--check" in argv:
            old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
            if old != text:
                bad += 1
                print("違う:", path)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            print("書いた:", path)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
