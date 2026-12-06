"""ファイルの種類の検出器（任意）。標準ライブラリだけで動く。

拡張子で種類が決まらないファイル（拡張子なし・知らない拡張子＝種類が "other"）にだけ使い、
拡張子で決まったものは変えない。検出器は「内容を見て、拡張子（".png" など）を答える」だけの小さな部品。

  signature … 先頭のバイトで見分ける（PDF / 画像 / zip / 音声・動画の主なもの）。依存なし。
  magika    … Google の Magika（任意 extras: `pip install seiton-core[magika]`）。未導入なら黙って飛ばす。

設定（config.local.json）: `"detectors": ["signature"]`。既定は空（拡張子だけで決める＝従来どおり）。
先頭から順に試し、最初に答えたものを採る。使えない検出器は飛ばして、残りで続ける。
"""
from __future__ import annotations
import sys
from pathlib import Path
from typing import Callable, Protocol, runtime_checkable

from .messages import tr


@runtime_checkable
class Detector(Protocol):
    """内容から拡張子（小文字・ドット付き。例 ".png"）を答える。分からなければ None。例外は投げない。"""
    name: str

    def detect(self, path: str) -> str | None: ...


class Signature:
    """先頭のバイト列（マジックナンバー）で見分ける。誤判定を避けるため、はっきりしたものだけ。"""
    name = "signature"
    _HEAD = 64
    _TABLE: list[tuple[bytes, int, str]] = [   # (署名, 位置, 拡張子)
        (b"%PDF-", 0, ".pdf"),
        (b"\x89PNG\r\n\x1a\n", 0, ".png"),
        (b"\xff\xd8\xff", 0, ".jpg"),
        (b"GIF87a", 0, ".gif"),
        (b"GIF89a", 0, ".gif"),
        (b"BM", 0, ".bmp"),
        (b"II*\x00", 0, ".tif"),
        (b"MM\x00*", 0, ".tif"),
        (b"PK\x03\x04", 0, ".zip"),
        (b"7z\xbc\xaf\x27\x1c", 0, ".7z"),
        (b"Rar!\x1a\x07", 0, ".rar"),
        (b"\x1f\x8b", 0, ".gz"),
        (b"ID3", 0, ".mp3"),
        (b"fLaC", 0, ".flac"),
        (b"OggS", 0, ".ogg"),
        (b"MZ", 0, ".exe"),
    ]

    def detect(self, path: str) -> str | None:
        try:
            with open(path, "rb") as f:
                head = f.read(self._HEAD)
        except OSError:
            return None
        for sig, pos, ext in self._TABLE:
            if head[pos:pos + len(sig)] == sig:
                if ext == ".bmp" and not (len(head) >= 14 and head[6:10] == b"\x00\x00\x00\x00"):
                    continue                              # "BM" で始まるだけの文字列を画像にしない（BMP の予約領域は 0）
                return ext
        if head[:4] == b"RIFF" and len(head) >= 12:
            return {b"WAVE": ".wav", b"WEBP": ".webp", b"AVI ": ".avi"}.get(head[8:12])
        if len(head) >= 12 and head[4:8] == b"ftyp":
            return ".heic" if head[8:12] in (b"heic", b"heix", b"mif1") else ".mp4"
        return None


# Magika のラベル → 拡張子（ラベルが拡張子と同じ綴りのものは自動で ".<ラベル>" を試す）
_MAGIKA_ALIAS = {"jpeg": ".jpg", "markdown": ".md", "javascript": ".js", "python": ".py", "tiff": ".tif",
                 "pebin": ".exe", "ini": ".txt", "txt": ".txt", "shell": ".sh", "powershell": ".ps1"}


class MagikaDetector:
    """Magika（任意）。ONNX ランタイムを使うため重い。使えるかは `available()` で調べる。"""
    name = "magika"

    def __init__(self):
        self._m = None

    @staticmethod
    def available() -> tuple[bool, str]:
        try:
            import magika  # noqa: F401
        except Exception as e:
            return False, type(e).__name__
        return True, ""

    def detect(self, path: str) -> str | None:
        try:
            if self._m is None:
                from magika import Magika
                self._m = Magika()
            res = self._m.identify_path(Path(path))
            out = getattr(res, "output", None) or getattr(getattr(res, "prediction", None), "output", None)
            label = getattr(out, "label", None) or getattr(out, "ct_label", None)
        except Exception:
            return None
        return label_to_ext(label)


def label_to_ext(label) -> str | None:
    from .rules import EXT2CAT
    if not label or not isinstance(label, str):
        return None
    ext = _MAGIKA_ALIAS.get(label) or "." + label
    return ext if ext in EXT2CAT else None


# 名前 → (検出器を作る関数, 使えるか調べる関数)
REGISTRY: dict[str, tuple[Callable[[], Detector], Callable[[], tuple[bool, str]]]] = {
    "signature": (Signature, lambda: (True, "")),
    "magika": (MagikaDetector, MagikaDetector.available),
}
_warned: set[str] = set()


def load(cfg) -> list[Detector]:
    """config の "detectors" から検出器を作る。未知の名前・使えないものは（1回だけ知らせて）飛ばす。"""
    out: list[Detector] = []
    for name in (cfg or {}).get("detectors") or []:
        entry = REGISTRY.get(name)
        ok, why = entry[1]() if entry else (False, "unknown")
        if not ok:
            if name not in _warned:
                _warned.add(name)
                print(tr("detect.skipped", name=name, why=why), file=sys.stderr)
            continue
        out.append(entry[0]())
    return out


def detect_ext(detectors, path: str) -> str | None:
    """先頭から順に試し、最初に答えた拡張子を返す。検出器の例外は無視して次へ。"""
    for d in detectors or ():
        try:
            ext = d.detect(path)
        except Exception:
            ext = None
        if ext:
            return ext
    return None
