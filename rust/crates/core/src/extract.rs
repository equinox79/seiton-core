//! ファイルの中身（本文）の取り出し（`dlorg/extract.py` の `text_of`）。読み取りのみ。
//!
//! テキスト系（.txt .md .csv .json .xml .log .html .htm .ics .vcf .yaml .yml）、PDF、Office XML（.docx .xlsx .pptx .xlsm）、
//! zip の中身一覧、画像の縮小（[`image_b64`]）。スキャン PDF の 1 ページ目の画像化は未対応（PDF の描画が要る）。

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

fn is_office_ext(ext: &str) -> bool {
    matches!(ext, ".docx" | ".xlsx" | ".pptx" | ".xlsm")
}

/// 読み取りの失敗：(本文に入れる例外名, `content.reason`)。reason は `broken`（壊れている）か `io`（開けない）。
type Failure = (String, &'static str);

fn broken(kind: &str) -> Failure {
    (kind.to_string(), "broken")
}

fn failed(kind: &str) -> String {
    format!("(読み取り失敗: {kind})")
}

/// 画像を長辺 `px` に縮小して PNG（base64）にする（VRAM と時間の節約。縮小のみで拡大しない）。
/// 読めない形式（HEIC など）は、元のファイルをそのまま base64 にする（6MB 未満のときだけ）。
/// 縮小の補間が Python 版（Pillow / PyMuPDF）と違うので、ピクセルは一致しない。
pub fn image_b64(path: &Path, px: u32) -> Option<String> {
    use base64::Engine;
    let b64 = |b: &[u8]| base64::engine::general_purpose::STANDARD.encode(b);
    if let Ok(img) = image::open(path) {
        let img = if img.width().max(img.height()) > px {
            img.resize(px, px, image::imageops::FilterType::CatmullRom)
        } else {
            img
        };
        let mut buf = std::io::Cursor::new(Vec::new());
        if img.write_to(&mut buf, image::ImageFormat::Png).is_ok() {
            return Some(b64(buf.get_ref()));
        }
    }
    let data = std::fs::read(path).ok()?;
    (data.len() < 6_000_000).then(|| b64(&data))
}

/// 不正なバイトを捨てて UTF-8 にする（Python の `decode("utf-8", "ignore")`）。
fn utf8_ignore(raw: &[u8]) -> String {
    raw.utf8_chunks().map(|c| c.valid()).collect()
}

/// PDF の先頭 2 ページの本文（pypdf と同じ範囲）。
fn pdf_text(path: &Path) -> Result<String, Failure> {
    let doc = lopdf::Document::load(path).map_err(|e| match e {
        lopdf::Error::IO(_) => ("OSError".to_string(), "io"),
        _ => broken("PdfReadError"),
    })?;
    let pages: Vec<String> = doc
        .get_pages()
        .keys()
        .take(2)
        .map(|&n| doc.extract_text(&[n]).unwrap_or_default())
        .collect();
    Ok(clean(&pages.join("\n")))
}

fn open_zip(path: &Path) -> Result<zip::ZipArchive<File>, Failure> {
    let f = File::open(path).map_err(|_| ("OSError".to_string(), "io"))?;
    zip::ZipArchive::new(f).map_err(|_| broken("BadZipFile"))
}

/// zip の中身の一覧（先頭 40 件）。
fn zip_list(path: &Path) -> Result<String, Failure> {
    let mut z = open_zip(path)?;
    let mut names = Vec::new();
    for i in 0..z.len() {
        if let Ok(e) = z.by_index_raw(i) {
            if !e.name().ends_with('/') {
                names.push(e.name().to_string());
            }
        }
    }
    let head = names
        .iter()
        .take(40)
        .cloned()
        .collect::<Vec<_>>()
        .join("\n");
    Ok(format!("（zipの中身の一覧 {}件）\n{head}", names.len()))
}

/// Office（.docx .xlsx .pptx .xlsm）の本文：中の XML のタグを外したもの。
fn office_text(path: &Path) -> Result<String, Failure> {
    static PART: OnceLock<Regex> = OnceLock::new();
    let part = PART.get_or_init(|| {
        Regex::new(r"^(word/document|xl/sharedStrings|ppt/slides/slide\d+)\.xml").unwrap()
    });
    let mut z = open_zip(path)?;
    let mut names: Vec<String> = z
        .file_names()
        .filter(|n| part.is_match(n).unwrap_or(false))
        .map(String::from)
        .collect();
    names.sort();
    let mut parts = Vec::new();
    for n in names {
        let mut raw = Vec::new();
        if let Ok(mut e) = z.by_name(&n) {
            if e.read_to_end(&mut raw).is_err() {
                return Err(broken("BadZipFile"));
            }
        }
        parts.push(utf8_ignore(&raw));
    }
    Ok(clean(&parts.join(" ")))
}

/// BOM の無い UTF-16 の見分け（英数字が多いと、偶数／奇数の位置に 0 が並ぶ）。`dlorg/extract.py` の `_utf16_without_bom`。
fn utf16_without_bom(raw: &[u8]) -> Option<&'static str> {
    let head = &raw[..raw.len().min(400)];
    let pairs = head.len() / 2;
    if pairs < 4 {
        return None;
    }
    let even = (0..pairs).filter(|k| head[2 * k] == 0).count();
    let odd = (0..pairs).filter(|k| head[2 * k + 1] == 0).count();
    let enough = |n: usize| n as f64 >= pairs as f64 * 0.3;
    if enough(odd) && even == 0 {
        Some("utf-16-le")
    } else if enough(even) && odd == 0 {
        Some("utf-16-be")
    } else {
        None
    }
}

/// 1 つの文字コードで、不正なバイトなしに読めれば文字列。
fn decode_strict(enc: &str, b: &[u8]) -> Option<String> {
    let coding = match enc {
        "utf-8" | "utf-8-sig" => return std::str::from_utf8(b).ok().map(String::from),
        "cp932" => encoding_rs::SHIFT_JIS,
        "utf-16-le" => encoding_rs::UTF_16LE,
        _ => encoding_rs::UTF_16BE,
    };
    let (s, bad) = coding.decode_without_bom_handling(b);
    (!bad).then(|| s.into_owned())
}

/// テキストのバイト列を文字にする（`dlorg/extract.py` の `_decode`）。(文字列, 文字コードの名前)。
/// BOM → BOM の無い UTF-16 → UTF-8 → cp932 → UTF-8（不正なバイトは捨てる＝unknown）。
/// `cut`（途中までしか読んでいない）なら、末尾で切れた 1 文字は捨てる。
fn decode_text(raw: &[u8], cut: bool) -> (String, &'static str) {
    let (cands, raw): (Vec<&'static str>, &[u8]) =
        if let Some(r) = raw.strip_prefix(b"\xef\xbb\xbf") {
            (vec!["utf-8-sig"], r)
        } else if let Some(r) = raw.strip_prefix(b"\xff\xfe") {
            (vec!["utf-16-le"], r)
        } else if let Some(r) = raw.strip_prefix(b"\xfe\xff") {
            (vec!["utf-16-be"], r)
        } else if let Some(u16) = utf16_without_bom(raw) {
            (vec![u16], raw)
        } else {
            (vec!["utf-8", "cp932"], raw)
        };
    for enc in cands {
        let (body, drops): (&[u8], Vec<usize>) = if enc.starts_with("utf-16") {
            let body = &raw[..raw.len() - raw.len() % 2];
            (body, if cut { vec![0, 2] } else { vec![0] })
        } else if !cut {
            (raw, vec![0])
        } else if enc.starts_with("utf-8") {
            (raw, vec![0, 1, 2, 3])
        } else {
            (raw, vec![0, 1])
        };
        for d in drops {
            if d > body.len() {
                continue;
            }
            if let Some(s) = decode_strict(enc, &body[..body.len() - d]) {
                return (s, enc);
            }
        }
    }
    (utf8_ignore(raw), "unknown")
}

/// 本文の先頭 `limit` 文字（整形済み）と、読み取りの結果（計画の `content`。#27）。`dlorg/extract.py` の `read`。
///
/// status：text／listing（zip の一覧）／empty（文字が無い）／unsupported（読まない形式）／error（reason は broken / io）。
/// 画像（image）は呼び出し側で決める。PDF は pypdf と同じ範囲（先頭 2 ページ）。Python 版は PyMuPDF が入っていれば
/// そちらを優先するので、その場合は文字の並びが少し違いうる（golden は pypdf で作る）。
pub fn read(path: &Path, ext: &str, limit: usize) -> (String, serde_json::Value) {
    use serde_json::json;
    let done = |r: Result<String, Failure>, status: Option<&str>| match r {
        Ok(t) => {
            let t = head_chars(&t, limit);
            let st = status.unwrap_or(if t.trim().is_empty() { "empty" } else { "text" });
            (t, json!({"status": st}))
        }
        Err((kind, reason)) => (failed(&kind), json!({"status": "error", "reason": reason})),
    };
    if ext == ".pdf" {
        return done(pdf_text(path), None);
    }
    if ext == ".zip" {
        return done(zip_list(path), Some("listing"));
    }
    if is_office_ext(ext) {
        return done(office_text(path), None);
    }
    if !is_text_ext(ext) {
        return (String::new(), json!({"status": "unsupported"}));
    }
    let want = limit * 4;
    let mut raw = Vec::new();
    let r = File::open(path).and_then(|f| f.take(want as u64 + 1).read_to_end(&mut raw));
    if let Err(e) = r {
        return (
            format!("(読み取り失敗: {:?})", e.kind()),
            json!({"status": "error", "reason": "io"}),
        );
    }
    let cut = raw.len() > want;
    raw.truncate(want);
    let (s, enc) = decode_text(&raw, cut);
    let (t, mut info) = done(Ok(clean(&s)), None);
    info["encoding"] = json!(enc);
    (t, info)
}

/// 本文の先頭 `limit` 文字（整形済み）。取り出せない種類は空文字。壊れていれば `(読み取り失敗: …)`。[`read`] の文字列だけ。
pub fn text_of(path: &Path, ext: &str, limit: usize) -> String {
    read(path, ext, limit).0
}
