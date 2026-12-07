"""キーワード辞書（`theme_keywords`）の点検（#22 の作成支援）。読み取りだけで、LLM は使わない。何も動かさない。

対象フォルダの実ファイルに今の辞書を当てて、次を返す。
- キーワードごとの当たり（ファイル名・パスで何件、本文で何件、例）と、どれにも当たらないキーワード
- パスが複数のテーマに当たったファイル（上にあるテーマが勝つ。順番に頼っている箇所）
- ルールで決まらなかったファイルの名前によく出る語（キーワードの候補。辞書に足すかは人が決める）

判定そのものは `rules.keyword_theme` と同じ（パスで決まればそれ、本文は2語以上の一致で最多のテーマ）。
"""
from __future__ import annotations

import collections
import os
import re
import unicodedata

from . import api, detect, extract, paths, rules

SCHEMA_VERSION = 1
EXAMPLES = 3


def split_keywords(pattern: str) -> list[str]:
    """正規表現を、一番外側の `|` で分けたキーワードの並びにする。先頭の `(?i)` などのフラグは各キーワードに付け直す
    （分けたあとも、それぞれ単独で元と同じ意味で当たるように）。"""
    flags = ""
    m = re.match(r"\(\?[aiLmsux]+\)", pattern)
    if m:
        flags, pattern = m.group(0), pattern[m.end():]
    parts, cur, depth, in_class, esc = [], [], 0, False, False
    for ch in pattern:
        if esc:
            cur.append(ch); esc = False
            continue
        if ch == "\\":
            cur.append(ch); esc = True
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append("".join(cur)); cur = []
            continue
        cur.append(ch)
    parts.append("".join(cur))
    return [flags + p for p in parts if p]


_RUNS = re.compile(r"[一-鿿々]{2,}|[゠-ヿー]{3,}|[A-Za-z][A-Za-z0-9]{2,}")


def name_words(name: str) -> set[str]:
    """ファイル名から、キーワードになりうる語（漢字2字以上・カタカナ3字以上・英字3字以上の連なり）。ひらがなと記号・数字は区切り。"""
    stem = unicodedata.normalize("NFC", os.path.splitext(name)[0])
    return {w.lower() if w.isascii() else w for w in _RUNS.findall(stem)}


def check(root: str, cfg: dict | None = None, *, options: dict | None = None, suggest: int = 30) -> dict:
    """対象フォルダで辞書を点検した結果（JSON にできる dict）。"""
    cfg = cfg or api.load_config()
    root = os.path.abspath(root)
    options = options or api.target_options(cfg, root)
    items, _dirs = rules.scan(root, exclude=paths.self_dirs() + api._own_dirs(cfg, root),
                              keep_ext=options["keep_ext"], keep_folders=options["keep_folders"],
                              exclude_folders=options.get("exclude_folders", []), detectors=detect.load(cfg))
    texts = {}
    for it in items:
        if it.depth == 0 and (it.cat in ("pdf", "office", "text") or it.ext == ".zip"):
            texts[it.rel] = extract.read(os.path.join(root, it.rel), it.ext, cfg["llm"]["text_chars"])[0]

    themes = cfg["theme_keywords"]
    kws = {t: [(k, re.compile(k)) for k in split_keywords(p)] for t, p in themes.items()}
    stats = {t: {k: {"keyword": k, "path_hits": 0, "text_hits": 0, "examples": []} for k, _ in ks}
             for t, ks in kws.items()}
    by = collections.Counter()
    per_theme = {t: {"path_files": 0, "text_files": 0} for t in themes}
    overlaps, undecided = [], []
    sensitive = rules.roles(cfg)["sensitive"]
    for it in items:
        path = it.rel.replace(os.sep, "/")
        text = texts.get(it.rel, "")
        for t, ks in kws.items():
            for k, rx in ks:
                s = stats[t][k]
                in_path, in_text = bool(rx.search(path)), bool(text and rx.search(text))
                s["path_hits"] += in_path
                s["text_hits"] += in_text
                if (in_path or in_text) and len(s["examples"]) < EXAMPLES:
                    s["examples"].append(path)
        if re.search(cfg["photo_zip_pattern"], it.name):
            by["photo_zip"] += 1
            continue
        on_path = [t for t, p in themes.items() if re.search(p, path)]
        if len(on_path) > 1:
            overlaps.append({"path": path, "themes": on_path, "chosen": on_path[0]})
        if on_path:
            by["path"] += 1
            per_theme[on_path[0]]["path_files"] += 1
            continue
        if text:
            hits = {t: len(re.findall(p, text)) for t, p in themes.items()}
            best = max(hits, key=hits.get)
            if hits[best] >= 2 or (best == sensitive and hits[best] >= 1):
                by["text"] += 1
                per_theme[best]["text_files"] += 1
                continue
        if rules.MEDIA_ROLE.get(it.cat):
            by["media"] += 1
            continue
        by["undecided"] += 1
        undecided.append(it)

    # 候補：決まらなかったファイルの名前に、2件以上で出る語（もう辞書に当たる語と、意味のない名前の語は除く）。
    meaningless = re.compile(cfg["meaningless_name_pattern"])
    seen = collections.defaultdict(list)
    for it in undecided:
        for w in name_words(it.name):
            if meaningless.match(w) or any(re.search(p, w) for p in themes.values()):
                continue
            seen[w].append(it.rel.replace(os.sep, "/"))
    words = sorted(((w, rels) for w, rels in seen.items() if len(rels) >= 2), key=lambda x: (-len(x[1]), x[0]))
    return {
        "schema_version": SCHEMA_VERSION,
        "root": root,
        "files": len(items),
        "decided": {k: by[k] for k in ("path", "text", "media", "photo_zip", "undecided")},
        "themes": [{"theme": t, **per_theme[t], "keywords": list(stats[t].values())} for t in themes],
        "unused": [{"theme": t, "keyword": k} for t in themes for k, s in stats[t].items()
                   if not s["path_hits"] and not s["text_hits"]],
        "overlaps": overlaps,
        "suggestions": [{"word": w, "files": len(r), "examples": r[:EXAMPLES]} for w, r in words[:suggest]],
    }
