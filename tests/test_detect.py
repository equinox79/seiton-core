"""種類の検出器（dlorg/detect.py）のテスト。Magika は入れずに、未導入時の振る舞いと差し込み口を確かめる。"""
import sys
import types

import pytest

from dlorg import detect, rules

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.4\n" + b"x" * 20


@pytest.fixture(autouse=True)
def fresh_warnings():
    detect._warned.clear()


def make(tmp_path, files):
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    return str(tmp_path)


def cats(items):
    return {i.name: i.cat for i in items}


def test_default_is_extension_only(tmp_path):
    root = make(tmp_path, {"noext": PNG, "a.png": PNG})
    items, _ = rules.scan(root)
    assert cats(items) == {"noext": "other", "a.png": "image"}


def test_signature_detects_extensionless_files(tmp_path):
    root = make(tmp_path, {"noext": PNG, "scan": PDF, "mystery.xyz": PNG, "blob": b"hello world"})
    items, _ = rules.scan(root, detectors=detect.load({"detectors": ["signature"]}))
    assert cats(items) == {"noext": "image", "scan": "pdf", "mystery.xyz": "image", "blob": "other"}
    assert {i.name: i.ext for i in items}["noext"] == ""          # 拡張子は書き換えない


def test_known_extension_wins_over_content(tmp_path):
    root = make(tmp_path, {"note.txt": PNG})                        # 拡張子で決まるものは内容を見ない
    items, _ = rules.scan(root, detectors=detect.load({"detectors": ["signature"]}))
    assert cats(items) == {"note.txt": "text"}


def test_signature_ignores_short_bm_and_riff_kinds(tmp_path):
    sig = detect.Signature()
    p = tmp_path / "a"
    p.write_bytes(b"BM is a company")
    assert sig.detect(str(p)) is None
    p.write_bytes(b"BM" + b"\x00" * 4 + b"\x00\x00\x00\x00" + b"\x00" * 8)
    assert sig.detect(str(p)) == ".bmp"
    p.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")
    assert sig.detect(str(p)) == ".wav"
    p.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8)
    assert sig.detect(str(p)) == ".mp4"
    assert sig.detect(str(tmp_path / "missing")) is None


def test_unavailable_detector_is_skipped_once_with_a_notice(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "magika", None)               # import magika が失敗する状態
    cfg = {"detectors": ["magika", "signature", "nosuch"]}
    ds = detect.load(cfg)
    assert [d.name for d in ds] == ["signature"]                    # 使えるものだけで続ける
    err = capsys.readouterr().err
    assert "magika" in err and "nosuch" in err
    detect.load(cfg)
    assert capsys.readouterr().err == ""                            # 2回目は黙る


def test_magika_adapter_with_a_fake_module(monkeypatch, tmp_path):
    class Out:
        label = "jpeg"

    class Res:
        output = Out()

    class FakeMagika:
        def identify_path(self, p):
            return Res()

    monkeypatch.setitem(sys.modules, "magika", types.SimpleNamespace(Magika=FakeMagika))
    ds = detect.load({"detectors": ["magika"]})
    assert [d.name for d in ds] == ["magika"]
    root = make(tmp_path, {"photo": b"whatever"})
    items, _ = rules.scan(root, detectors=ds)
    assert cats(items) == {"photo": "image"}                        # jpeg → .jpg → image


@pytest.mark.parametrize("label,ext", [("png", ".png"), ("jpeg", ".jpg"), ("markdown", ".md"), ("pdf", ".pdf"),
                                       ("unknownlabel", None), ("", None), (None, None)])
def test_label_to_ext(label, ext):
    assert detect.label_to_ext(label) == ext


def test_broken_detector_falls_through_to_next():
    class Boom:
        name = "boom"

        def detect(self, path):
            raise RuntimeError

    class Good:
        name = "good"

        def detect(self, path):
            return ".png"

    assert isinstance(Boom(), detect.Detector)
    assert detect.detect_ext([Boom(), Good()], "x") == ".png"
    assert detect.detect_ext([], "x") is None
