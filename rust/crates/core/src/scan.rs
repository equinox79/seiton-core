//! 走査と重複検出（`dlorg/rules.py` の `scan`）。ファイルには触れない（読むだけ）。
//! パスは対象フォルダからの相対で、区切りは `/`。

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

use fancy_regex::Regex;
use sha2::{Digest, Sha256};

use crate::rules::{category_of_ext, Category};

/// 走査で見つけた 1 ファイル（と、ルール・LLM が埋めていく判定）。
#[derive(Debug, Clone)]
pub struct Item {
    pub rel: String,
    pub name: String,
    /// 小文字・先頭に `.`（無ければ空）。
    pub ext: String,
    pub cat: Category,
    pub size: u64,
    /// 更新時刻（UNIX 秒）。
    pub mtime: f64,
    pub depth: usize,
    /// 対象フォルダ直下の名前（直下のファイルなら自分の名前）。
    pub top: String,
    pub sha256: String,
    pub theme: String,
    pub year: String,
    pub verdict: Verdict,
    pub reasons: Vec<String>,
    pub new_name: String,
    pub name_source: Option<NameSource>,
    pub needs_llm: bool,
    pub meaningless: bool,
    pub llm: Option<crate::engine::Llm>,
    /// LLM の提案名の根拠（#25。`name_source` が LLM のときだけ）。
    pub evidence: Option<serde_json::Value>,
    /// 中身の読み取りの結果（#27。対象直下のファイルだけ）。
    pub content: Option<serde_json::Value>,
}

/// 判定。Python 版の「残す／削除候補／要確認」。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Keep,
    Delete,
    Review,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NameSource {
    Rule,
    Llm,
}

/// 走査の設定（`api.target_options` の結果など）。
#[derive(Debug, Clone, Default)]
pub struct ScanOptions {
    /// 動かさない拡張子（`.lnk` の形。小文字で比べる）。
    pub keep_ext: Vec<String>,
    /// 対象直下のフォルダに入らない（デスクトップ向け）。
    pub keep_folders: bool,
    /// この名前（対象からの相対。`*` `?` 可。大文字小文字は区別しない）のフォルダには入らない。
    pub exclude_folders: Vec<String>,
    /// 走査しないフォルダ（絶対パス。整理済み・隔離フォルダなど）。
    pub exclude: Vec<PathBuf>,
}

/// 走査の結果：ファイルと、フォルダごとの（中身を含む）ファイル数。
pub struct Scanned {
    pub items: Vec<Item>,
    /// 相対パス（`/` 区切り）→ ファイル数。空フォルダは 0。
    pub dirs: BTreeMap<String, usize>,
}

/// `os.path.splitext` の拡張子（先頭の `.` だけの名前は拡張子なし）。
pub(crate) fn splitext(name: &str) -> (&str, &str) {
    match name.rfind('.') {
        Some(i) if i > 0 && !name[..i].chars().all(|c| c == '.') => (&name[..i], &name[i..]),
        _ => (name, ""),
    }
}

/// `fnmatch.fnmatchcase`（`*` `?` `[...]`）。
fn fnmatch(pat: &str, s: &str) -> bool {
    let cs: Vec<char> = pat.chars().collect();
    let mut re = String::from("(?s)\\A");
    let mut i = 0;
    while i < cs.len() {
        let c = cs[i];
        i += 1;
        match c {
            '*' => re.push_str(".*"),
            '?' => re.push('.'),
            '[' => {
                let mut j = i;
                if j < cs.len() && cs[j] == '!' {
                    j += 1;
                }
                if j < cs.len() && cs[j] == ']' {
                    j += 1;
                }
                while j < cs.len() && cs[j] != ']' {
                    j += 1;
                }
                if j >= cs.len() {
                    re.push_str("\\[");
                } else {
                    let mut body: String = cs[i..j].iter().collect();
                    let neg = body.starts_with('!');
                    if neg {
                        body.remove(0);
                    }
                    let body = body.replace('\\', "\\\\").replace('[', "\\[");
                    re.push('[');
                    if neg {
                        re.push('^');
                    }
                    re.push_str(&body);
                    re.push(']');
                    i = j + 1;
                }
            }
            c => re.push_str(&fancy_regex::escape(&c.to_string())),
        }
    }
    re.push_str("\\z");
    Regex::new(&re).is_ok_and(|r| r.is_match(s).unwrap_or(false))
}

fn mtime_secs(t: SystemTime) -> f64 {
    match t.duration_since(SystemTime::UNIX_EPOCH) {
        Ok(d) => d.as_secs_f64(),
        Err(e) => -e.duration().as_secs_f64(),
    }
}

fn norm(p: &Path) -> String {
    let s = p.to_string_lossy().replace('\\', "/");
    let s = s.trim_end_matches('/').to_string();
    if cfg!(windows) {
        s.to_lowercase()
    } else {
        s
    }
}

pub fn sha256_of(path: &Path) -> std::io::Result<String> {
    let mut f = fs::File::open(path)?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(h.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

/// フォルダを走査する。同じサイズのファイルだけ SHA-256 を計算する（重複の検出用）。
pub fn scan(root: &Path, opts: &ScanOptions) -> Scanned {
    let ex: Vec<String> = opts.exclude.iter().map(|p| norm(p)).collect();
    let keep: Vec<String> = opts.keep_ext.iter().map(|e| e.to_lowercase()).collect();
    let pats: Vec<String> = opts
        .exclude_folders
        .iter()
        .map(|p| p.replace('\\', "/").trim_matches('/').to_lowercase())
        .filter(|p| !p.is_empty())
        .collect();
    let mut items = Vec::new();
    let mut dirs: BTreeMap<String, usize> = BTreeMap::new();
    // 幅優先ではなく、Python の os.walk と同じく「フォルダ → その下」の順（結果は最後に並べ替える）。
    let mut stack = vec![(root.to_path_buf(), String::new())];
    while let Some((dp, reld)) = stack.pop() {
        let Ok(rd) = fs::read_dir(&dp) else { continue };
        let mut entries: Vec<_> = rd.filter_map(|e| e.ok()).collect();
        entries.sort_by_key(|e| e.file_name());
        let mut subdirs = Vec::new();
        let mut files = Vec::new();
        for e in entries {
            // シンボリックリンクのフォルダは、一覧には出るが中には入らない（os.walk の既定）。
            let is_dir = e.file_type().is_ok_and(|t| t.is_dir());
            let link_to_dir =
                !is_dir && e.path().is_dir() && e.file_type().is_ok_and(|t| t.is_symlink());
            if is_dir {
                subdirs.push(e);
            } else if !link_to_dir {
                files.push(e);
            }
        }
        if !reld.is_empty() {
            dirs.insert(reld.clone(), 0);
        }
        let descend = !(opts.keep_folders && reld.is_empty());
        if descend {
            for d in subdirs.iter().rev() {
                let name = d.file_name().to_string_lossy().into_owned();
                let rel = if reld.is_empty() {
                    name
                } else {
                    format!("{reld}/{name}")
                };
                let full = d.path();
                if ex.contains(&norm(&full)) {
                    continue;
                }
                let low = rel.to_lowercase();
                if pats.iter().any(|p| fnmatch(p, &low)) {
                    continue;
                }
                stack.push((full, rel));
            }
        }
        for f in files {
            let fname = f.file_name().to_string_lossy().into_owned();
            if matches!(fname.to_lowercase().as_str(), "desktop.ini" | "thumbs.db") {
                continue;
            }
            let Ok(md) = fs::metadata(f.path()) else {
                continue;
            };
            let rel = if reld.is_empty() {
                fname.clone()
            } else {
                format!("{reld}/{fname}")
            };
            let ext = splitext(&fname).1.to_lowercase();
            if !keep.contains(&ext) {
                let depth = rel.matches('/').count();
                items.push(Item {
                    top: rel.split('/').next().unwrap_or("").to_string(),
                    cat: category_of_ext(&ext),
                    rel: rel.clone(),
                    name: fname,
                    ext,
                    size: md.len(),
                    mtime: md.modified().map(mtime_secs).unwrap_or(0.0),
                    depth,
                    sha256: String::new(),
                    theme: String::new(),
                    year: String::new(),
                    verdict: Verdict::Keep,
                    reasons: Vec::new(),
                    new_name: String::new(),
                    name_source: None,
                    needs_llm: false,
                    meaningless: false,
                    llm: None,
                    evidence: None,
                    content: None,
                });
            }
            let mut d = reld.clone();
            while !d.is_empty() {
                *dirs.entry(d.clone()).or_insert(0) += 1;
                d = d
                    .rsplit_once('/')
                    .map(|(a, _)| a.to_string())
                    .unwrap_or_default();
            }
        }
    }
    // 重複：サイズが同じものだけハッシュ。
    let mut by_size: HashMap<u64, Vec<usize>> = HashMap::new();
    for (i, it) in items.iter().enumerate() {
        if it.size > 0 {
            by_size.entry(it.size).or_default().push(i);
        }
    }
    for group in by_size.values().filter(|g| g.len() > 1) {
        for &i in group {
            if let Ok(h) = sha256_of(&root.join(&items[i].rel)) {
                items[i].sha256 = h;
            }
        }
    }
    items.sort_by(|a, b| a.rel.cmp(&b.rel));
    Scanned { items, dirs }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splitext_like_python() {
        assert_eq!(splitext("a.txt"), ("a", ".txt"));
        assert_eq!(splitext(".bashrc"), (".bashrc", ""));
        assert_eq!(splitext("a.b.c"), ("a.b", ".c"));
        assert_eq!(splitext("a."), ("a", "."));
        assert_eq!(splitext("..x"), ("..x", ""));
        assert_eq!(splitext("noext"), ("noext", ""));
    }

    #[test]
    fn fnmatch_like_python() {
        assert!(fnmatch("visual studio *", "visual studio 2022"));
        assert!(fnmatch("my games", "my games"));
        assert!(!fnmatch("my games", "my games/x"));
        assert!(fnmatch("a?c", "abc"));
        assert!(fnmatch("a[bc]d", "acd"));
        assert!(fnmatch("a[!bc]d", "axd"));
        assert!(!fnmatch("a[!bc]d", "abd"));
        assert!(fnmatch("a[b", "a[b"));
        assert!(fnmatch("*", "x/y"));
    }
}
