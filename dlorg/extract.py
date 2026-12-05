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
        if ext == ".pdf" and pypdf:
            reader = pypdf.PdfReader(path)
            out = [(p.extract_text() or "") for p in reader.pages[:2]]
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
