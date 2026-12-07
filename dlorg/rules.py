"""LLMを使わない部分：走査・重複検出・ルール判定・命名の正規化。ファイルには一切触れない。"""
from __future__ import annotations
import collections, datetime, hashlib, os, re, time
from dataclasses import dataclass, field

from .messages import tr

CATS = {
    "installer": {".exe", ".msi", ".msix", ".appx", ".appxbundle", ".dmg", ".pkg", ".apk"},
    "archive": {".zip", ".7z", ".rar", ".lzh", ".tar", ".gz", ".tgz", ".xz", ".bz2", ".cab"},
    "disk_image": {".iso", ".img", ".vhd", ".vhdx", ".vmdk", ".ova"},
    "pdf": {".pdf"},
    "office": {".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".ppt", ".pptx", ".csv", ".odt", ".ods", ".rtf"},
    "text": {".txt", ".md", ".json", ".xml", ".yaml", ".yml", ".log", ".html", ".htm", ".mhtml", ".eml", ".ics", ".vcf"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".tif", ".tiff", ".avif", ".jfif"},
    "raw": {".arw", ".cr3", ".nef", ".dng", ".raf"},
    "video": {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".webm", ".m4v", ".mts"},
    "audio": {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg"},
    "font": {".ttf", ".otf", ".woff", ".woff2"},
    "code": {".py", ".js", ".ts", ".ps1", ".bat", ".sh", ".reg", ".css"},
    "partial": {".crdownload", ".part", ".tmp", ".download", ".partial", ".ダウンロード"},
}
EXT2CAT = {e: c for c, s in CATS.items() for e in s}
# 種類 → 役割（役割名の実体は config の roles。言語ごとに変わる）
MEDIA_ROLE = {"image": "photo", "raw": "photo", "video": "photo", "audio": "photo",
              "installer": "it", "disk_image": "it", "font": "it", "code": "it"}
DEFAULT_ROLES = {"photo": "写真・画像", "it": "PC・IT・ソフト", "sensitive": "機密・認証情報", "other": "その他", "photo_kind": "写真"}


def roles(cfg) -> dict:
    """コード側が特別扱いするテーマ名・種類名（config の "roles"。無い項目は日本語の既定）。"""
    return {**DEFAULT_ROLES, **((cfg or {}).get("roles") or {})}
DRIVER_EXT = {".inf", ".cat", ".sys", ".dll", ".dl_", ".ch_", ".in_", ".da_", ".ex_", ".dsi", ".cab"}
COPYSUF = re.compile(r" \((\d{1,3})\)(?=\.[^.]+$)")
NOTION = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_(.+)$")


@dataclass
class Item:
    rel: str
    name: str
    ext: str
    cat: str
    size: int
    mtime: float
    depth: int
    top: str
    sha256: str = ""
    theme: str = ""
    year: str = ""
    verdict: str = "残す"
    reasons: list = field(default_factory=list)
    new_name: str = ""
    name_source: str = ""
    needs_llm: bool = False
    meaningless: bool = False
    llm: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    content: dict = field(default_factory=dict)

    @property
    def date_str(self):
        return datetime.datetime.fromtimestamp(self.mtime).strftime("%Y-%m-%d")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _folder_excluder(patterns):
    """exclude_folders：対象からの相対パス（/ 区切り。大文字小文字を区別しない。* ? 可）に合うフォルダは、中身ごと走査しない。"""
    pats = [p.replace("\\", "/").strip("/").lower() for p in patterns if p and p.strip("/\\")]
    if not pats:
        return lambda rel: False
    import fnmatch
    return lambda rel: any(fnmatch.fnmatchcase(rel.replace("\\", "/").lower(), p) for p in pats)


def scan(root: str, exclude=(), keep_ext=(), keep_folders=False, detectors=(), exclude_folders=()) -> tuple[list[Item], dict]:
    """exclude: 走査しないフォルダ（このツール自身など）。
    detectors: 拡張子で種類が決まらない（"other" の）ファイルだけ、内容から種類を調べる（dlorg/detect.py）。拡張子はそのまま。
    keep_ext: この拡張子のファイルは計画に載せない（ショートカットなど。動かさない）。フォルダの中身としては数える。
    keep_folders: True なら対象直下のフォルダには入らない（フォルダごと触らない。デスクトップ向け）。
    exclude_folders: この名前（対象からの相対パス。* ? 可）のフォルダには入らない（アプリやゲームのデータ置き場など。ドキュメント向け）。"""
    items, dirs = [], {}
    ex = {os.path.normcase(os.path.abspath(e)) for e in exclude}
    keep = {e.lower() for e in keep_ext}
    skip_dir = _folder_excluder(exclude_folders)
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if os.path.normcase(os.path.abspath(os.path.join(dp, d))) not in ex
                  and not skip_dir(os.path.relpath(os.path.join(dp, d), root))]
        reld = os.path.relpath(dp, root)
        if keep_folders and reld == ".":
            dns[:] = []
        if reld != ".":
            dirs[reld] = 0
        for fn in fns:
            if fn.lower() in ("desktop.ini", "thumbs.db"):
                continue
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            rel = os.path.relpath(p, root)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in keep:
                cat = EXT2CAT.get(ext, "other")
                if cat == "other" and detectors:
                    from .detect import detect_ext
                    cat = EXT2CAT.get(detect_ext(detectors, p) or "", "other")
                items.append(Item(rel, fn, ext, cat, st.st_size, st.st_mtime,
                                  rel.count(os.sep), rel.split(os.sep)[0]))
            d = reld
            while d and d != ".":
                dirs[d] = dirs.get(d, 0) + 1
                d = os.path.dirname(d)
    # 並びはパス順に固定する（os.walk の順は OS・ファイルシステムで違う。進捗・中断・同点の判定が揺れないように）
    items.sort(key=lambda i: i.rel.replace(os.sep, "/"))
    # 重複：サイズが同じものだけハッシュ
    by_size = collections.defaultdict(list)
    for it in items:
        if it.size > 0:
            by_size[it.size].append(it)
    for group in by_size.values():
        if len(group) > 1:
            for it in group:
                try:
                    it.sha256 = sha256(os.path.join(root, it.rel))
                except OSError:
                    pass
    return items, dirs


def scan_files(root: str, rels, detectors=()) -> list[Item]:
    """選んだファイルだけの Item（scan の代わり。フォルダは歩かない）。rels は root からの相対パス（存在するファイル）。
    指紋（SHA-256）は全件で計算する（数件なので安い。apply の鮮度確認が中身まで効く）。"""
    items = []
    for rel in rels:
        p = os.path.join(root, rel)
        st = os.stat(p)
        fn = os.path.basename(rel)
        ext = os.path.splitext(fn)[1].lower()
        cat = EXT2CAT.get(ext, "other")
        if cat == "other" and detectors:
            from .detect import detect_ext
            cat = EXT2CAT.get(detect_ext(detectors, p) or "", "other")
        it = Item(rel, fn, ext, cat, st.st_size, st.st_mtime, rel.count(os.sep), rel.split(os.sep)[0])
        if st.st_size > 0:
            it.sha256 = sha256(p)
        items.append(it)
    items.sort(key=lambda i: i.rel.replace(os.sep, "/"))
    return items


def date_from_name(n: str):
    m = re.match(r"^((?:19|20)\d{2})[-_.年]?(\d{1,2})[-_.,月]?(\d{1,2})(?!\d)", n)
    if m:
        y, mo, d = map(int, m.groups())
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", m.end()
    m = re.match(r"^(\d{2})\.(\d{1,2})\.(\d{1,2})(?!\d)", n)
    if m:
        y, mo, d = map(int, m.groups())
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"20{y:02d}-{mo:02d}-{d:02d}", m.end()
    m = re.match(r"^([12]\d)(\d{2})(\d{2})(?=[_\s-])", n)
    if m:
        y, mo, d = map(int, m.groups())
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"20{y:02d}-{mo:02d}-{d:02d}", m.end()
    return None, 0


def year_of(it: Item) -> str:
    d, _ = date_from_name(it.name)
    if d:
        return d[:4]
    m = re.search(r"(?<!\d)(20[12]\d)(?!\d)", it.name)
    if m:
        return m.group(1)
    m = re.search(r"令和\s*(\d+)", it.name)
    if m:
        return str(2018 + int(m.group(1)))
    return datetime.datetime.fromtimestamp(it.mtime).strftime("%Y")


def keyword_theme(cfg, it: Item, text: str = "") -> str:
    """ファイル名（パス）で決まればそれを優先。本文は「一番多く当たったテーマ」を採用（1語の偶然一致を避ける）。"""
    if re.search(cfg["photo_zip_pattern"], it.name):
        return roles(cfg)["photo"]
    path = it.rel.replace(os.sep, "/")
    for theme, pat in cfg["theme_keywords"].items():
        if re.search(pat, path):
            return theme
    if text:
        hits = {t: len(re.findall(pat, text)) for t, pat in cfg["theme_keywords"].items()}
        best = max(hits, key=hits.get)
        if hits[best] >= 2 or (best == roles(cfg)["sensitive"] and hits[best] >= 1):
            return best
    role = MEDIA_ROLE.get(it.cat)
    return roles(cfg)[role] if role else ""     # "" = ルールでは決まらない


def sanitize(name: str, ext: str = "") -> str:
    if ext and name.lower().endswith(ext.lower()):
        name = name[: -len(ext)]
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip(" .")
    name = re.sub(r"_+", "_", name)
    return name[:120]


def normalize_name(it: Item, existing_lower: set) -> tuple[str, str]:
    """ルールだけで決まる改名（ブラウザ連番の除去、先頭日付の統一、Notion接頭辞の除去）。"""
    n, why = it.name, []
    m = NOTION.match(n)
    if m:
        n = m.group(1); why.append(tr("why.notion"))
    if COPYSUF.search(n):
        cand = COPYSUF.sub("", n)
        if cand.lower() not in existing_lower:
            n = cand; why.append(tr("why.copy_suffix"))
    d, end = date_from_name(n)
    if d and end:
        rest = n[end:].lstrip("_ 　-")
        norm = f"{d}{rest}" if rest[:1] in (".", "～", "~") else f"{d}_{rest}"
        if norm != n:
            n = norm; why.append(tr("why.date_prefix"))
    return (n, tr("why.join").join(why)) if n != it.name else ("", "")


def luhn_ok(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        s += d
        alt = not alt
    return s % 10 == 0


def has_card_number(text: str) -> bool:
    """16桁前後の数字列のうち、カード番号の検査式（Luhn）に合うものだけを数える。ただの通し番号は拾わない。"""
    for m in re.finditer(r"(?<!\d)(?:\d[ -]?){13,18}\d(?!\d)", text):
        digits = re.sub(r"\D", "", m.group(0))
        if 14 <= len(digits) <= 16 and digits[0] in "3456" and len(set(digits)) > 3 and luhn_ok(digits):
            return True
    return False


def is_driver_dir(path_items: list[Item]) -> bool:
    if len(path_items) < 3:
        return False
    hit = sum(1 for i in path_items if i.ext in DRIVER_EXT)
    return hit / len(path_items) >= 0.4


def apply_rules(cfg, root: str, items: list[Item], dirs: dict, snippets: dict | None = None):
    snippets = snippets or {}
    R = cfg["rules"]
    RL = roles(cfg)
    existing_lower = {i.name.lower() for i in items if i.depth == 0}
    top_dirs = {d for d in dirs if os.sep not in d}
    by_top = collections.defaultdict(list)
    for i in items:
        if i.depth > 0:
            by_top[i.top].append(i)
    driver_dirs = {d for d in top_dirs if is_driver_dir(by_top[d])}
    saved_page_dirs = {d for d in top_dirs if d.endswith("_files")}

    # 重複：残す側を決める（(n)なし → 浅い → 古い → 短いパス）
    groups = collections.defaultdict(list)
    for i in items:
        if i.sha256:
            groups[i.sha256].append(i)
    dup_keep = {}
    for g in groups.values():
        if len(g) > 1:
            keep = min(g, key=lambda x: (bool(COPYSUF.search(x.name)), x.depth, x.mtime, len(x.rel)))
            for x in g:
                if x is not keep:
                    dup_keep[x.rel] = keep.rel

    # インストーラの旧版
    def app_key(n):
        return re.split(r"[-_ .]?v?\d", COPYSUF.sub("", n), 1)[0].lower()
    inst = collections.defaultdict(list)
    for i in items:
        if i.cat == "installer":
            inst[app_key(i.name)].append(i)
    superseded = set()
    for v in inst.values():
        if len(v) > 1:
            newest = max(v, key=lambda x: x.mtime)
            superseded |= {x.rel for x in v if x is not newest}

    sens_words = re.compile(cfg["sensitive_content_patterns"][1], re.I)
    now = time.time()
    for it in items:
        text = snippets.get(it.rel, "")
        it.theme = keyword_theme(cfg, it, text)
        it.year = year_of(it)
        age = (now - it.mtime) / 86400
        if it.rel in dup_keep:
            it.verdict = "削除候補"; it.reasons.append(tr("why.dup", keep=dup_keep[it.rel].replace(os.sep, "/")))
        elif it.cat == "partial":
            it.verdict = "削除候補"; it.reasons.append(tr("why.partial"))
        elif it.rel in superseded:
            it.verdict = "削除候補"; it.reasons.append(tr("why.newer_version"))
        elif it.cat == "installer" and age > R["installer_stale_days"]:
            it.verdict = "削除候補"; it.reasons.append(tr("why.old_installer", days=R["installer_stale_days"]))
        elif it.depth > 0 and it.top in driver_dirs:
            it.verdict = "削除候補"; it.reasons.append(tr("why.driver_folder", top=it.top))
        elif it.depth > 0 and it.top in saved_page_dirs:
            it.verdict = "削除候補"; it.reasons.append(tr("why.web_page_files"))
        elif it.depth == 0 and it.cat == "archive" and os.path.splitext(it.name)[0] in top_dirs \
                and dirs.get(os.path.splitext(it.name)[0], 0) > 0:
            it.verdict = "要確認"; it.reasons.append(tr("why.extracted_twin"))
        if text and (sens_words.search(text) or has_card_number(text)):
            it.theme = RL["sensitive"]
        if it.theme in R["never_delete_themes"] and it.verdict == "削除候補" and it.rel not in dup_keep:
            it.verdict = "残す"; it.reasons.append(tr("why.important_kept"))
        if it.theme == RL["sensitive"]:
            it.reasons.append(tr("why.secrets"))
        # 改名（ルール分）
        if it.depth == 0 and it.verdict != "削除候補" and not re.search(cfg["photo_zip_pattern"], it.name) \
                and it.cat not in ("image", "raw", "video", "audio"):
            nn, why = normalize_name(it, existing_lower)
            if nn:
                it.new_name, it.name_source = sanitize(nn), "ルール"
                it.reasons.append(why)
        # LLMに回すか
        meaningless = bool(re.search(cfg["meaningless_name_pattern"], it.name))
        it.meaningless = meaningless
        if it.depth == 0 and it.verdict != "削除候補":
            if it.cat in R["llm_file_types"] and (not it.theme or meaningless):
                it.needs_llm = True
            if it.cat in R["llm_image_types"] and meaningless:
                it.needs_llm = True      # --images 指定時のみ実際に送る
    # 空フォルダ・仮名フォルダは行として追加
    extra = []
    for d in sorted(top_dirs):
        if dirs.get(d, 0) == 0:
            extra.append(("削除候補", d, tr("why.empty_folder")))
        elif d.startswith("新しいフォルダー") or d.lower().startswith("new folder"):
            extra.append(("要確認", d, tr("why.placeholder_folder")))
    return extra


UNSURE = re.compile(r"内容未確認|内容不明|確認不可|判読不可|^不明|_不明|不明ファイル")

# ---------- 提案名の裏取り（#25）：LLM が付けた日付・語が本文に実在するか ----------
EVIDENCE_MIN_TEXT = 20          # これより短い本文（画像・スキャン PDF など）は照合しない（checked: false）
EVIDENCE_MAX_TERMS = 8
EVIDENCE_CONTEXT = 15           # 抜き出す前後の文字数
_TERM_SPLIT = re.compile(r"[\s_・/／、。,，()（）「」『』【】\[\]〔〕<>＜＞~〜～|:：;；!！?？+＋&＆-]+")
_TERM_NUMERIC = re.compile(r"[0-9\-./年月日]+")


def _fold(s: str) -> str:
    """照合用の正規化。全角英数記号（U+FF01–FF5E）を半角に、A–Z を小文字にする。1文字は1文字のまま（位置がずれない）。"""
    out = []
    for c in s:
        o = ord(c)
        if 0xFF01 <= o <= 0xFF5E:
            o -= 0xFEE0
        if 0x41 <= o <= 0x5A:
            o += 0x20
        out.append(chr(o))
    return "".join(out)


def _excerpt(text: str, start: int, end: int) -> str:
    s = text[max(0, start - EVIDENCE_CONTEXT):end + EVIDENCE_CONTEXT]
    return re.sub(r"\s+", " ", s).strip()


def _date_regexes(value: str) -> list[str]:
    """YYYY-MM[-DD] が本文に書かれうる形（西暦・令和・平成、区切り - / . 年 月）。照合は _fold 後の本文に対して行う。"""
    parts = [int(x) for x in value.split("-")]
    y, m = parts[0], parts[1]
    d = parts[2] if len(parts) > 2 else None
    years = [str(y)]
    if y >= 2019:
        r = y - 2018
        years += [f"令和\\s*{r}", f"r\\s*{r}"] + (["令和\\s*元"] if r == 1 else [])
    if 1989 <= y <= 2019:
        h = y - 1988
        years += [f"平成\\s*{h}", f"h\\s*{h}"] + (["平成\\s*元"] if h == 1 else [])
    full = "(?<![0-9a-z])(?:" + "|".join(years) + f")\\s*[-/.年]\\s*0?{m}"
    if d is None:
        return [full + "(?![0-9])"]
    return [full + f"\\s*[-/.月]\\s*0?{d}(?![0-9])",
            f"(?<![0-9]){y:04d}{m:02d}{d:02d}(?![0-9])",          # 20240301
            f"(?<![0-9])0?{m}\\s*月\\s*0?{d}\\s*日"]     # 年の無い「5月12日」（年は前後の文脈から）


def title_terms(title: str) -> list[str]:
    """提案名の語（区切りで分けた2文字以上。数字・日付だけのものは除く。重複なし・最大8語）。"""
    out, seen = [], set()
    for seg in _TERM_SPLIT.split(title or ""):
        key = _fold(seg)
        if len(seg) < 2 or _TERM_NUMERIC.fullmatch(key):
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(seg)
        if len(out) >= EVIDENCE_MAX_TERMS:
            break
    return out


def name_evidence(title: str, date: str | None, text: str) -> dict:
    """LLM の提案名の根拠。本文（text）に、提案の日付（YYYY-MM[-DD]）と語が実在するかをコードで確かめる。
    本文が短い（画像・スキャン）なら {"checked": False}。見つかったものは位置（本文の何文字目か）と前後の抜き出し付き。"""
    if len((text or "").strip()) < EVIDENCE_MIN_TEXT:
        return {"checked": False}
    ft = _fold(text)
    ev = {"checked": True, "date": None, "terms": []}
    if date:
        hit = None
        for pat in _date_regexes(date):
            hit = re.search(pat, ft)
            if hit:
                break
        ev["date"] = ({"value": date, "found": True, "offset": hit.start(), "excerpt": _excerpt(text, hit.start(), hit.end())}
                      if hit else {"value": date, "found": False})
    for t in title_terms(title):
        k = ft.find(_fold(t))
        ev["terms"].append({"text": t, "found": True, "offset": k, "excerpt": _excerpt(text, k, k + len(t))}
                           if k >= 0 else {"text": t, "found": False})
    return ev


def finalize(items: list[Item], cfg=None, snippets: dict | None = None):
    """LLM結果を取り込み、最終の提案フォルダ・提案名を確定。同じ提案名は _2, _3 … を付けて区別する。
    cfg を渡すと、役割名（roles）と unsure_title_pattern を設定から読む（省略時は日本語の既定）。
    snippets（相対パス → 本文）を渡すと、LLM の提案名の日付・語を本文と照合し、evidence と理由に残す（#25。名前は変えない）。"""
    RL = roles(cfg)
    unsure = re.compile((cfg or {}).get("unsure_title_pattern") or UNSURE.pattern)
    snippets = snippets or {}
    for it in items:
        L = it.llm or {}
        lt = L.get("theme")
        if lt and not it.theme:
            it.theme = lt
        elif lt and it.theme == RL["photo"] and L.get("kind") != RL["photo_kind"] and lt not in (RL["photo"], RL["other"]):
            it.theme = lt            # 書類の写真・スクリーンショットは中身のテーマへ
        if lt == RL["sensitive"]:
            it.theme = RL["sensitive"]
        elif L.get("is_sensitive") and it.theme != RL["sensitive"]:
            it.reasons.append(tr("why.personal"))
        title = (L.get("title") or "").strip()
        if title and not it.new_name and it.meaningless:
            if unsure.search(title) or float(L.get("confidence") or 0) < 0.3:
                it.reasons.append(tr("why.llm_unsure"))
            else:
                title = sanitize(title, it.ext)
                date = (L.get("doc_date") or "").strip()
                if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", date):
                    it.new_name = f"{date}_{title}{it.ext}"
                    it.year = date[:4]
                else:
                    it.new_name = f"{title}{it.ext}"
                    date = ""
                it.name_source = "LLM"
                it.evidence = name_evidence((L.get("title") or "").strip(), date or None, snippets.get(it.rel, ""))
                if it.evidence["checked"]:
                    # 理由に書くのは日付だけ（語は「運動会のお知らせ」のような言い換えが多く、見つからないのが普通。evidence に残す）
                    if it.evidence["date"] and not it.evidence["date"]["found"]:
                        it.reasons.append(tr("why.date_unverified", date=date))
        if not it.theme:
            it.theme = RL["other"]
    # 提案名の重複：提案先フォルダ（年\テーマ）ごとに見て、2件目以降に _2, _3 … を付ける
    taken = collections.defaultdict(set)
    for it in items:
        if it.depth == 0 and not it.new_name:
            taken[(it.year, it.theme)].add(it.name.lower())
    for it in sorted(items, key=lambda x: x.rel):
        if not it.new_name:
            continue
        box = taken[(it.year, it.theme)]
        stem, ext = os.path.splitext(it.new_name)
        cand, n = it.new_name, 2
        while cand.lower() in box:
            cand = f"{stem}_{n}{ext}"; n += 1
        if cand != it.new_name:
            it.reasons.append(tr("why.numbered"))
        it.new_name = cand
        box.add(cand.lower())
