//! スキャン PDF の 1 ページ目の画像化（`extract::pdf_page_png_b64`）。描画はせず、貼られた画像を取り出す。

mod common;

use base64::Engine;
use lopdf::dictionary;
use seiton_core::extract::pdf_page_png_b64;

fn size(b64: &str) -> (u32, u32) {
    let png = base64::engine::general_purpose::STANDARD
        .decode(b64)
        .unwrap();
    assert_eq!(image::guess_format(&png).unwrap(), image::ImageFormat::Png);
    let img = image::load_from_memory(&png).unwrap();
    (img.width(), img.height())
}

#[test]
fn jpeg_page_becomes_a_png_with_the_long_side_px() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("scan.pdf");
    common::scanned_pdf(&p, Some(common::jpeg(1200, 1700)), false, 0);
    // Python 版（ページを長辺 px で描画）と同じ大きさ。
    assert_eq!(size(&pdf_page_png_b64(&p, 896).unwrap()), (632, 896));
    // 小さい画像は px まで拡大する（Python 版の描画と同じ）。
    common::scanned_pdf(&p, Some(common::jpeg(120, 170)), false, 0);
    assert_eq!(size(&pdf_page_png_b64(&p, 340).unwrap()), (240, 340));
}

#[test]
fn flate_gray_rgb_cmyk_and_one_bit_images_and_page_rotation() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("scan.pdf");
    let raw = |cs: &str, bpc: i64, w: i64, h: i64| {
        dictionary! {"Width" => w, "Height" => h, "ColorSpace" => cs, "BitsPerComponent" => bpc}
    };
    // 8 ビットのグレー（Flate）、回転 90 度：縦横が入れ替わる。
    common::scanned_pdf(
        &p,
        Some((raw("DeviceGray", 8, 40, 20), vec![128; 800])),
        true,
        90,
    );
    assert_eq!(size(&pdf_page_png_b64(&p, 100).unwrap()), (50, 100));
    // RGB・CMYK（圧縮なし）。
    common::scanned_pdf(
        &p,
        Some((raw("DeviceRGB", 8, 20, 10), vec![9; 600])),
        false,
        0,
    );
    assert_eq!(size(&pdf_page_png_b64(&p, 100).unwrap()), (100, 50));
    common::scanned_pdf(
        &p,
        Some((raw("DeviceCMYK", 8, 20, 10), vec![9; 800])),
        true,
        0,
    );
    assert_eq!(size(&pdf_page_png_b64(&p, 100).unwrap()), (100, 50));
    // 1 ビットの白黒（行は 8 の倍数に切り上げ：幅 10 → 2 バイト）。
    common::scanned_pdf(
        &p,
        Some((raw("DeviceGray", 1, 10, 4), vec![0xAA; 8])),
        true,
        0,
    );
    assert_eq!(size(&pdf_page_png_b64(&p, 100).unwrap()), (100, 40));
}

#[test]
fn unreadable_images_and_pages_without_images_give_none() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("scan.pdf");
    // CCITT（白黒ファクス形式）は取り出せない。
    let fax = dictionary! {"Width" => 10, "Height" => 10, "ColorSpace" => "DeviceGray",
    "BitsPerComponent" => 1, "Filter" => "CCITTFaxDecode"};
    common::scanned_pdf(&p, Some((fax, vec![0; 16])), false, 0);
    assert!(pdf_page_png_b64(&p, 100).is_none());
    // 中身が足りない（壊れている）。
    let short = dictionary! {"Width" => 100, "Height" => 100, "ColorSpace" => "DeviceRGB", "BitsPerComponent" => 8};
    common::scanned_pdf(&p, Some((short, vec![0; 10])), false, 0);
    assert!(pdf_page_png_b64(&p, 100).is_none());
    // 画像の無いページ、PDF でないファイル。
    common::scanned_pdf(&p, None, false, 0);
    assert!(pdf_page_png_b64(&p, 100).is_none());
    std::fs::write(&p, b"not a pdf").unwrap();
    assert!(pdf_page_png_b64(&p, 100).is_none());
}
