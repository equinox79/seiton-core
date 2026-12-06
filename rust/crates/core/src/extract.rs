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
fn pdf_text(path: &Path, limit: usize) -> String {
    let Ok(doc) = lopdf::Document::load(path) else {
        return failed("PdfReadError");
    };
    let pages: Vec<String> = doc
        .get_pages()
        .keys()
        .take(2)
        .map(|&n| doc.extract_text(&[n]).unwrap_or_default())
        .collect();
    head_chars(&clean(&pages.join("\n")), limit)
}

/// zip の中身の一覧（先頭 40 件）。
fn zip_list(path: &Path, limit: usize) -> String {
    let Ok(f) = File::open(path) else {
        return failed("OSError");
    };
    let Ok(mut z) = zip::ZipArchive::new(f) else {
        return failed("BadZipFile");
    };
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
    head_chars(
        &format!("（zipの中身の一覧 {}件）\n{head}", names.len()),
        limit,
    )
}

/// Office（.docx .xlsx .pptx .xlsm）の本文：中の XML のタグを外したもの。
fn office_text(path: &Path, limit: usize) -> String {
    static PART: OnceLock<Regex> = OnceLock::new();
    let part = PART.get_or_init(|| {
        Regex::new(r"^(word/document|xl/sharedStrings|ppt/slides/slide\d+)\.xml").unwrap()
    });
    let Ok(f) = File::open(path) else {
        return failed("OSError");
    };
    let Ok(mut z) = zip::ZipArchive::new(f) else {
        return failed("BadZipFile");
    };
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
                return failed("BadZipFile");
            }
        }
        parts.push(utf8_ignore(&raw));
    }
    head_chars(&clean(&parts.join(" ")), limit)
}

/// 本文の先頭 `limit` 文字（整形済み）。取り出せない種類は空文字。壊れていれば `(読み取り失敗: …)`。
///
/// PDF は pypdf と同じ範囲（先頭 2 ページ）。Python 版は PyMuPDF が入っていればそちらを優先するので、
/// その場合は文字の並びが少し違いうる（golden は pypdf で作る）。
pub fn text_of(path: &Path, ext: &str, limit: usize) -> String {
    match ext {
        ".pdf" => return pdf_text(path, limit),
        ".zip" => return zip_list(path, limit),
        ".docx" | ".xlsx" | ".pptx" | ".xlsm" => return office_text(path, limit),
        _ => {}
    }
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
    head_chars(&clean(&utf8_ignore(&raw)), limit)
}
