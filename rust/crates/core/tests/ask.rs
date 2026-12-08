//! 問い合わせの出口（キャッシュ・クラウドの安全策・同意）。通信は差し替えて、実在のサーバーには出ない。
//! 機密の判定・同意の指紋・キャッシュ名は、Python 版の値（`tests/golden/llm/vectors.json`）と照合する。

mod common;

use std::cell::RefCell;
use std::fs;
use std::path::Path;
use std::rc::Rc;

use seiton_core::ask::{
    authorize, cache_path, cloud_guard, cloud_stats, consent_fingerprint, safe, Asker, Cache,
};
use seiton_core::llm::{make_client, Client, LlmError, Transport};
use seiton_core::plan::{plan_folder_with, Options};
use seiton_core::rules::Category;
use seiton_core::scan::{Item, Verdict};
use seiton_core::{Config, Error};
use serde_json::{json, Value};

fn vectors() -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tests/golden/llm/vectors.json");
    serde_json::from_str(&fs::read_to_string(p).unwrap()).unwrap()
}

fn s(v: &Value) -> &str {
    v.as_str().unwrap()
}

fn item(theme: &str) -> Item {
    Item {
        rel: "a.txt".into(),
        name: "a.txt".into(),
        ext: ".txt".into(),
        cat: Category::Text,
        size: 1,
        mtime: 0.0,
        depth: 0,
        top: "a.txt".into(),
        sha256: String::new(),
        theme: theme.into(),
        year: String::new(),
        verdict: Verdict::Keep,
        reasons: vec![],
        new_name: String::new(),
        name_source: None,
        needs_llm: false,
        meaningless: false,
        llm: None,
        evidence: None,
        content: None,
    }
}

#[test]
fn guard_consent_and_names_match_python() {
    let v = vectors();
    for c in v["guard"].as_array().unwrap() {
        let cfg = Config::bundled(s(&c["lang"])).unwrap();
        let got = cloud_guard(&cfg, &item(s(&c["theme"])), s(&c["text"]));
        assert_eq!(
            got.as_deref(),
            c["out"].as_str(),
            "{} {:?} {:?}",
            c["lang"],
            c["theme"],
            c["text"]
        );
    }
    for c in v["consent"].as_array().unwrap() {
        assert_eq!(
            consent_fingerprint(&c["d"]),
            s(&c["fingerprint"]),
            "{}",
            c["d"]
        );
    }
    for c in v["safe"].as_array().unwrap() {
        assert_eq!(safe(s(&c["in"])), s(&c["out"]));
    }
}

// ---------- 偽の通信 ----------

#[derive(Default)]
struct Log {
    posts: RefCell<Vec<Value>>,
}

struct Fake(Rc<Log>);

impl Transport for Fake {
    fn post_json(
        &self,
        url: &str,
        body: &Value,
        _headers: &[(String, String)],
        _t: f64,
        _secrets: &[String],
    ) -> Result<Value, LlmError> {
        self.0
            .posts
            .borrow_mut()
            .push(json!({"url": url, "body": body}));
        let answer = json!({"theme": "お金・保険・公的書類", "doc_date": "2024-03-01", "title": "請求書",
                            "kind": "文書", "is_sensitive": false, "confidence": 0.9});
        Ok(if url.ends_with("/api/chat") {
            json!({"message": {"content": answer.to_string()}})
        } else {
            json!({"content": [{"type": "tool_use", "name": "classify_file", "input": answer}]})
        })
    }

    /// 疎通確認（Ollama の `/api/tags`）には、使うモデルがあると答える。
    fn get_json(&self, url: &str, _: &[(String, String)], _: f64) -> Result<Value, LlmError> {
        if url.ends_with("/api/tags") {
            return Ok(json!({"models": [{"name": "qwen3.5:4b"}]}));
        }
        Err(LlmError::Transport("no GET".into()))
    }
}

fn cfg() -> Config {
    let local = json!({"providers": {
        "claude": {"type": "anthropic", "enabled": true, "api_key_env": "K", "models": ["m"]},
        "cloudimg": {"type": "anthropic", "enabled": true, "api_key_env": "K", "allow_images": true, "models": ["m"]},
    }});
    Config::load("ja", Some(&local)).unwrap()
}

fn client(cfg: &Config, spec: &str, log: &Rc<Log>) -> Client {
    make_client(
        cfg,
        spec,
        &|_| Some("sk-test".into()),
        Box::new(Fake(log.clone())),
        None,
    )
    .unwrap()
}

/// 意味のない名前（LLM に回る）の 3 件：普通・パスワード語あり・カード番号あり。
fn setup() -> tempfile::TempDir {
    let dir = tempfile::tempdir().unwrap();
    fs::write(
        dir.path().join("download-a.txt"),
        "請求書 2024-03-01 保険料",
    )
    .unwrap();
    fs::write(dir.path().join("download-b.txt"), "password: secret").unwrap();
    fs::write(dir.path().join("download-c.txt"), "番号 4012888888881881").unwrap();
    dir
}

fn opts() -> Options {
    Options {
        language: "ja".into(),
        ..Default::default()
    }
}

#[test]
fn cloud_asks_for_consent_and_sends_nothing_without_it() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let (cfg, log) = (cfg(), Rc::new(Log::default()));
    let c = client(&cfg, "claude", &log);
    assert!(c.is_cloud);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let r = plan_folder_with(dir.path(), &opts(), &cfg, &asker, &c.spec(), "claude");
    assert!(matches!(r, Err(Error::ConsentRequired(_))), "{r:?}");
    assert!(log.posts.borrow().is_empty(), "同意なしでは何も送らない");
    assert!(!out.path().join("cloud_consent.json").exists());

    // 確認を断っても同じ。
    let no = Asker::new(&c, &cfg, out.path(), false, Some(Box::new(|_| false)));
    assert!(plan_folder_with(dir.path(), &opts(), &cfg, &no, "m", "claude").is_err());
    assert!(log.posts.borrow().is_empty());
}

#[test]
fn consent_is_remembered_sensitive_files_stay_home_and_answers_are_cached() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let (cfg, log) = (cfg(), Rc::new(Log::default()));
    let c = client(&cfg, "claude", &log);
    let shown = Rc::new(RefCell::new(None::<Value>));
    let seen = shown.clone();
    let asker = Asker::new(
        &c,
        &cfg,
        out.path(),
        false,
        Some(Box::new(move |d: &Value| {
            *seen.borrow_mut() = Some(d.clone());
            true
        })),
    );
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "m", "claude").unwrap();
    // 見せた内容：送るのは 1 件、機密の可能性で送らないのが 2 件。
    let d = shown.borrow().clone().unwrap();
    assert_eq!(d["files"], 1);
    assert_eq!(d["blocked_sensitive"], 2);
    assert_eq!(d["host"], "api.anthropic.com");
    assert_eq!(d["prompts"], "公開用のみ");
    // 送ったのは普通の 1 件だけ。機密の 2 件は送っていない。
    assert_eq!(log.posts.borrow().len(), 1);
    let sent = log.posts.borrow()[0]["body"].to_string();
    assert!(
        sent.contains("保険料") && !sent.contains("secret") && !sent.contains("4012888888881881")
    );
    assert_eq!(plan.llm_skipped, Some(2));
    assert_eq!(plan.llm_targets, Some(1));
    assert_eq!(plan.cloud, Some(true));
    assert!(plan.prompt_version.is_some());
    let by = |n: &str| plan.entries.iter().find(|e| e.path == n).unwrap();
    assert!(by("download-b.txt")
        .reasons
        .contains(&"機密の可能性があるためクラウドLLMには送らない".to_string()));
    assert_eq!(
        by("download-a.txt").new_name.as_deref(),
        Some("2024-03-01_請求書.txt")
    );
    // 記録が残る。
    let rec: Value =
        serde_json::from_str(&fs::read_to_string(out.path().join("cloud_consent.json")).unwrap())
            .unwrap();
    assert_eq!(rec["claude"]["fingerprint"].as_str().unwrap().len(), 16);

    // もう一度：確認は要らず（記録済み）、回答はキャッシュから（通信しない）。
    let again_client = client(&cfg, "claude", &log);
    let again = Asker::new(&again_client, &cfg, out.path(), false, None);
    let plan2 = plan_folder_with(dir.path(), &opts(), &cfg, &again, "m", "claude").unwrap();
    assert_eq!(log.posts.borrow().len(), 1, "キャッシュで通信しない");
    assert_eq!(plan2.entries, plan.entries);
    // キャッシュは 1 件だけ（送らなかった分は入れない）。
    let cache_file = cache_path(
        out.path(),
        &c.label(),
        &seiton_core::llm::prompt_version(&cfg, &c.prompts),
    );
    assert_eq!(fs::read_to_string(&cache_file).unwrap().lines().count(), 1);
}

#[test]
fn consent_is_asked_again_when_what_is_sent_changes() {
    let out = tempfile::tempdir().unwrap();
    let (cfg, log) = (cfg(), Rc::new(Log::default()));
    let stats = json!({"files": 1, "images": 0, "blocked_sensitive": 0, "images_withheld": 0});
    let a = client(&cfg, "claude", &log);
    authorize(&a, out.path(), &stats, Some(&|_| true)).unwrap();
    // 同じ内容なら確認は要らない（confirm が None でも通る）。
    let a2 = client(&cfg, "claude", &log);
    authorize(&a2, out.path(), &stats, None).unwrap();
    assert!(a2.consented.get());
    // 画像を送る設定に変えると、指紋が変わるので、また確認が要る。
    let b = client(&cfg, "cloudimg", &log);
    assert!(authorize(&b, out.path(), &stats, None).is_err());
    assert!(!b.consented.get());
    // 送るものが無ければ、確認は要らない。
    let none = json!({"files": 0, "images": 0, "blocked_sensitive": 3, "images_withheld": 0});
    authorize(&b, out.path(), &none, None).unwrap();
}

#[test]
fn cloud_stats_counts_like_python() {
    let cfg = cfg();
    let log = Rc::new(Log::default());
    let plain = client(&cfg, "claude", &log);
    let with_img = client(&cfg, "cloudimg", &log);
    let mut photo = item("");
    photo.cat = Category::Image;
    let pairs = vec![(&photo, ""), (&photo, "")];
    // 画像を許可しない（allow_images=false）クラウドは、画像を送らず「見送り」に数える。
    let st = cloud_stats(&cfg, &plain, &pairs, true);
    assert_eq!(
        (
            st["files"].as_u64(),
            st["images"].as_u64(),
            st["images_withheld"].as_u64()
        ),
        (Some(0), Some(0), Some(2))
    );
    let st = cloud_stats(&cfg, &with_img, &pairs, true);
    assert_eq!(
        (st["files"].as_u64(), st["images"].as_u64()),
        (Some(2), Some(2))
    );
    let st = cloud_stats(&cfg, &with_img, &pairs, false);
    assert_eq!(
        (
            st["files"].as_u64(),
            st["images"].as_u64(),
            st["images_withheld"].as_u64()
        ),
        (Some(0), Some(0), Some(2))
    );
}

#[test]
fn local_provider_needs_no_consent_and_errors_become_reasons() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let (cfg, log) = (Config::bundled("ja").unwrap(), Rc::new(Log::default()));
    let c = client(&cfg, "qwen3.5:4b", &log);
    assert!(!c.is_cloud);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    // ローカルは機密も問い合わせる（外に出ない）。3 件とも送った。
    assert_eq!(log.posts.borrow().len(), 3);
    assert_eq!(plan.cloud, Some(false));
    assert_eq!(plan.llm_skipped, Some(0));
    assert!(!out.path().join("cloud_consent.json").exists());
}

#[test]
fn images_are_resized_and_only_sent_when_asked() {
    use base64::Engine;
    let (dir, out) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    // 1200x600 の PNG（長辺 896 に縮小される）。
    let img = image::RgbImage::from_pixel(1200, 600, image::Rgb([200, 30, 30]));
    img.save(dir.path().join("download.png")).unwrap();
    let (cfg, log) = (Config::bundled("ja").unwrap(), Rc::new(Log::default()));
    let c = client(&cfg, "qwen3.5:4b", &log);

    // --images なし：画像は問い合わせない。
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    plan_folder_with(dir.path(), &opts(), &cfg, &asker, "m", "ollama").unwrap();
    assert!(log.posts.borrow().is_empty());

    // --images あり：縮小した PNG を base64 で渡す。
    let o = Options {
        images: true,
        ..opts()
    };
    let asker = Asker::new(&c, &cfg, out.path(), true, None);
    plan_folder_with(dir.path(), &o, &cfg, &asker, "m", "ollama").unwrap();
    let posts = log.posts.borrow();
    assert_eq!(posts.len(), 1);
    let b64 = posts[0]["body"]["messages"]
        .as_array()
        .unwrap()
        .last()
        .unwrap()["images"][0]
        .as_str()
        .unwrap()
        .to_string();
    let png = base64::engine::general_purpose::STANDARD
        .decode(b64)
        .unwrap();
    let small = image::load_from_memory(&png).unwrap();
    assert_eq!((small.width(), small.height()), (896, 448));
}

#[test]
fn scanned_pdf_page_is_sent_as_an_image_only_with_images() {
    use base64::Engine;
    let (dir, out) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    common::scanned_pdf(
        &dir.path().join("download.pdf"),
        Some(common::jpeg(1200, 1700)),
        false,
        0,
    );
    let (cfg, log) = (Config::bundled("ja").unwrap(), Rc::new(Log::default()));
    let c = client(&cfg, "qwen3.5:4b", &log);
    let last = |i: usize| {
        log.posts.borrow()[i]["body"]["messages"]
            .as_array()
            .unwrap()
            .last()
            .unwrap()
            .clone()
    };

    // --images なし：本文の無い PDF として問い合わせる（画像は付けない）。
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    plan_folder_with(dir.path(), &opts(), &cfg, &asker, "m", "ollama").unwrap();
    assert_eq!(log.posts.borrow().len(), 1);
    assert!(last(0).get("images").is_none());

    // --images あり：1 ページ目の画像（長辺 896）を付ける。キャッシュは画像の有無で分かれる。
    let o = Options {
        images: true,
        ..opts()
    };
    let asker = Asker::new(&c, &cfg, out.path(), true, None);
    plan_folder_with(dir.path(), &o, &cfg, &asker, "m", "ollama").unwrap();
    assert_eq!(log.posts.borrow().len(), 2);
    let png = base64::engine::general_purpose::STANDARD
        .decode(last(1)["images"][0].as_str().unwrap())
        .unwrap();
    let img = image::load_from_memory(&png).unwrap();
    assert_eq!((img.width(), img.height()), (632, 896));
}

#[test]
fn broken_cache_lines_are_skipped() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("c.jsonl");
    fs::write(
        &p,
        "not json\n{\"key\": \"k\", \"out\": {\"a\": 1}}\n{\"key\": 3}\n\n",
    )
    .unwrap();
    let mut c = Cache::open(&p);
    assert_eq!(c.get("k"), Some(&json!({"a": 1})));
    c.put("j", &json!({"b": "日本語"}));
    let c2 = Cache::open(&p);
    assert_eq!(c2.get("j"), Some(&json!({"b": "日本語"})));
    assert!(fs::read_to_string(&p)
        .unwrap()
        .contains(r#"{"key": "j", "out": {"b": "日本語"}}"#));
}
