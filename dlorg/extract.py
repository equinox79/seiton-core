"""ファイルの中身を取り出す（読み取りのみ）。

PDF・画像の読み取りは差し替え可能：
  - 本体の依存は pypdf（BSD）だけ。PDF の本文を取り出す。
  - 画像の縮小・スキャンPDFの画像化は、任意の extras（pypdfium2 + Pillow。どちらも許容的ライセンス）。
  - PyMuPDF（AGPL-3.0）が入っていれば、それを優先して使う（任意。入れるかどうかは使う人が決める）。
どれも無いときは、その分だけ中身の判定を省く（他の手がかりで続ける）。
"""
from __future__ import annotations
import base64, io, re, zipfile

try:
    import pymupdf as fitz  # PyMuPDF（任意）
except ImportError:  # pragma: no cover
    try:
        import fitz
    except ImportError:
        fitz = None
try:
    import pypdf
except ImportError:  # pragma: no cover
    pypdf = None
try:
    import pypdfium2
except ImportError:  # pragma: no cover
    pypdfium2 = None
try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

OFFICE_XML = re.compile(r"(word/document|xl/sharedStrings|ppt/slides/slide\d+)\.xml")
TEXT_EXT = (".txt", ".md", ".csv", ".json", ".xml", ".log", ".html", ".htm", ".ics", ".vcf", ".yaml", ".yml")
OFFICE_EXT = (".docx", ".xlsx", ".pptx", ".xlsm")

# 中身の読み取りの結果（計画の行の content.status。#27。Rust 版も同じ値）
TEXT, LISTING, EMPTY, IMAGE, UNSUPPORTED, ERROR, UNAVAILABLE = (
    "text", "listing", "empty", "image", "unsupported", "error", "unavailable")


def _clean(t: str) -> str:
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t　]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return t.strip()


def _utf16_without_bom(raw: bytes) -> str | None:
    """BOM の無い UTF-16 の見分け（英数字が多いと、偶数／奇数の位置に 0 が並ぶ）。"""
    head = raw[:400]
    pairs = len(head) // 2
    if pairs < 4:
        return None
    even = sum(1 for k in range(0, pairs * 2, 2) if head[k] == 0)
    odd = sum(1 for k in range(1, pairs * 2, 2) if head[k] == 0)
    if odd >= pairs * 0.3 and even == 0:
        return "utf-16-le"
    if even >= pairs * 0.3 and odd == 0:
        return "utf-16-be"
    return None


def _decode(raw: bytes, cut: bool) -> tuple[str, str]:
    """テキストのバイト列を文字にする。(文字列, 文字コードの名前) を返す。
    順は BOM（UTF-8 / UTF-16）→ BOM の無い UTF-16 → UTF-8 → cp932（Shift_JIS）→ UTF-8（不正なバイトは捨てる＝"unknown"）。
    cut=True（読む量の上限で途中までしか読んでいない）なら、末尾で切れた1文字は捨てる（切れた UTF-8 を cp932 と取り違えて
    文字化けさせない）。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        cands, raw = ["utf-8-sig"], raw[3:]
    elif raw.startswith(b"\xff\xfe"):
        cands, raw = ["utf-16-le"], raw[2:]
    elif raw.startswith(b"\xfe\xff"):
        cands, raw = ["utf-16-be"], raw[2:]
    else:
        u16 = _utf16_without_bom(raw)
        cands = [u16] if u16 else ["utf-8", "cp932"]
    for enc in cands:
        body = raw
        if enc.startswith("utf-16"):
            body = raw[:len(raw) - len(raw) % 2]
            drops = (0, 2) if cut else (0,)          # 末尾で切れたサロゲートの片割れ
        else:
            drops = range(0, 4 if enc.startswith("utf-8") else 2) if cut else (0,)
        for d in drops:
            try:
                return (body[:len(body) - d] if d else body).decode(enc.replace("-sig", "")), enc
            except UnicodeDecodeError:
                continue
    return raw.decode("utf-8", "ignore"), "unknown"


def read(path: str, ext: str, limit: int = 900) -> tuple[str, dict]:
    """本文の先頭 limit 文字（整形済み）と、読み取りの結果 {"status", "reason"?, "encoding"?} を返す（#27）。
    status：text（本文あり）／listing（zip の中身の一覧）／empty（読める形式だが文字が無い。スキャン PDF など）／
    unsupported（中身を読まない形式）／error（壊れている・開けない。reason は broken / io）／
    unavailable（読むためのライブラリが無い。reason はライブラリ名）。画像は呼び出し側で image にする。
    文字列は従来の text_of と同じ（読めないときは空文字、壊れていれば「(読み取り失敗: …)」）。"""
    def done(text, **info):
        text = text[:limit]
        if "status" not in info:
            info["status"] = TEXT if text.strip() else EMPTY
        return text, info
    try:
        if ext == ".pdf" and fitz:
            with fitz.open(path) as doc:
                out = []
                for page in doc.pages(0, min(2, doc.page_count)):
                    out.append(page.get_text())
                return done(_clean("\n".join(out)))
        if ext == ".pdf" and pypdf:
            reader = pypdf.PdfReader(path)
            out = [(p.extract_text() or "") for p in reader.pages[:2]]
            return done(_clean("\n".join(out)))
        if ext == ".pdf":
            return "", {"status": UNAVAILABLE, "reason": "pypdf"}
        if ext == ".zip":
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if not n.endswith("/")]
            head = "\n".join(names[:40])
            return done("（zipの中身の一覧 %d件）\n" % len(names) + head, status=LISTING)
        if ext in OFFICE_EXT:
            with zipfile.ZipFile(path) as z:
                parts = [z.read(n).decode("utf-8", "ignore") for n in sorted(z.namelist()) if OFFICE_XML.match(n)]
            return done(_clean(" ".join(parts)))
        if ext in TEXT_EXT:
            want = limit * 4
            with open(path, "rb") as f:
                raw = f.read(want + 1)                   # 1バイト多く読んで、途中で切ったかを知る
            cut = len(raw) > want
            text, enc = _decode(raw[:want], cut)
            return done(_clean(text), encoding=enc)
    except Exception as e:  # 壊れたファイル等
        return f"(読み取り失敗: {type(e).__name__})", {"status": ERROR, "reason": "io" if isinstance(e, OSError) else "broken"}
    return "", {"status": UNSUPPORTED}


def text_of(path: str, ext: str, limit: int = 900) -> str:
    """本文の先頭 limit 文字（整形済み）。read() の文字列だけ。"""
    return read(path, ext, limit)[0]


def formats() -> dict:
    """中身を読む形式と、いま使える読み取りの道具（#27。呼び出し側が「この形式は読めない」を出すため）。
    OCR は持たない：画像とスキャン PDF は、--images のときに画像のままモデル（画像の読めるもの）に見せる。"""
    return {
        "text": list(TEXT_EXT),
        "office": list(OFFICE_EXT),
        "pdf": {"text": bool(fitz or pypdf), "render_scanned": bool(fitz or (pypdfium2 and Image))},
        "zip": "listing",
        "image": {"resize": bool(fitz or Image)},
        "ocr": False,
        "encodings": ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be", "cp932"],
    }


def pdf_page_png_b64(path: str, px: int = 896) -> str | None:
    """テキストのないPDF（スキャン）の1ページ目を画像にする。"""
    if fitz:
        try:
            with fitz.open(path) as doc:
                page = doc[0]
                zoom = px / max(page.rect.width, page.rect.height)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
                return base64.b64encode(pix.tobytes("png")).decode()
        except Exception:
            return None
    if pypdfium2 and Image:
        try:
            doc = pypdfium2.PdfDocument(path)
            try:
                page = doc[0]
                w, h = page.get_size()
                img = page.render(scale=px / max(w, h)).to_pil()
            finally:
                doc.close()
            return _png_b64(img)
        except Exception:
            return None
    return None


def _png_b64(img) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def image_b64(path: str, px: int = 896) -> str | None:
    """画像を長辺 px に縮小して PNG で返す（VRAMと時間の節約）。"""
    if fitz:
        try:
            pix = fitz.Pixmap(path)
            if pix.alpha or pix.n > 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            scale = px / max(pix.width, pix.height)
            if scale < 1:
                doc = fitz.open()
                page = doc.new_page(width=pix.width * scale, height=pix.height * scale)
                page.insert_image(page.rect, pixmap=pix)
                pix = page.get_pixmap()
            return base64.b64encode(pix.tobytes("png")).decode()
        except Exception:
            pass
    elif Image:
        try:
            with Image.open(path) as img:
                img.load()
                if img.mode not in ("RGB", "RGBA", "L"):
                    img = img.convert("RGB")
                img.thumbnail((px, px))                       # 縮小のみ（拡大しない）
                return _png_b64(img)
        except Exception:
            pass
    try:
        with open(path, "rb") as f:
            data = f.read()
        return base64.b64encode(data).decode() if len(data) < 6_000_000 else None
    except OSError:
        return None
