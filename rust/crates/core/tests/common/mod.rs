//! テスト用の小さな PDF（スキャンした PDF のように、1 ページ目に画像を 1 枚貼っただけのもの）を作る。

use std::path::Path;

use lopdf::{dictionary, Dictionary, Document, Object, Stream};

/// 1 ページの PDF。`image` は (画像の辞書, 中身) 。`compress` で中身を Flate にする。
pub fn scanned_pdf(path: &Path, image: Option<(Dictionary, Vec<u8>)>, compress: bool, rotate: i64) {
    let mut doc = Document::with_version("1.5");
    let pages_id = doc.new_object_id();
    let mut xobjects = Dictionary::new();
    if let Some((mut dict, data)) = image {
        dict.set("Type", "XObject");
        dict.set("Subtype", "Image");
        let mut s = Stream::new(dict, data);
        if compress {
            s.compress().unwrap();
        }
        xobjects.set("Im0", doc.add_object(s));
    }
    let content = doc.add_object(Stream::new(
        dictionary! {},
        b"q 595 0 0 842 0 0 cm /Im0 Do Q".to_vec(),
    ));
    let page = doc.add_object(dictionary! {
        "Type" => "Page",
        "Parent" => pages_id,
        "Contents" => content,
        "MediaBox" => vec![0.into(), 0.into(), 595.into(), 842.into()],
        "Resources" => dictionary! { "XObject" => xobjects },
        "Rotate" => rotate,
    });
    doc.objects.insert(
        pages_id,
        Object::Dictionary(
            dictionary! {"Type" => "Pages", "Kids" => vec![page.into()], "Count" => 1},
        ),
    );
    let catalog = doc.add_object(dictionary! {"Type" => "Catalog", "Pages" => pages_id});
    doc.trailer.set("Root", catalog);
    doc.save(path).unwrap();
}

/// JPEG（DCTDecode）の画像の辞書と中身。
pub fn jpeg(w: u32, h: u32) -> (Dictionary, Vec<u8>) {
    let img = image::RgbImage::from_pixel(w, h, image::Rgb([240, 240, 240]));
    let mut buf = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgb8(img)
        .write_to(&mut buf, image::ImageFormat::Jpeg)
        .unwrap();
    let dict = dictionary! {
        "Width" => w as i64, "Height" => h as i64, "ColorSpace" => "DeviceRGB",
        "BitsPerComponent" => 8, "Filter" => "DCTDecode",
    };
    (dict, buf.into_inner())
}
