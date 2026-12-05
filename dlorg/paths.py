"""設定・プロンプト・評価データの置き場。

公開してよい既定（config.json / prompts/ / eval/gold.jsonl）は **パッケージの中（dlorg/data/）** にあり、
`pip install .` でも PyInstaller の exe でも一緒に配られる。

個人の中身（実書類の名前や固有名詞を含む設定・few-shot・正解データ）は `名前.local.拡張子` に置く。
`*.local.*` は .gitignore で除外され、**配布物には入らない**。探す場所は次の順（最初に見つかったもの）:
  1. 環境変数 SEITON_HOME の中
  2. リポジトリ直下（git clone して開発しているときだけ）
  3. ユーザーフォルダ（Windows は %LOCALAPPDATA%\\Seiton-core、それ以外は ~/.local/share/seiton-core）
どの場所でも中の並びは同じ（config.local.json / prompts/system.local.md / eval/gold.local.jsonl …）。
出力（out/）の既定の場所も同じ考え方: SEITON_HOME/out、clone 時はリポジトリ直下の out/、インストール時はユーザーフォルダの out/。
"""
import os
import sys

PKG = os.path.dirname(os.path.abspath(__file__))          # dlorg/
DATA = os.path.join(PKG, "data")                          # 同梱の公開データ
ROOT = os.path.dirname(PKG)                               # clone 時のリポジトリ直下
HERE = ROOT                                               # 互換用の別名
FROZEN = bool(getattr(sys, "frozen", False))              # PyInstaller の exe


def is_checkout() -> bool:
    """git clone したリポジトリから動いているか（pip install / exe ではない）。"""
    return (not FROZEN and os.path.exists(os.path.join(ROOT, "pyproject.toml"))
            and os.path.exists(os.path.join(ROOT, "organize.py")))


def user_home() -> str:
    """インストール時の個人用ファイルと出力の置き場（SEITON_HOME があればそれ）。"""
    env = os.environ.get("SEITON_HOME")
    if env:
        return env
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Seiton-core")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                        "seiton-core")


def local_bases() -> list[str]:
    bases = []
    if os.environ.get("SEITON_HOME"):
        bases.append(os.environ["SEITON_HOME"])
    if is_checkout():
        bases.append(ROOT)
    bases.append(user_home())
    return list(dict.fromkeys(bases))


def out_dir() -> str:
    """出力（HTML・CSV・キャッシュ・ログ）の既定の場所。"""
    if os.environ.get("SEITON_HOME"):
        return os.path.join(os.environ["SEITON_HOME"], "out")
    return os.path.join(ROOT if is_checkout() else user_home(), "out")


def self_dirs() -> list[str]:
    """走査から除外する「このツール自身のフォルダ」（ダウンロードの中に置いてあっても整理しない）。"""
    if is_checkout():
        return [ROOT]
    if FROZEN:
        return [os.path.dirname(os.path.abspath(sys.executable))]
    return []


def local_variant(path: str) -> str:
    stem, ext = os.path.splitext(path)
    return f"{stem}.local{ext}"


def locale_dir(lang: str | None) -> str | None:
    """同梱の言語別データ（dlorg/data/locales/<言語>/）。既定の ja（と未指定）は None（dlorg/data 直下を使う）。"""
    if not lang or lang == "ja":
        return None
    d = os.path.join(DATA, "locales", lang)
    return d if os.path.isdir(d) else None


def public(*rel: str, lang: str | None = None) -> str:
    """同梱の公開データ。`.local` 版は見ない（個人の中身を外部に送らないため、クラウドLLM用）。
    lang を渡すと、その言語用の同梱データ（locales/<言語>/）があればそちらを返す。"""
    d = locale_dir(lang)
    if d and os.path.exists(os.path.join(d, *rel)):
        return os.path.join(d, *rel)
    return os.path.join(DATA, *rel)


def local_file(*rel: str) -> str | None:
    """個人用（`.local`）のファイルがあればそのパス。無ければ None。"""
    for base in local_bases():
        p = local_variant(os.path.join(base, *rel))
        if os.path.exists(p):
            return p
    return None


def resolve(*rel: str, lang: str | None = None) -> str:
    """個人用（`.local`）があればそれ、無ければ同梱の公開データ（lang があればその言語用）。"""
    return local_file(*rel) or public(*rel, lang=lang)
