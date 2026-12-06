//! LLM を使わないルールのうち、文字列だけで決まる部分（`dlorg/rules.py` の移植）。
//!
//! Python 版の正規表現（先読み・後戻りあり）と同じ結果になるよう、標準的な `regex` ではなく手で書いている。
//! 正解は `tests/golden/rules.json`（Python 版の入出力。`tests/golden/gen_rules.py` が作る）。
//!
//! 数字は、Python の `\d`（Unicode の数字）のうち ASCII と全角（０〜９）だけを扱う。
//! アラビア・インド数字など他の文字体系の数字は、Python 版と結果が違う（ファイル名では事実上現れない）。

use std::collections::HashSet;

// ---------- 数字の扱い ----------

/// `\d` 相当：ASCII と全角の数字の値。
fn digit(c: char) -> Option<u32> {
    match c {
        '0'..='9' => Some(c as u32 - '0' as u32),
        '０'..='９' => Some(c as u32 - '０' as u32),
        _ => None,
    }
}

fn is_digit(c: char) -> bool {
    digit(c).is_some()
}

fn at(cs: &[char], i: usize) -> Option<char> {
    cs.get(i).copied()
}

/// cs[i..i+n] がすべて数字か。
fn digits_at(cs: &[char], i: usize, n: usize) -> bool {
    i + n <= cs.len() && cs[i..i + n].iter().all(|&c| is_digit(c))
}

/// cs[i..i+n]（数字）の値。
fn value(cs: &[char], i: usize, n: usize) -> u32 {
    cs[i..i + n]
        .iter()
        .fold(0, |a, &c| a * 10 + digit(c).unwrap_or(0))
}

// ---------- 種類（拡張子） ----------

/// ファイルの種類（`CATS`）。拡張子だけで決まる。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Category {
    Installer,
    Archive,
    DiskImage,
    Pdf,
    Office,
    Text,
    Image,
    Raw,
    Video,
    Audio,
    Font,
    Code,
    Partial,
    Other,
}

impl Category {
    /// 計画 JSON の `category` の値。
    pub fn as_str(self) -> &'static str {
        match self {
            Category::Installer => "installer",
            Category::Archive => "archive",
            Category::DiskImage => "disk_image",
            Category::Pdf => "pdf",
            Category::Office => "office",
            Category::Text => "text",
            Category::Image => "image",
            Category::Raw => "raw",
            Category::Video => "video",
            Category::Audio => "audio",
            Category::Font => "font",
            Category::Code => "code",
            Category::Partial => "partial",
            Category::Other => "other",
        }
    }
}

impl Category {
    /// `as_str` の逆（計画 JSON の `category` の値から）。
    pub fn parse(s: &str) -> Option<Category> {
        use Category::*;
        [
            Installer, Archive, DiskImage, Pdf, Office, Text, Image, Raw, Video, Audio, Font, Code,
            Partial, Other,
        ]
        .into_iter()
        .find(|c| c.as_str() == s)
    }

    /// 種類から決まる役割（写真・IT）。`None` なら、ルールではテーマが決まらない。
    fn media_role(self, roles: &crate::config::Roles) -> Option<&str> {
        use Category::*;
        match self {
            Image | Raw | Video | Audio => Some(&roles.photo),
            Installer | DiskImage | Font | Code => Some(&roles.it),
            _ => None,
        }
    }
}

/// 拡張子（`.pdf` の形。大文字小文字は区別しない）から種類を決める。分からなければ [`Category::Other`]。
pub fn category_of_ext(ext: &str) -> Category {
    use Category::*;
    match ext.to_lowercase().as_str() {
        ".exe" | ".msi" | ".msix" | ".appx" | ".appxbundle" | ".dmg" | ".pkg" | ".apk" => Installer,
        ".zip" | ".7z" | ".rar" | ".lzh" | ".tar" | ".gz" | ".tgz" | ".xz" | ".bz2" | ".cab" => {
            Archive
        }
        ".iso" | ".img" | ".vhd" | ".vhdx" | ".vmdk" | ".ova" => DiskImage,
        ".pdf" => Pdf,
        ".doc" | ".docx" | ".xls" | ".xlsx" | ".xlsm" | ".ppt" | ".pptx" | ".csv" | ".odt"
        | ".ods" | ".rtf" => Office,
        ".txt" | ".md" | ".json" | ".xml" | ".yaml" | ".yml" | ".log" | ".html" | ".htm"
        | ".mhtml" | ".eml" | ".ics" | ".vcf" => Text,
        ".jpg" | ".jpeg" | ".png" | ".gif" | ".webp" | ".heic" | ".bmp" | ".tif" | ".tiff"
        | ".avif" | ".jfif" => Image,
        ".arw" | ".cr3" | ".nef" | ".dng" | ".raf" => Raw,
        ".mp4" | ".mov" | ".mkv" | ".avi" | ".wmv" | ".webm" | ".m4v" | ".mts" => Video,
        ".mp3" | ".m4a" | ".wav" | ".flac" | ".aac" | ".ogg" => Audio,
        ".ttf" | ".otf" | ".woff" | ".woff2" => Font,
        ".py" | ".js" | ".ts" | ".ps1" | ".bat" | ".sh" | ".reg" | ".css" => Code,
        ".crdownload" | ".part" | ".tmp" | ".download" | ".partial" | ".ダウンロード" => {
            Partial
        }
        _ => Other,
    }
}

// ---------- テーマ（キーワード） ----------

/// ファイル名（パス）で決まればそれを優先。本文は「一番多く当たったテーマ」を採用する（1 語の偶然一致を避ける）。
/// 決まらなければ空文字（ルールでは決まらない）。`rel_path` の区切りは `/`。
pub fn keyword_theme(
    cfg: &crate::config::Config,
    rel_path: &str,
    name: &str,
    cat: Category,
    text: &str,
) -> String {
    if cfg.is_photo_zip(name) {
        return cfg.roles.photo.clone();
    }
    for (theme, re) in &cfg.theme_keywords {
        if re.is_match(rel_path).unwrap_or(false) {
            return theme.clone();
        }
    }
    if !text.is_empty() {
        // Python の max(hits, key=hits.get)：同数なら先に出てきた（設定の順で先の）テーマ。
        let mut best: Option<(&str, usize)> = None;
        for (theme, re) in &cfg.theme_keywords {
            let n = re.find_iter(text).filter_map(|m| m.ok()).count();
            if best.is_none_or(|(_, b)| n > b) {
                best = Some((theme, n));
            }
        }
        if let Some((theme, n)) = best {
            if n >= 2 || (theme == cfg.roles.sensitive && n >= 1) {
                return theme.to_string();
            }
        }
    }
    cat.media_role(&cfg.roles).unwrap_or("").to_string()
}

// ---------- 日付 ----------

fn valid_md(m: u32, d: u32) -> bool {
    (1..=12).contains(&m) && (1..=31).contains(&d)
}

/// `^((?:19|20)\d{2})[-_.年]?(\d{1,2})[-_.,月]?(\d{1,2})(?!\d)`（後戻りの順序も同じ）。
fn date_long(cs: &[char]) -> Option<(String, usize)> {
    if !digits_at(cs, 0, 4)
        || !matches!(value(cs, 0, 2), 19 | 20)
        || !(cs[0] == '1' || cs[0] == '2')
    {
        return None;
    }
    let year = value(cs, 0, 4);
    let mut i = 4;
    if matches!(at(cs, i), Some('-' | '_' | '.' | '年')) {
        i += 1;
    }
    for mlen in [2, 1] {
        if !digits_at(cs, i, mlen) {
            continue;
        }
        let mut j = i + mlen;
        if matches!(at(cs, j), Some('-' | '_' | '.' | ',' | '月')) {
            j += 1;
        }
        for dlen in [2, 1] {
            if !digits_at(cs, j, dlen) || at(cs, j + dlen).is_some_and(is_digit) {
                continue;
            }
            // 最初に成功した組み合わせで決まる（範囲外でも、別の組み合わせは試さない）。
            let (m, d) = (value(cs, i, mlen), value(cs, j, dlen));
            return valid_md(m, d).then(|| (format!("{year:04}-{m:02}-{d:02}"), j + dlen));
        }
    }
    None
}

/// `^(\d{2})\.(\d{1,2})\.(\d{1,2})(?!\d)`（西暦の下 2 桁）。
fn date_dotted(cs: &[char]) -> Option<(String, usize)> {
    if !digits_at(cs, 0, 2) || at(cs, 2) != Some('.') {
        return None;
    }
    let y = value(cs, 0, 2);
    for mlen in [2, 1] {
        if !digits_at(cs, 3, mlen) || at(cs, 3 + mlen) != Some('.') {
            continue;
        }
        let j = 4 + mlen;
        for dlen in [2, 1] {
            if !digits_at(cs, j, dlen) || at(cs, j + dlen).is_some_and(is_digit) {
                continue;
            }
            let (m, d) = (value(cs, 3, mlen), value(cs, j, dlen));
            return valid_md(m, d).then(|| (format!("20{y:02}-{m:02}-{d:02}"), j + dlen));
        }
    }
    None
}

/// `^([12]\d)(\d{2})(\d{2})(?=[_\s-])`（6 桁の日付）。
fn date_compact(cs: &[char]) -> Option<(String, usize)> {
    if !digits_at(cs, 0, 6) || !(cs[0] == '1' || cs[0] == '2') {
        return None;
    }
    if !at(cs, 6).is_some_and(|c| c == '_' || c == '-' || c.is_whitespace()) {
        return None;
    }
    let (y, m, d) = (value(cs, 0, 2), value(cs, 2, 2), value(cs, 4, 2));
    valid_md(m, d).then(|| (format!("20{y:02}-{m:02}-{d:02}"), 6))
}

/// ファイル名の先頭にある日付を `YYYY-MM-DD` にして返す。2つ目は日付の部分の長さ（文字数）。
pub fn date_from_name(name: &str) -> Option<(String, usize)> {
    let cs: Vec<char> = name.chars().collect();
    date_long(&cs)
        .or_else(|| date_dotted(&cs))
        .or_else(|| date_compact(&cs))
}

/// ファイル名から決まる年（先頭の日付 → `20xx` → 令和）。決まらなければ None（呼び出し側が更新日の年を使う）。
pub fn year_from_name(name: &str) -> Option<String> {
    if let Some((d, _)) = date_from_name(name) {
        return Some(d[..4].to_string());
    }
    let cs: Vec<char> = name.chars().collect();
    // (?<!\d)(20[12]\d)(?!\d)
    for i in 0..cs.len().saturating_sub(3) {
        if cs[i] == '2'
            && cs[i + 1] == '0'
            && matches!(cs[i + 2], '1' | '2')
            && is_digit(cs[i + 3])
            && (i == 0 || !is_digit(cs[i - 1]))
            && !at(&cs, i + 4).is_some_and(is_digit)
        {
            return Some(cs[i..i + 4].iter().collect());
        }
    }
    // 令和\s*(\d+)
    let mut i = 0;
    while i + 1 < cs.len() {
        if cs[i] == '令' && cs[i + 1] == '和' {
            let mut j = i + 2;
            while at(&cs, j).is_some_and(char::is_whitespace) {
                j += 1;
            }
            let start = j;
            while at(&cs, j).is_some_and(is_digit) {
                j += 1;
            }
            if j > start {
                let n = cs[start..j].iter().fold(0u64, |a, &c| {
                    a.saturating_mul(10) + u64::from(digit(c).unwrap_or(0))
                });
                return Some((2018u64.saturating_add(n)).to_string());
            }
        }
        i += 1;
    }
    None
}

// ---------- 名前 ----------

/// ファイル名として使えない文字を `_` に直し、前後の空白と `.` を取って 120 文字までにする。
/// `ext` が名前の末尾にあれば（大文字小文字を区別せず）先に外す。
pub fn sanitize(name: &str, ext: &str) -> String {
    let mut chars: Vec<char> = name.chars().collect();
    if !ext.is_empty() && name.to_lowercase().ends_with(&ext.to_lowercase()) {
        chars.truncate(chars.len().saturating_sub(ext.chars().count()));
    }
    let mut out = String::new();
    let mut prev_underscore = false;
    let replaced = chars.iter().map(|&c| {
        if matches!(
            c,
            '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' | '\r' | '\n' | '\t'
        ) {
            '_'
        } else {
            c
        }
    });
    // strip(" .")
    let replaced: Vec<char> = replaced.collect();
    let start = replaced.iter().position(|&c| c != ' ' && c != '.');
    let end = replaced.iter().rposition(|&c| c != ' ' && c != '.');
    if let (Some(s), Some(e)) = (start, end) {
        for &c in &replaced[s..=e] {
            // _+ → _
            if c == '_' {
                if prev_underscore {
                    continue;
                }
                prev_underscore = true;
            } else {
                prev_underscore = false;
            }
            out.push(c);
        }
    }
    out.chars().take(120).collect()
}

/// 改名の理由（メッセージの鍵。表示の言語はここでは決めない）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    /// Notion の書き出しの接頭辞（UUID_）を除いた。
    Notion,
    /// ブラウザ連番 ` (n)` を除いた。
    CopySuffix,
    /// 先頭の日付を `YYYY-MM-DD` にそろえた。
    DatePrefix,
}

impl Why {
    pub fn key(self) -> &'static str {
        match self {
            Why::Notion => "notion",
            Why::CopySuffix => "copy_suffix",
            Why::DatePrefix => "date_prefix",
        }
    }
}

/// `^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_(.+)$` の `(.+)` の開始位置（文字数）。
fn notion_rest(cs: &[char]) -> Option<usize> {
    const GROUPS: [usize; 5] = [8, 4, 4, 4, 12];
    let mut i = 0;
    for (k, &n) in GROUPS.iter().enumerate() {
        if k > 0 {
            if at(cs, i) != Some('-') {
                return None;
            }
            i += 1;
        }
        if i + n > cs.len()
            || !cs[i..i + n]
                .iter()
                .all(|c| matches!(c, '0'..='9' | 'a'..='f'))
        {
            return None;
        }
        i += n;
    }
    if at(cs, i) != Some('_') {
        return None;
    }
    i += 1;
    (i < cs.len() && !cs[i..].contains(&'\n')).then_some(i)
}

/// ` \((\d{1,3})\)(?=\.[^.]+$)`：拡張子の直前にある ` (n)` の開始位置（文字数）。
fn copy_suffix_at(cs: &[char]) -> Option<usize> {
    let dot = cs.iter().rposition(|&c| c == '.')?;
    if dot + 1 >= cs.len() {
        return None; // 拡張子が空
    }
    // ... " (ddd)" + "."
    for n in 1..=3 {
        if dot < n + 3 {
            continue;
        }
        let close = dot - 1;
        let open = dot - 1 - n - 1;
        if cs[close] == ')'
            && cs[open] == '('
            && cs[open + 1..close].iter().all(|&c| is_digit(c))
            && open >= 1
            && cs[open - 1] == ' '
        {
            return Some(open - 1);
        }
    }
    None
}

/// 名前に ` (n)`（ブラウザ連番）があるか。
pub(crate) fn has_copy_suffix(name: &str) -> bool {
    let cs: Vec<char> = name.chars().collect();
    copy_suffix_at(&cs).is_some()
}

/// ` (n)` を取り除いた名前（無ければそのまま）。`COPYSUF.sub("", name)`。
pub(crate) fn strip_copy_suffix(name: &str) -> String {
    let cs: Vec<char> = name.chars().collect();
    match copy_suffix_at(&cs) {
        Some(p) => {
            let close = cs[p..].iter().position(|&c| c == ')').map_or(0, |k| p + k);
            cs[..p].iter().chain(cs[close + 1..].iter()).collect()
        }
        None => name.to_string(),
    }
}

/// インストーラの「ソフトの名前」の部分：連番を外し、最初の `[-_ .]?v?\d`（区切り・v・数字）より前を小文字にする。
pub(crate) fn app_key(name: &str) -> String {
    let n = strip_copy_suffix(name);
    let cs: Vec<char> = n.chars().collect();
    let sep = |c: char| matches!(c, '-' | '_' | ' ' | '.');
    let end = (0..cs.len())
        .find(|&i| {
            let d = |k: usize| at(&cs, k).is_some_and(is_digit);
            (sep(cs[i]) && ((at(&cs, i + 1) == Some('v') && d(i + 2)) || d(i + 1)))
                || (cs[i] == 'v' && d(i + 1))
                || d(i)
        })
        .unwrap_or(cs.len());
    cs[..end].iter().collect::<String>().to_lowercase()
}

/// ルールだけで決まる改名：Notion 接頭辞の除去 → ブラウザ連番の除去 → 先頭日付の統一。
/// 変わらなければ None。`existing_lower` は同じフォルダにある名前（小文字）。連番を外すと既存と重なるときは外さない。
pub fn normalize_name(name: &str, existing_lower: &HashSet<String>) -> Option<(String, Vec<Why>)> {
    let mut why = Vec::new();
    let mut cs: Vec<char> = name.chars().collect();

    if let Some(i) = notion_rest(&cs) {
        cs = cs[i..].to_vec();
        why.push(Why::Notion);
    }
    if let Some(p) = copy_suffix_at(&cs) {
        let open_len = {
            // " (n)" の長さ：位置 p から ')' まで
            let close = cs[p..].iter().position(|&c| c == ')').map_or(0, |k| p + k);
            close + 1 - p
        };
        let cand: String = cs[..p].iter().chain(cs[p + open_len..].iter()).collect();
        if !existing_lower.contains(&cand.to_lowercase()) {
            cs = cand.chars().collect();
            why.push(Why::CopySuffix);
        }
    }
    let n: String = cs.iter().collect();
    if let Some((d, end)) = date_from_name(&n) {
        let rest: String = cs[end..]
            .iter()
            .collect::<String>()
            .trim_start_matches(['_', ' ', '\u{3000}', '-'])
            .to_string();
        let norm = if rest.starts_with(['.', '～', '~']) {
            format!("{d}{rest}")
        } else {
            format!("{d}_{rest}")
        };
        if norm != n {
            cs = norm.chars().collect();
            why.push(Why::DatePrefix);
        }
    }
    let out: String = cs.iter().collect();
    (out != name).then_some((out, why))
}

// ---------- カード番号 ----------

/// カード番号の検査式（Luhn）。`digits` は数字だけの文字列。
pub fn luhn_ok(digits: &str) -> bool {
    let mut sum = 0;
    let mut alt = false;
    for c in digits.chars().rev() {
        let mut d = digit(c).unwrap_or(0);
        if alt {
            d = if d > 4 { d * 2 - 9 } else { d * 2 };
        }
        sum += d;
        alt = !alt;
    }
    sum % 10 == 0
}

/// 16桁前後の数字列のうち、カード番号の検査式（Luhn）に合うものがあるか。ただの通し番号は拾わない。
///
/// Python 版の `(?<!\d)(?:\d[ -]?){13,18}\d(?!\d)` を `finditer` で順に調べ、
/// 各候補を「14〜16桁、先頭が 3〜6、異なる数字が 4 種類より多い、Luhn に合う」で確かめる。
pub fn has_card_number(text: &str) -> bool {
    let cs: Vec<char> = text.chars().collect();
    let mut i = 0;
    while i < cs.len() {
        match card_candidate(&cs, i) {
            Some((digits, end)) => {
                if card_ok(&digits) {
                    return true;
                }
                i = end; // finditer：次は一致の終わりから
            }
            None => i += 1,
        }
    }
    false
}

/// i から始まる最初の一致（後戻りの順序どおり：長い方から）。(数字, 終わりの位置) を返す。
fn card_candidate(cs: &[char], start: usize) -> Option<(String, usize)> {
    if !is_digit(cs[start]) || (start > 0 && is_digit(cs[start - 1])) {
        return None;
    }
    // 数字を 1 つずつたどる。数字の後ろに空白かハイフンが 1 つあっても次の数字へ進める。
    let mut ends = Vec::new(); // 各数字の位置
    let mut p = start;
    while ends.len() < 19 {
        ends.push(p);
        let mut q = p + 1;
        if matches!(at(cs, q), Some(' ' | '-')) {
            q += 1;
        }
        if at(cs, q).is_some_and(is_digit) {
            p = q;
        } else {
            break;
        }
    }
    let total = ends.len();
    // N 桁（14〜19）で、N 番目の数字の直後が数字でないもののうち最大の N。
    (14..=total.min(19)).rev().find_map(|n| {
        let last = ends[n - 1];
        (!at(cs, last + 1).is_some_and(is_digit)).then(|| {
            let digits: String = ends[..n].iter().map(|&k| cs[k]).collect();
            (digits, last + 1)
        })
    })
}

fn card_ok(digits: &str) -> bool {
    let cs: Vec<char> = digits.chars().collect();
    let distinct: HashSet<char> = cs.iter().copied().collect();
    (14..=16).contains(&cs.len())
        && matches!(cs[0], '3'..='6')
        && distinct.len() > 3
        && luhn_ok(digits)
}
