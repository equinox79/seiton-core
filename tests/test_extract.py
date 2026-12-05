"""PDF・画像の読み取りは差し替え可能：PyMuPDF（AGPL）が無くても、許容的ライセンスの部品で動く。"""
import base64
import io

import pytest

from dlorg import extract

pytest.importorskip("pypdf")


def minimal_pdf(text: str) -> bytes:
    """本文が1行だけの、最小のPDF（文字は Helvetica なので ASCII のみ）。"""
    stream = f"BT /F1 24 Tf 50 100 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


@pytest.fixture
def no_pymupdf(monkeypatch):
    monkeypatch.setattr(extract, "fitz", None)


def test_pdf_text_without_pymupdf(tmp_path, no_pymupdf):
    p = tmp_path / "a.pdf"
    p.write_bytes(minimal_pdf("Invoice 2024 total due"))
    assert "Invoice 2024 total due" in extract.text_of(str(p), ".pdf")


def test_broken_pdf_does_not_raise(tmp_path, no_pymupdf):
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"not a pdf")
    assert extract.text_of(str(p), ".pdf").startswith("(")        # 読み取り失敗の印。例外は出さない


def test_without_any_pdf_library_the_text_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "fitz", None)
    monkeypatch.setattr(extract, "pypdf", None)
    monkeypatch.setattr(extract, "pypdfium2", None)
    p = tmp_path / "a.pdf"
    p.write_bytes(minimal_pdf("Hello"))
    assert extract.text_of(str(p), ".pdf") == ""                  # 判定を省くだけ。落ちない
    assert extract.pdf_page_png_b64(str(p)) is None


def test_scan_page_png_without_pymupdf(tmp_path, no_pymupdf):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    p = tmp_path / "a.pdf"
    p.write_bytes(minimal_pdf("x"))
    b64 = extract.pdf_page_png_b64(str(p), px=200)
    assert b64 and base64.b64decode(b64)[:8] == b"\x89PNG\r\n\x1a\n"


def test_image_is_shrunk_without_pymupdf(tmp_path, no_pymupdf):
    Image = pytest.importorskip("PIL.Image")
    p = tmp_path / "big.png"
    Image.new("RGB", (2000, 1000), "red").save(p)
    b64 = extract.image_b64(str(p), px=500)
    w, h = Image.open(io.BytesIO(base64.b64decode(b64))).size
    assert max(w, h) == 500 and (w, h) == (500, 250)


def test_small_image_is_not_enlarged(tmp_path, no_pymupdf):
    Image = pytest.importorskip("PIL.Image")
    p = tmp_path / "small.png"
    Image.new("RGBA", (100, 50), (0, 0, 255, 128)).save(p)
    b64 = extract.image_b64(str(p), px=500)
    assert Image.open(io.BytesIO(base64.b64decode(b64))).size == (100, 50)
