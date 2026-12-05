"""ファイルの中身を取り出す（読み取りのみ）。PDFは PyMuPDF があれば使う。"""
from __future__ import annotations
import base64, io, re, zipfile

try:
    import pymupdf as fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    try:
        import fitz
    except ImportError:
        fitz = None

OFFICE_XML = re.compile(r"(word/document|xl/sharedStrings|ppt/slides/slide\d+)\.xml")


def _clean(t: str) -> str:
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t　]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return t.strip()


def text_of(path: str, ext: str, limit: int = 900) -> str:
    try:
        if ext == ".pdf" and fitz:
            with fitz.open(path) as doc:
                out = []
                for page in doc.pages(0, min(2, doc.page_count)):
                    out.append(page.get_text())
                return _clean("\n".join(out))[:limit]
        if ext == ".zip":
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if not n.endswith("/")]
            head = "\n".join(names[:40])
            return ("（zipの中身の一覧 %d件）\n" % len(names) + head)[:limit]
        if ext in (".docx", ".xlsx", ".pptx", ".xlsm"):
            with zipfile.ZipFile(path) as z:
                parts = [z.read(n).decode("utf-8", "ignore") for n in sorted(z.namelist()) if OFFICE_XML.match(n)]
            return _clean(" ".join(parts))[:limit]
        if ext in (".txt", ".md", ".csv", ".json", ".xml", ".log", ".html", ".htm", ".ics", ".vcf", ".yaml", ".yml"):
            raw = open(path, "rb").read(limit * 4)
            for enc in ("utf-8", "cp932"):
                try:
                    return _clean(raw.decode(enc))[:limit]
                except UnicodeDecodeError:
                    continue
            return _clean(raw.decode("utf-8", "ignore"))[:limit]
    except Exception as e:  # 壊れたファイル等
        return f"(読み取り失敗: {type(e).__name__})"
    return ""


def pdf_page_png_b64(path: str, px: int = 896) -> str | None:
    """テキストのないPDF（スキャン）の1ページ目を画像にする。"""
    if not fitz:
        return None
    try:
        with fitz.open(path) as doc:
            page = doc[0]
            zoom = px / max(page.rect.width, page.rect.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
            return base64.b64encode(pix.tobytes("png")).decode()
    except Exception:
        return None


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
    try:
        with open(path, "rb") as f:
            data = f.read()
        return base64.b64encode(data).decode() if len(data) < 6_000_000 else None
    except OSError:
        return None
