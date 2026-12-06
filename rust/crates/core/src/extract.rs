//! ファイルの中身（本文）の取り出し（`dlorg/extract.py` の `text_of`）。読み取りのみ。
//!
//! いまは **テキスト系**（.txt .md .csv .json .xml .log .html .htm .ics .vcf .yaml .yml）だけ。
//! PDF・Office（.docx など）・zip の中身は未対応で、空文字を返す（Python 版は本文／一覧を返す）。

use std::fs::File;
use std::io::Read;
use std::path::Path;
use std::sync::OnceLock;

use fancy_regex::Regex;

fn clean(t: &str) -> String {
    // 順序も Python 版と同じ：タグ → 空白の連続 → 改行まわり → 前後。
    static RES: OnceLock<[Regex; 3]> = OnceLock::new();
    let [tag, blanks, nl] = RES.get_or_init(|| {
        [
            Regex::new(r"<[^>]+>").unwrap(),
            Regex::new(r"[ \t\u{3000}]+").unwrap(),
            Regex::new(r"\s*\n\s*").unwrap(),
        ]
    });
    let t = tag.replace_all(t, " ");
    let t = blanks.replace_all(&t, " ");
    let t = nl.replace_all(&t, "\n");
    t.trim().to_string()
}

fn head_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

fn is_text_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".txt"
            | ".md"
            | ".csv"
            | ".json"
            | ".xml"
            | ".log"
            | ".html"
            | ".htm"
            | ".ics"
            | ".vcf"
            | ".yaml"
            | ".yml"
    )
}

/// 本文の先頭 `limit` 文字（整形済み）。取り出せない種類は空文字。壊れていれば `(読み取り失敗: …)`。
pub fn text_of(path: &Path, ext: &str, limit: usize) -> String {
    if !is_text_ext(ext) {
        return String::new();
    }
    let mut raw = Vec::new();
    let read = File::open(path).and_then(|f| f.take((limit * 4) as u64).read_to_end(&mut raw));
    if let Err(e) = read {
        return format!("(読み取り失敗: {:?})", e.kind());
    }
    // utf-8 → cp932 → utf-8（不正な並びは捨てる）の順。末尾が途中で切れた utf-8 は cp932 側に回る（Python 版と同じ）。
    if let Ok(s) = std::str::from_utf8(&raw) {
        return head_chars(&clean(s), limit);
    }
    let (s, _, bad) = encoding_rs::SHIFT_JIS.decode(&raw);
    if !bad {
        return head_chars(&clean(&s), limit);
    }
    // Python の decode("utf-8", "ignore")：不正なバイトは捨てる。
    let ignored: String = raw.utf8_chunks().map(|c| c.valid()).collect();
    head_chars(&clean(&ignored), limit)
}
