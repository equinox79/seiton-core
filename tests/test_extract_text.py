"""本文の取り出しの結果（content）と文字コード（#27）。PDF のライブラリが無くても動く部分。"""
from dlorg import api, extract, rules


def _read(tmp_path, data: bytes, ext=".txt", limit=900):
    p = tmp_path / ("f" + ext)
    p.write_bytes(data)
    return extract.read(str(p), ext, limit)


def test_truncated_utf8_is_not_misread_as_cp932(tmp_path):
    # 読む量の上限（limit*4 バイト）が3バイト文字の途中に当たっても、cp932 と取り違えて文字化けさせない
    text, info = _read(tmp_path, ("請求書のお知らせ" * 50).encode("utf-8"), limit=10)
    assert text == "請求書のお知らせ請求" and info == {"status": "text", "encoding": "utf-8"}


def test_truncated_cp932(tmp_path):
    text, info = _read(tmp_path, ("a" + "漢" * 30).encode("cp932"), limit=5)
    assert text == "a漢漢漢漢" and info["encoding"] == "cp932"


def test_utf16_with_and_without_bom(tmp_path):
    assert _read(tmp_path, "﻿住民票の写し".encode("utf-16-le"))[0] == "住民票の写し"
    assert _read(tmp_path, "﻿領収書".encode("utf-16-be"))[1]["encoding"] == "utf-16-be"
    text, info = _read(tmp_path, "Invoice 2024-01-31 total".encode("utf-16-le"))
    assert text == "Invoice 2024-01-31 total" and info["encoding"] == "utf-16-le"


def test_utf8_bom_is_dropped(tmp_path):
    text, info = _read(tmp_path, b"\xef\xbb\xbf" + "名前,金額".encode("utf-8"), ".csv")
    assert text == "名前,金額" and info["encoding"] == "utf-8-sig"


def test_statuses(tmp_path):
    assert _read(tmp_path, b"")[1]["status"] == extract.EMPTY
    assert _read(tmp_path, b"\x00\x01", ".bin") == ("", {"status": extract.UNSUPPORTED})
    text, info = _read(tmp_path, b"not a zip", ".docx")
    assert text.startswith("(") and info == {"status": extract.ERROR, "reason": "broken"}
    assert extract.read(str(tmp_path / "missing.txt"), ".txt")[1] == {"status": extract.ERROR, "reason": "io"}


def test_pdf_without_a_reader_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "fitz", None)
    monkeypatch.setattr(extract, "pypdf", None)
    assert _read(tmp_path, b"%PDF-1.4", ".pdf") == ("", {"status": extract.UNAVAILABLE, "reason": "pypdf"})


def test_formats_lists_what_can_be_read():
    f = extract.formats()
    assert ".docx" in f["office"] and ".txt" in f["text"] and f["ocr"] is False
    assert "cp932" in f["encodings"]


def test_plan_entries_carry_content(tmp_path, tmp_path_factory):
    (tmp_path / "memo.txt").write_bytes("会議メモ 2024年5月".encode("cp932"))
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8\xff")
    (tmp_path / "app.exe").write_bytes(b"MZ")
    (tmp_path / "broken.xlsx").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.txt").write_text("x", encoding="utf-8")
    cfg = api.load_config(rules.__file__.replace("rules.py", "data/config.json"))
    plan = api.plan(str(tmp_path), "mock", cfg=cfg, out_dir=str(tmp_path_factory.mktemp("out")))
    by = {e["path"]: e for e in plan["entries"]}
    assert by["memo.txt"]["content"] == {"status": "text", "encoding": "cp932"}
    assert by["photo.jpg"]["content"] == {"status": "image"}
    assert by["app.exe"]["content"] == {"status": "unsupported"}
    assert by["broken.xlsx"]["content"] == {"status": "error", "reason": "broken"}
    assert "content" not in by["sub/a.txt"]                       # フォルダの中のものは読まない
