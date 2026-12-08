//! LLM への問い合わせの出口（`dlorg/api.py` の `ask` / `cloud_guard` / `authorize` / `Cache`）。
//!
//! クラウドの安全策はここ 1 か所に集める（`engine::Classifier` として差し込むので、計画づくりは必ずここを通る）：
//! - 機密と判定したファイルは送らない（ルールだけで判定。LLM は使わない）
//! - 画像は別スイッチ（`allow_images`、クラウドの既定は送らない）
//! - 初回は「何が送られるか」を見せて確認。記録は `out/cloud_consent.json`（送信先・モデル・画像・文字数・プロンプトが
//!   変わると再確認）。確認なしでは何も送らない（[`crate::Error::ConsentRequired`]）

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use serde_json::{json, Value};
use sha1::{Digest, Sha1};

use crate::config::Config;
use crate::engine::{Answer, Classifier, Llm, Request};
use crate::extract::{image_b64, pdf_page_png_b64};
use crate::llm::{prompt_version, py_dumps, Client, LlmError};
use crate::messages::msg;
use crate::rules::{has_card_number, Category};
use crate::scan::Item;
use crate::{Error, Result};

// ---------- キャッシュ ----------

/// LLM の回答のキャッシュ（`out/cache_<モデル>_<プロンプト版>.jsonl`）。1 行 1 件、追記のみ。
pub struct Cache {
    path: PathBuf,
    d: HashMap<String, Value>,
}

impl Cache {
    /// 読めない行は飛ばす（壊れていても続行）。ファイルが無ければ空。
    pub fn open(path: &Path) -> Cache {
        let mut d = HashMap::new();
        if let Ok(text) = fs::read_to_string(path) {
            for line in text.lines() {
                if let Ok(v) = serde_json::from_str::<Value>(line) {
                    if let (Some(k), Some(out)) = (v["key"].as_str(), v.get("out")) {
                        d.insert(k.to_string(), out.clone());
                    }
                }
            }
        }
        Cache {
            path: path.to_path_buf(),
            d,
        }
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.d.get(key)
    }

    pub fn put(&mut self, key: &str, out: &Value) {
        self.d.insert(key.to_string(), out.clone());
        let line = py_dumps(&json!({"key": key, "out": out}));
        if let Ok(mut f) = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.path)
        {
            let _ = writeln!(f, "{line}");
        }
    }
}

/// `re.sub(r"[^\w.-]+", "_", s)`（ファイル名に使える形）。
pub fn safe(s: &str) -> String {
    let mut out = String::new();
    let mut in_bad = false;
    for c in s.chars() {
        if c.is_alphanumeric() || matches!(c, '_' | '.' | '-') {
            in_bad = false;
            out.push(c);
        } else if !in_bad {
            in_bad = true;
            out.push('_');
        }
    }
    out
}

/// キャッシュのパス。`label` はモデル名（ollama）または `Client::label()`（プロバイダ名_モデル名）。
pub fn cache_path(out_dir: &Path, label: &str, version: &str) -> PathBuf {
    out_dir.join(format!("cache_{}_{version}.jsonl", safe(label)))
}

// ---------- クラウドの安全策 ----------

/// 画像を見せたいか（画像ファイル、または本文がほぼ無い PDF＝スキャン）。
pub fn wants_image(it: &Item, text: &str) -> bool {
    it.cat == Category::Image || (it.ext == ".pdf" && text.trim().chars().count() < 20)
}

/// クラウドへ送ってはいけない理由（送ってよければ None）。ルールだけで判定する（LLM は使わない）。
/// テーマ＝機密・認証情報、本文のパスワード語、カード番号（Luhn）に当たるものは送らない。
pub fn cloud_guard(cfg: &Config, it: &Item, text: &str) -> Option<String> {
    let sensitive = it.theme == cfg.roles.sensitive
        || (!text.is_empty() && (cfg.has_sensitive_words(text) || has_card_number(text)));
    sensitive.then(|| msg(cfg.lang(), "api.cloud_sensitive", &[]))
}

/// 送る予定の件数（`cloud_guard` と同じ判定を使う＝表示と実際がずれない）。
pub fn cloud_stats(cfg: &Config, client: &Client, pairs: &[(&Item, &str)], images: bool) -> Value {
    let (mut files, mut imgs, mut blocked, mut withheld) = (0, 0, 0, 0);
    for (it, text) in pairs {
        if cloud_guard(cfg, it, text).is_some() {
            blocked += 1;
            continue;
        }
        if wants_image(it, text) {
            if images && client.allow_images {
                imgs += 1;
            } else if it.cat == Category::Image {
                withheld += 1;
                continue;
            }
        }
        files += 1;
    }
    json!({"files": files, "images": imgs, "blocked_sensitive": blocked, "images_withheld": withheld})
}

/// 同意の指紋（送信先・モデル・画像・文字数・プロンプトのどれかが変わると変わる）。
pub fn consent_fingerprint(d: &Value) -> String {
    let keys = [
        "provider",
        "type",
        "host",
        "model",
        "allow_images",
        "text_chars",
        "prompts",
    ];
    let list = Value::Array(keys.iter().map(|k| d[*k].clone()).collect());
    let mut h = Sha1::new();
    h.update(py_dumps(&list).as_bytes());
    h.finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>()[..16]
        .to_string()
}

/// 初回に表示する「何が送られるか」。
pub fn format_disclosure(lang: &str, d: &Value) -> String {
    let s = |k: &str| match &d[k] {
        Value::String(s) => s.clone(),
        Value::Null => "None".to_string(),
        other => other.to_string(),
    };
    let env = d["api_key_env"]
        .as_str()
        .filter(|e| !e.is_empty())
        .map(String::from)
        .unwrap_or_else(|| msg(lang, "api.disc_none", &[]));
    [
        msg(lang, "api.disc_title", &[]),
        msg(
            lang,
            "api.disc_dest",
            &[
                ("provider", &s("provider")),
                ("type", &s("type")),
                ("host", &s("host")),
                ("model", &s("model")),
            ],
        ),
        msg(lang, "api.disc_sends", &[("text_chars", &s("text_chars"))]),
        msg(lang, "api.disc_prompt", &[("prompts", &s("prompts"))]),
        if d["allow_images"].as_bool().unwrap_or(false) {
            msg(lang, "api.disc_images_yes", &[])
        } else {
            msg(lang, "api.disc_images_no", &[])
        },
        msg(
            lang,
            "api.disc_count",
            &[
                ("files", &s("files")),
                ("images", &s("images")),
                ("blocked", &s("blocked_sensitive")),
            ],
        ),
        msg(lang, "api.disc_key", &[("env", &env)]),
        msg(lang, "api.disc_note", &[]),
    ]
    .join("\n")
}

/// クラウドのクライアントに送信を許可する。確認済みの記録（`out_dir/cloud_consent.json`）が無ければ、
/// 送る内容を `confirm(d)` で確認する。送るものが無ければ何もしない。許可されなければ
/// [`Error::ConsentRequired`]。送信先・モデル・画像・文字数・プロンプトが変わったら、また確認する。
pub fn authorize(
    client: &Client,
    out_dir: &Path,
    stats: &Value,
    confirm: Option<&dyn Fn(&Value) -> bool>,
) -> Result<()> {
    if !client.is_cloud || stats["files"].as_u64().unwrap_or(0) == 0 {
        return Ok(());
    }
    let mut d = client.describe();
    for (k, v) in stats.as_object().into_iter().flatten() {
        d[k] = v.clone();
    }
    let fp = consent_fingerprint(&d);
    let path = out_dir.join("cloud_consent.json");
    let mut rec: Value = fs::read_to_string(&path)
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .filter(Value::is_object)
        .unwrap_or_else(|| json!({}));
    if rec[&client.name]["fingerprint"].as_str() == Some(fp.as_str()) {
        client.consented.set(true);
        return Ok(());
    }
    if !confirm.is_some_and(|c| c(&d)) {
        return Err(Error::ConsentRequired(msg(
            &client.lang,
            "api.consent_required",
            &[
                ("provider", d["provider"].as_str().unwrap_or("")),
                ("host", d["host"].as_str().unwrap_or("")),
            ],
        )));
    }
    let _ = fs::create_dir_all(out_dir);
    rec[&client.name] = json!({
        "fingerprint": fp,
        "at": chrono::Local::now().format("%Y-%m-%dT%H:%M:%S").to_string(),
    });
    // Python 版と同じ書き方（indent=1）。
    let mut buf = Vec::new();
    let fmt = serde_json::ser::PrettyFormatter::with_indent(b" ");
    let mut ser = serde_json::Serializer::with_formatter(&mut buf, fmt);
    serde::Serialize::serialize(&rec, &mut ser).map_err(|e| Error::Config(e.to_string()))?;
    fs::write(&path, buf).map_err(|e| Error::Config(format!("{}: {e}", path.display())))?;
    client.consented.set(true);
    Ok(())
}

// ---------- 問い合わせ（キャッシュ・安全策つき） ----------

/// クラウドの初回確認：見せる内容（`describe` と件数）を受け取り、送ってよければ true。
pub type Confirm<'a> = Box<dyn Fn(&Value) -> bool + 'a>;

/// 本物の LLM への問い合わせ。`plan_folder_with` に差し込む。
pub struct Asker<'a> {
    pub client: &'a Client,
    pub cfg: &'a Config,
    /// 同意の記録とキャッシュを置くフォルダ（`out`）。
    pub out_dir: PathBuf,
    /// クラウドの初回確認（`d` を見せて、送ってよければ true）。無ければ、確認済みの記録が無い限り送らない。
    pub confirm: Option<Confirm<'a>>,
    /// 画像も見せる（`--images`）。
    pub images: bool,
    cache: RefCell<Cache>,
    /// 疎通確認で使えないと分かった（#34）。キャッシュにある答えだけ返す。
    offline: Cell<bool>,
}

impl<'a> Asker<'a> {
    pub fn new(
        client: &'a Client,
        cfg: &'a Config,
        out_dir: &Path,
        images: bool,
        confirm: Option<Confirm<'a>>,
    ) -> Asker<'a> {
        let _ = fs::create_dir_all(out_dir);
        let version = prompt_version(cfg, &client.prompts);
        let cache = Cache::open(&cache_path(out_dir, &client.label(), &version));
        Asker {
            client,
            cfg,
            out_dir: out_dir.to_path_buf(),
            confirm,
            images,
            cache: RefCell::new(cache),
            offline: Cell::new(false),
        }
    }
}

impl Classifier for Asker<'_> {
    fn prepare(&self, targets: &[(&Item, &str)]) -> Result<()> {
        if !self.client.is_cloud {
            return Ok(());
        }
        let stats = cloud_stats(self.cfg, self.client, targets, self.images);
        authorize(self.client, &self.out_dir, &stats, self.confirm.as_deref())
    }

    fn classify(&self, req: &Request) -> Result<Answer> {
        let (it, text) = (req.item, req.text);
        let mut use_images = req.use_images;
        if self.client.is_cloud {
            if let Some(why) = cloud_guard(self.cfg, it, text) {
                return Ok(Answer::Skipped(why));
            }
            use_images = use_images && self.client.allow_images;
        }
        let wants_img = wants_image(it, text);
        if it.cat == Category::Image && !use_images {
            return Ok(Answer::None);
        }
        // 画像を見せたかどうかでキャッシュを分ける（画像なしの「中身なし」回答を使い回さない）。
        let key = format!(
            "{}|{}|{}{}",
            it.rel,
            it.size,
            it.mtime as i64,
            if wants_img && use_images { "|img" } else { "" }
        );
        if let Some(hit) = self.cache.borrow().get(&key) {
            return Ok(Answer::Ok(Llm::from_value(hit)));
        }
        if self.offline.get() {
            return Ok(Answer::Offline);
        }
        let px = self.cfg.value["llm"]["image_px"].as_u64().unwrap_or(896) as u32;
        // 画像ファイルは縮小して、スキャン PDF は 1 ページ目の画像を渡す（Python 版と同じ条件）。
        let path = req.root.join(&it.rel);
        let img = if it.cat == Category::Image {
            image_b64(&path, px)
        } else if wants_img && use_images {
            pdf_page_png_b64(&path, px)
        } else {
            None
        };
        let date = crate::engine::local_date(it.mtime);
        match self
            .client
            .classify(&it.name, &date, it.cat.as_str(), text, img.as_deref())
        {
            Ok(out) => {
                let out = Value::Object(out);
                self.cache.borrow_mut().put(&key, &out);
                Ok(Answer::Ok(Llm::from_value(&out)))
            }
            // 確認なしの送信は「エラー扱いで続行」にしない。
            Err(LlmError::ConsentRequired(m)) => Err(Error::ConsentRequired(m)),
            Err(e) => {
                let name = match &e {
                    LlmError::Http { .. } => "LLMHTTPError",
                    _ => "URLError",
                };
                Ok(Answer::Error(format!("{name}: {e}")))
            }
        }
    }

    fn unavailable(&self) -> Option<String> {
        if self.client.is_cloud || self.cfg.value["llm"]["require"].as_bool().unwrap_or(false) {
            return None;
        }
        let timeout = self.cfg.value["schedule"]["health_timeout_sec"]
            .as_f64()
            .unwrap_or(3.0);
        let (ok, why) = self.client.health(timeout);
        self.offline.set(!ok);
        (!ok).then(|| if why.is_empty() { "?".into() } else { why })
    }

    fn prompt_version(&self) -> Option<String> {
        Some(prompt_version(self.cfg, &self.client.prompts))
    }

    fn is_cloud(&self) -> bool {
        self.client.is_cloud
    }
}
