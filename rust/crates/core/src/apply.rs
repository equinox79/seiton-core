//! 計画の実行（`dlorg/api.py` の `plan_moves` / `apply_plan` / `undo` / `validate_plan`）。
//!
//! 守ること（Python 版と同じ）：
//! - 既定は一覧を作るだけ（`execute=false`）。ファイルを動かすのは `execute=true` のときだけ
//! - 完全削除はしない（削除候補は `_to_delete` へ移すだけ）
//! - 移動先は必ず「整理済み」または「隔離」フォルダの中（計画が外部ツール製でも、範囲を越えさせない）
//! - 上書きしない（同名は `_2`, `_3` … を付ける）
//! - 動かさないもの：要確認・機密・計画のあとで変わったもの・最近更新したもの・不正な名前
//! - 移動の前後でサイズと SHA-256 を確かめ、ログ CSV（元パス・新パス・SHA-256）を書く。`undo` はそれで戻す

use std::collections::HashSet;
use std::fs;
use std::io::Write;
use std::path::{Component, Path, PathBuf};

use serde_json::{json, Value};

use crate::config::Config;
use crate::engine::local_date;
use crate::messages::msg;
use crate::scan::{sha256_of, splitext};
use crate::{Error, Result};

/// 動かす 1 件。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Move {
    /// `organize`（整理済みへ）／`quarantine`（隔離へ）。
    pub kind: String,
    pub src: PathBuf,
    pub dst: PathBuf,
    pub size: u64,
}

/// 動かさなかったもの。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Skipped {
    pub path: String,
    pub reason: String,
}

/// `apply_plan` の結果。
#[derive(Debug, Clone, PartialEq)]
pub struct ApplyResult {
    pub executed: bool,
    pub moved: u64,
    pub failed: u64,
    pub skipped: Vec<Skipped>,
    /// ログ CSV のパス（`execute` のときだけ）。
    pub log: Option<PathBuf>,
    pub moves: Vec<Move>,
}

/// `undo` の結果。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UndoResult {
    pub restored: u64,
    pub skipped: Vec<Skipped>,
}

impl ApplyResult {
    /// `schema/result.schema.json` の形。
    pub fn to_value(&self) -> Value {
        json!({
            "executed": self.executed,
            "moved": self.moved,
            "failed": self.failed,
            "skipped": self.skipped.iter().map(|s| json!({"path": s.path, "reason": s.reason})).collect::<Vec<_>>(),
            "log": self.log.as_ref().map(|p| p.to_string_lossy().into_owned()),
            "moves": self.moves.iter().map(|m| json!({
                "kind": m.kind,
                "src": m.src.to_string_lossy(),
                "dst": m.dst.to_string_lossy(),
                "size": m.size,
            })).collect::<Vec<_>>(),
        })
    }
}

impl UndoResult {
    pub fn to_value(&self) -> Value {
        json!({
            "restored": self.restored,
            "skipped": self.skipped.iter().map(|s| json!({"path": s.path, "reason": s.reason})).collect::<Vec<_>>(),
        })
    }
}

// ---------- パスの扱い ----------

/// `os.path.normpath` 相当（字面だけで `.` と `..` をたたむ。実在は見ない）。
pub fn normpath(p: &Path) -> PathBuf {
    let mut out: Vec<Component> = Vec::new();
    for c in p.components() {
        match c {
            Component::CurDir => {}
            Component::ParentDir => match out.last() {
                Some(Component::Normal(_)) => {
                    out.pop();
                }
                Some(Component::RootDir | Component::Prefix(_)) => {}
                _ => out.push(c),
            },
            other => out.push(other),
        }
    }
    if out.is_empty() {
        return PathBuf::from(".");
    }
    out.iter().collect()
}

fn key(p: &Path) -> String {
    let s = normpath(p).to_string_lossy().replace('\\', "/");
    if cfg!(windows) {
        s.to_lowercase()
    } else {
        s
    }
}

/// `p` が `root` の中（または同じ）か。
fn inside(root: &Path, p: &Path) -> bool {
    let (root, p) = (key(root), key(p));
    p == root || p.starts_with(&format!("{}/", root.trim_end_matches('/')))
}

fn lexists(p: &Path) -> bool {
    fs::symlink_metadata(p).is_ok()
}

/// 同名があれば `_2`, `_3` … を付けて、上書きしない名前にする。
fn unique(path: &Path) -> PathBuf {
    if !lexists(path) {
        return path.to_path_buf();
    }
    numbered(path, lexists)
}

/// `stem_N.ext` の形で、`taken(候補)` が偽になる最初の N（2 から）。
fn numbered(base: &Path, taken: impl Fn(&Path) -> bool) -> PathBuf {
    let name = base
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let (stem, ext) = splitext(&name);
    let dir = base.parent().unwrap_or(Path::new(""));
    let mut n = 2;
    loop {
        let cand = dir.join(format!("{stem}_{n}{ext}"));
        if !taken(&cand) {
            return cand;
        }
        n += 1;
    }
}

// ---------- 計画の確認 ----------

/// 計画 JSON の最低限の形を確かめる（apply の前に使う）。
pub fn validate_plan(p: &Value, lang: &str) -> Result<()> {
    let Some(o) = p.as_object() else {
        return Err(Error::Input(msg(lang, "api.plan_not_object", &[])));
    };
    if o.get("schema_version").and_then(Value::as_u64) != Some(1) {
        let shown = match o.get("schema_version") {
            None | Some(Value::Null) => "None".to_string(),
            Some(Value::String(s)) => s.clone(),
            Some(v) => v.to_string(),
        };
        return Err(Error::Input(msg(
            lang,
            "api.plan_version",
            &[("version", &shown)],
        )));
    }
    if !o.get("root").is_some_and(Value::is_string)
        || !o.get("entries").is_some_and(Value::is_array)
    {
        return Err(Error::Input(msg(lang, "api.plan_fields", &[])));
    }
    Ok(())
}

/// 設定の `apply`（整理済み・隔離フォルダの名前と、動かさない更新日数）。
struct Rules {
    organized: String,
    quarantine: String,
    min_age_days: f64,
}

fn rules(cfg: &Config) -> Rules {
    let a = &cfg.value["apply"];
    Rules {
        organized: a["organized_dir"]
            .as_str()
            .unwrap_or("_整理済み")
            .to_string(),
        quarantine: a["quarantine_dir"]
            .as_str()
            .unwrap_or("_to_delete")
            .to_string(),
        min_age_days: a["min_age_days"].as_f64().unwrap_or(7.0),
    }
}

fn mtime_secs(md: &fs::Metadata) -> f64 {
    md.modified()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map_or(0.0, |d| d.as_secs_f64())
}

/// 計画から実際に動かす一覧 `(moves, skipped)` を作る。ファイルには触れない。
/// 移動先：`<root>/<整理済み>/<dest_dir>/<名前>`、削除候補：`<root>/<隔離>/<元の相対パス>`。
pub fn plan_moves(plan: &Value, cfg: &Config, now: f64) -> Result<(Vec<Move>, Vec<Skipped>)> {
    let lang = cfg.lang();
    validate_plan(plan, lang)?;
    let r = rules(cfg);
    let root = PathBuf::from(plan["root"].as_str().unwrap_or(""));
    let mut moves = Vec::new();
    let mut skipped = Vec::new();
    let mut taken: HashSet<String> = HashSet::new();
    for e in plan["entries"].as_array().into_iter().flatten() {
        if e["type"] != "file" {
            continue;
        }
        let Some(path) = e["path"].as_str() else {
            continue;
        };
        let mut skip = |why: &str| {
            skipped.push(Skipped {
                path: path.to_string(),
                reason: msg(lang, why, &[]),
            })
        };
        let action = e["action"].as_str().unwrap_or("");
        if action == "review" {
            skip("api.skip_review");
            continue;
        }
        if e["sensitive"].as_bool().unwrap_or(false) {
            skip("api.skip_sensitive");
            continue;
        }
        let src = normpath(&root.join(path));
        if !inside(&root, &src) {
            skip("api.skip_outside");
            continue;
        }
        let Ok(md) = fs::metadata(&src) else {
            skip("api.skip_missing");
            continue;
        };
        let mtime = mtime_secs(&md);
        if Some(md.len()) != e["size"].as_u64()
            || e["modified"].as_str() != Some(local_date(mtime).as_str())
        {
            skip("api.skip_changed");
            continue;
        }
        if let Some(sha) = e["sha256"].as_str().filter(|s| !s.is_empty()) {
            // 指紋があるもの（重複判定で計算済み）は中身も照合。同じ日に同じ大きさで書き換えられた場合も見つける。
            if sha256_of(&src).map_or(true, |h| h != sha) {
                skip("api.skip_changed");
                continue;
            }
        }
        if (now - mtime) / 86400.0 < r.min_age_days {
            skipped.push(Skipped {
                path: path.to_string(),
                reason: msg(
                    lang,
                    "api.skip_recent",
                    &[("days", &fmt_days(r.min_age_days))],
                ),
            });
            continue;
        }
        let (dst, kind, boxname) = if action == "delete_candidate" {
            (
                root.join(&r.quarantine).join(path),
                "quarantine",
                &r.quarantine,
            )
        } else {
            let parts: Vec<&str> = path.split('/').collect();
            let name = e["new_name"]
                .as_str()
                .filter(|s| !s.is_empty())
                .unwrap_or(parts[parts.len() - 1]);
            if matches!(name, "" | "." | "..") || name.contains(['/', '\\', ':']) {
                skip("api.skip_badname");
                continue;
            }
            let mut d = root.join(&r.organized);
            for c in e["dest_dir"].as_str().unwrap_or("").split('/') {
                d.push(c);
            }
            // 最上位フォルダの中の構造は保つ。
            if parts.len() > 1 {
                for c in &parts[1..parts.len() - 1] {
                    d.push(c);
                }
            }
            (d.join(name), "organize", &r.organized)
        };
        let dst = normpath(&dst);
        // 移動先は必ず「整理済み」または「隔離」フォルダの中。
        if !inside(&root.join(boxname), &dst) {
            skip("api.skip_outbox");
            continue;
        }
        let mut dst = dst;
        if taken.contains(&key(&dst)) || lexists(&dst) {
            let base = dst.clone();
            dst = numbered(&base, |c| taken.contains(&key(c)) || lexists(c));
        }
        taken.insert(key(&dst));
        moves.push(Move {
            kind: kind.to_string(),
            src,
            dst,
            size: md.len(),
        });
    }
    Ok((moves, skipped))
}

/// `{days}` に入れる数（Python の `str(7)` / `str(7.5)`）。
fn fmt_days(d: f64) -> String {
    if d.fract() == 0.0 {
        format!("{}", d as i64)
    } else {
        d.to_string()
    }
}

// ---------- CSV（Python の csv と同じ書き方・読み方） ----------

fn csv_field(s: &str) -> String {
    if s.contains([',', '"', '\r', '\n']) {
        format!("\"{}\"", s.replace('"', "\"\""))
    } else {
        s.to_string()
    }
}

fn csv_line(fields: &[&str]) -> String {
    format!(
        "{}\r\n",
        fields
            .iter()
            .map(|f| csv_field(f))
            .collect::<Vec<_>>()
            .join(",")
    )
}

/// CSV を行ごとの欄に分ける（引用符・`""`・欄内の改行に対応）。
pub fn csv_parse(text: &str) -> Vec<Vec<String>> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let (mut rows, mut row, mut field) = (Vec::new(), Vec::new(), String::new());
    let (mut quoted, mut any) = (false, false);
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        any = true;
        if quoted {
            if c == '"' {
                if chars.peek() == Some(&'"') {
                    field.push('"');
                    chars.next();
                } else {
                    quoted = false;
                }
            } else {
                field.push(c);
            }
        } else {
            match c {
                '"' => quoted = true,
                ',' => row.push(std::mem::take(&mut field)),
                '\r' | '\n' => {
                    if c == '\r' && chars.peek() == Some(&'\n') {
                        chars.next();
                    }
                    row.push(std::mem::take(&mut field));
                    rows.push(std::mem::take(&mut row));
                    any = false;
                }
                _ => field.push(c),
            }
        }
    }
    if any {
        row.push(field);
        rows.push(row);
    }
    // 空行は飛ばす（csv.DictReader と同じ）。
    rows.into_iter()
        .filter(|r| !(r.len() == 1 && r[0].is_empty()))
        .collect()
}

// ---------- 実行 ----------

/// ファイルを動かす（同じドライブなら rename、だめなら複製して元を消す）。
fn move_file(src: &Path, dst: &Path) -> std::io::Result<()> {
    if fs::rename(src, dst).is_ok() {
        return Ok(());
    }
    fs::copy(src, dst)?;
    fs::remove_file(src)
}

/// 計画を実行する。`execute=false` は一覧を作るだけで何も動かさない。
/// `execute=true` のとき、移動ごとにハッシュを確認し、`log_dir` にログ CSV を書く。完全削除はしない。
pub fn apply_plan(
    plan: &Value,
    cfg: &Config,
    execute: bool,
    log_dir: &Path,
    now: f64,
) -> Result<ApplyResult> {
    let (mut moves, skipped) = plan_moves(plan, cfg, now)?;
    let mut res = ApplyResult {
        executed: execute,
        moved: 0,
        failed: 0,
        skipped,
        log: None,
        moves: vec![],
    };
    if !execute {
        res.moves = moves;
        return Ok(res);
    }
    let io = |e: std::io::Error, p: &Path| Error::Config(format!("{}: {e}", p.display()));
    fs::create_dir_all(log_dir).map_err(|e| io(e, log_dir))?;
    let log = log_dir.join(format!(
        "apply_log_{}.csv",
        chrono::Local::now().format("%Y%m%d-%H%M%S")
    ));
    let mut f = fs::File::create(&log).map_err(|e| io(e, &log))?;
    f.write_all("\u{feff}".as_bytes())
        .map_err(|e| io(e, &log))?;
    f.write_all(csv_line(&["kind", "src", "dst", "size", "sha256", "status"]).as_bytes())
        .map_err(|e| io(e, &log))?;
    for m in moves.iter_mut() {
        let (mut status, mut sha) = ("ok".to_string(), String::new());
        let attempt = (|| -> std::io::Result<bool> {
            sha = sha256_of(&m.src)?;
            if let Some(dir) = m.dst.parent() {
                fs::create_dir_all(dir)?;
            }
            m.dst = unique(&m.dst); // 実行直前にもう一度、上書きを避ける
            move_file(&m.src, &m.dst)?;
            Ok(fs::metadata(&m.dst)?.len() == m.size && sha256_of(&m.dst)? == sha)
        })();
        match attempt {
            Ok(true) => res.moved += 1,
            // 戻さず記録だけ残す（undo では戻せる）。
            Ok(false) => {
                status = "VERIFY_FAILED".into();
                res.failed += 1;
            }
            Err(e) => {
                status = format!("error: {:?}: {e}", e.kind());
                res.failed += 1;
            }
        }
        let line = csv_line(&[
            &m.kind,
            &m.src.to_string_lossy(),
            &m.dst.to_string_lossy(),
            &m.size.to_string(),
            &sha,
            &status,
        ]);
        f.write_all(line.as_bytes())
            .and_then(|_| f.flush())
            .map_err(|e| io(e, &log))?;
    }
    res.moves = moves;
    res.log = Some(log);
    Ok(res)
}

/// apply のログ CSV を元に、移動を逆に戻す。元の場所にすでに別ファイルがあれば戻さず報告する。
pub fn undo(log_path: &Path, lang: &str) -> Result<UndoResult> {
    let text = fs::read_to_string(log_path)
        .map_err(|e| Error::Input(format!("{}: {e}", log_path.display())))?;
    let table = csv_parse(&text);
    let Some(header) = table.first() else {
        return Ok(UndoResult {
            restored: 0,
            skipped: vec![],
        });
    };
    let col = |n: &str| header.iter().position(|h| h == n);
    let (Some(i_src), Some(i_dst), Some(i_sha), Some(i_status)) =
        (col("src"), col("dst"), col("sha256"), col("status"))
    else {
        return Err(Error::Input(format!(
            "{}: not an apply log",
            log_path.display()
        )));
    };
    let get = |r: &Vec<String>, i: usize| r.get(i).cloned().unwrap_or_default();
    let rows: Vec<&Vec<String>> = table[1..]
        .iter()
        .filter(|r| matches!(get(r, i_status).as_str(), "ok" | "VERIFY_FAILED"))
        .collect();
    let (mut restored, mut skipped) = (0, Vec::new());
    for r in rows.iter().rev() {
        let (src, dst, sha) = (
            PathBuf::from(get(r, i_src)),
            PathBuf::from(get(r, i_dst)),
            get(r, i_sha),
        );
        let mut skip = |p: &Path, why: &str| {
            skipped.push(Skipped {
                path: p.to_string_lossy().into_owned(),
                reason: msg(lang, why, &[]),
            })
        };
        if !dst.exists() {
            skip(&dst, "api.undo_gone");
            continue;
        }
        if lexists(&src) {
            skip(&src, "api.undo_occupied");
            continue;
        }
        if !sha.is_empty() && sha256_of(&dst).map_or(true, |h| h != sha) {
            skip(&dst, "api.undo_changed");
            continue;
        }
        if let Some(dir) = src.parent() {
            let _ = fs::create_dir_all(dir);
        }
        match move_file(&dst, &src) {
            Ok(()) => restored += 1,
            Err(_) => skip(&dst, "api.undo_gone"),
        }
    }
    Ok(UndoResult { restored, skipped })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normpath_like_python() {
        let n = |s: &str| normpath(Path::new(s)).to_string_lossy().replace('\\', "/");
        assert_eq!(n("a/b/../c"), "a/c");
        assert_eq!(n("a/./b//c"), "a/b/c");
        assert_eq!(n("../x"), "../x");
        assert_eq!(n("a/../../x"), "../x");
        assert_eq!(n(""), ".");
        assert_eq!(n("/a/../../b"), "/b");
    }

    #[test]
    fn csv_round_trip() {
        let line = csv_line(&["a", "b,c", "d\"e", "f\ng", ""]);
        assert_eq!(line, "a,\"b,c\",\"d\"\"e\",\"f\ng\",\r\n");
        let rows = csv_parse(&format!("\u{feff}{line}x,y\n"));
        assert_eq!(rows[0], ["a", "b,c", "d\"e", "f\ng", ""]);
        assert_eq!(rows[1], ["x", "y"]);
    }

    #[test]
    fn numbering_skips_taken_names() {
        let t = |c: &Path| c.ends_with("a_2.txt");
        assert_eq!(
            numbered(Path::new("d/a.txt"), t),
            Path::new("d").join("a_3.txt")
        );
        assert_eq!(
            numbered(Path::new("d/noext"), |_| false),
            Path::new("d").join("noext_2")
        );
    }
}
