"""設定・プロンプト・評価データの置き場。`名前.local.拡張子` があればそちらを優先する。

公開してよい既定は config.json / prompts/ に置き、個人の中身（実書類の名前や固有名詞を含む設定・
few-shot・正解データ）は *.local.* に置く。*.local.* は .gitignore で除外している。
"""
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def local_variant(path: str) -> str:
    stem, ext = os.path.splitext(path)
    return f"{stem}.local{ext}"


def public(*rel: str) -> str:
    """HERE からの相対パス。`.local` 版は見ない（個人の中身を外部に送らないため、クラウドLLM用）。"""
    return os.path.join(HERE, *rel)


def resolve(*rel: str) -> str:
    """HERE からの相対パス。`.local` 版があればそれを返す。"""
    p = os.path.join(HERE, *rel)
    lp = local_variant(p)
    return lp if os.path.exists(lp) else p
