//! 設定（`dlorg/data/config.json` と言語別の上書き）の読み込みと、設定に書かれた正規表現のコンパイル。
//!
//! 設定の正規表現は **Python の書式のまま**（先読み・後読み・`(?i)`・`\b` など）。`fancy-regex` で読む。
//! 重ね方は Python 版の `api._merge` / `load_config` と同じ（キー順は「上書き側 → 残り」。
//! `theme_keywords` は上から順に判定するので、順序が結果を決める）。

use fancy_regex::Regex;
use serde_json::{Map, Value};

use crate::{Error, Result};

const BASE_JA: &str = include_str!("../../../../dlorg/data/config.json");
const LOCALE_EN: &str = include_str!("../../../../dlorg/data/locales/en/config.json");

/// 言語別の設定で、重ねずに丸ごと置き換えるキー（`api.REPLACED_BY_LOCALE`）。
const REPLACED_BY_LOCALE: [&str; 1] = ["theme_keywords"];

/// コード側が特別扱いするテーマ名・種類名（設定の `roles`。無い項目は日本語の既定）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Roles {
    pub photo: String,
    pub it: String,
    pub sensitive: String,
    pub other: String,
    pub photo_kind: String,
}

impl Roles {
    fn from_config(v: &Value) -> Roles {
        let get = |k: &str, d: &str| {
            v.get("roles")
                .and_then(|r| r.get(k))
                .and_then(Value::as_str)
                .unwrap_or(d)
                .to_string()
        };
        Roles {
            photo: get("photo", "写真・画像"),
            it: get("it", "PC・IT・ソフト"),
            sensitive: get("sensitive", "機密・認証情報"),
            other: get("other", "その他"),
            photo_kind: get("photo_kind", "写真"),
        }
    }
}

/// 読み込んだ設定。生の JSON（`value`）と、使うたびに作り直さないよう済ませたコンパイル結果を持つ。
#[derive(Debug)]
pub struct Config {
    /// 重ね終わった設定（Python 版の `load_config()` と同じ内容）。
    pub value: Value,
    pub roles: Roles,
    pub(crate) theme_keywords: Vec<(String, Regex)>,
    photo_zip: Regex,
    meaningless_name: Regex,
    sensitive_words: Regex,
}

/// `api._merge`：`over` で `base` を上書きする。辞書は再帰的に重ねる。キー順は「over のキー → base の残り」。
/// `theme_keywords_extra`（テーマ → 足す語の正規表現の並び。訂正から取り込んだ語など。#19）を、
/// `theme_keywords` の各テーマの末尾に `|` でつなぐ。テーマの順（優先順位）は変えない。辞書に無いテーマの分は使わない
/// （`learn.apply_extra`）。
fn apply_extra(cfg: &mut Value) -> Result<()> {
    let Some(extra) = cfg
        .get("theme_keywords_extra")
        .and_then(Value::as_object)
        .cloned()
    else {
        return Ok(());
    };
    for (theme, words) in extra {
        let bad = || Error::Config(format!("theme_keywords_extra[{theme}]"));
        let words = words.as_array().ok_or_else(bad)?;
        let Some(pat) = cfg["theme_keywords"].get_mut(&theme) else {
            continue;
        };
        if words.is_empty() {
            continue;
        }
        let mut p = pat.as_str().ok_or_else(bad)?.to_string();
        for w in words {
            p.push('|');
            p.push_str(w.as_str().ok_or_else(bad)?);
        }
        *pat = Value::String(p);
    }
    Ok(())
}

pub fn merge(base: &Value, over: &Value) -> Value {
    let (Some(b), Some(o)) = (base.as_object(), over.as_object()) else {
        return over.clone();
    };
    let mut out = Map::new();
    for (k, v) in o {
        let merged = match b.get(k) {
            Some(bv) if v.is_object() && bv.is_object() => merge(bv, v),
            _ => v.clone(),
        };
        out.insert(k.clone(), merged);
    }
    for (k, v) in b {
        out.entry(k.clone()).or_insert_with(|| v.clone());
    }
    Value::Object(out)
}

fn compile(what: &str, pat: &str) -> Result<Regex> {
    Regex::new(pat).map_err(|e| Error::Config(format!("{what}: {e}")))
}

impl Config {
    /// 同梱の公開データだけで作る（個人用の上書きなし）。`lang` は `ja` / `en`。
    pub fn bundled(lang: &str) -> Result<Config> {
        Config::load(lang, None)
    }

    /// 同梱の設定 → 言語別の設定 → 個人用の上書き（`local`）の順に重ねる（`api.load_config`）。
    pub fn load(lang: &str, local: Option<&Value>) -> Result<Config> {
        let mut cfg: Value =
            serde_json::from_str(BASE_JA).map_err(|e| Error::Config(e.to_string()))?;
        cfg["language"] = Value::String(lang.to_string());
        if lang != "ja" {
            let text = match lang {
                "en" => LOCALE_EN,
                other => {
                    return Err(Error::Config(format!(
                        "language {other:?} is not bundled (ja, en)"
                    )))
                }
            };
            let over: Value =
                serde_json::from_str(text).map_err(|e| Error::Config(e.to_string()))?;
            let kept: Map<String, Value> = cfg
                .as_object()
                .into_iter()
                .flatten()
                .filter(|(k, _)| {
                    !(over.get(k.as_str()).is_some() && REPLACED_BY_LOCALE.contains(&k.as_str()))
                })
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect();
            cfg = merge(&Value::Object(kept), &over);
        }
        if let Some(local) = local {
            cfg = merge(&cfg, local);
        }
        apply_extra(&mut cfg)?;
        Config::from_value(cfg)
    }

    /// 重ね終わった設定から作る。正規表現が読めなければエラー。
    pub fn from_value(value: Value) -> Result<Config> {
        let s = |k: &str| -> Result<String> {
            value
                .get(k)
                .and_then(Value::as_str)
                .map(str::to_string)
                .ok_or_else(|| Error::Config(format!("{k} is missing")))
        };
        let mut theme_keywords = Vec::new();
        if let Some(map) = value.get("theme_keywords").and_then(Value::as_object) {
            for (theme, pat) in map {
                let pat = pat
                    .as_str()
                    .ok_or_else(|| Error::Config(format!("theme_keywords[{theme}]")))?;
                theme_keywords.push((
                    theme.clone(),
                    compile(&format!("theme_keywords[{theme}]"), pat)?,
                ));
            }
        }
        // sensitive_content_patterns[1]（パスワード等の語）は大文字小文字を区別しない（Python の re.I）。
        let words = value
            .get("sensitive_content_patterns")
            .and_then(|a| a.get(1))
            .and_then(Value::as_str)
            .ok_or_else(|| Error::Config("sensitive_content_patterns[1] is missing".into()))?;
        Ok(Config {
            roles: Roles::from_config(&value),
            theme_keywords,
            photo_zip: compile("photo_zip_pattern", &s("photo_zip_pattern")?)?,
            meaningless_name: compile("meaningless_name_pattern", &s("meaningless_name_pattern")?)?,
            sensitive_words: compile("sensitive_content_patterns[1]", &format!("(?i:{words})"))?,
            value,
        })
    }

    /// 言語（`ja` / `en`）。
    pub fn lang(&self) -> &str {
        self.value["language"].as_str().unwrap_or("ja")
    }

    /// 整理済み・隔離フォルダの名前（この設定のものと、同梱の全言語のもの。別の言語で作られたフォルダも再整理しない）。
    pub fn box_names(&self) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        let mut push = |n: Option<&str>| {
            if let Some(n) = n.filter(|n| !n.is_empty()) {
                if !out.iter().any(|o| o == n) {
                    out.push(n.to_string());
                }
            }
        };
        let a = &self.value["apply"];
        push(Some(a["organized_dir"].as_str().unwrap_or("_整理済み")));
        push(Some(a["quarantine_dir"].as_str().unwrap_or("_to_delete")));
        push(Some("_整理済み"));
        push(Some("_to_delete"));
        if let Ok(en) = serde_json::from_str::<Value>(LOCALE_EN) {
            push(en["apply"]["organized_dir"].as_str());
            push(en["apply"]["quarantine_dir"].as_str());
        }
        out
    }

    /// テーマ名とキーワードの組（設定の順＝判定の優先順）。
    pub fn theme_names(&self) -> impl Iterator<Item = &str> {
        self.theme_keywords.iter().map(|(t, _)| t.as_str())
    }

    /// 写真の書き出し zip（Photos-001.zip など）の名前か。
    pub fn is_photo_zip(&self, name: &str) -> bool {
        self.photo_zip.is_match(name).unwrap_or(false)
    }

    /// 意味のない名前（ハッシュ・UUID・download・無題 など）か。
    pub fn is_meaningless_name(&self, name: &str) -> bool {
        self.meaningless_name.is_match(name).unwrap_or(false)
    }

    /// 本文に「パスワード」などの語があるか。
    pub fn has_sensitive_words(&self, text: &str) -> bool {
        self.sensitive_words.is_match(text).unwrap_or(false)
    }
}
