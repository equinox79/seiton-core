//! 計画 JSON の型（`schema/plan.schema.json`）と、計画を作る入口。

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::{Error, Result};

/// 計画（schema_version 1）。パスは対象フォルダからの相対で、区切りは `/`。
///
/// 実行のたびに変わる項目（`generated_at` など）は省略できる。省略したものは書き出さない
/// （golden の `expected` がこの形で、読んで書き戻しても同じ JSON になる）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Plan {
    pub schema_version: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub generated_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub root: Option<String>,
    pub model: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub provider: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profile: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub language: Option<String>,
    /// 特別扱いするテーマ名・種類名（photo / it / sensitive / other / photo_kind）。言語ごとに違う。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub roles: Option<BTreeMap<String, String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cloud: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub prompt_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub images: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub limit: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub seconds: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub llm_targets: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub llm_skipped: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cancelled: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub llm_unfinished: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub llm_errors: Option<u64>,
    pub summary: Summary,
    pub entries: Vec<Entry>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Summary {
    pub total: u64,
    pub keep: u64,
    pub delete_candidate: u64,
    pub review: u64,
    pub renamed: u64,
    pub sensitive: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum EntryType {
    File,
    Folder,
}

/// keep＝整理して残す／delete_candidate＝削除候補（ルール判定のみ。LLM は使わない）／review＝人が確認。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Action {
    Keep,
    DeleteCandidate,
    Review,
}

/// 値が無いとき（null）も書き出す項目は `Option` のまま（`skip_serializing_if` を付けない）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    pub path: String,
    #[serde(rename = "type")]
    pub kind: EntryType,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub category: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub size: Option<u64>,
    /// 更新日 YYYY-MM-DD。
    #[serde(default)]
    pub modified: Option<String>,
    /// 同サイズのファイルがある場合だけ計算される。
    #[serde(default)]
    pub sha256: Option<String>,
    pub action: Action,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub theme: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub year: Option<String>,
    /// 提案フォルダ（年/テーマ[/元の最上位フォルダ]）。delete_candidate・folder は空。
    pub dest_dir: String,
    /// 提案ファイル名。None なら名前は変えない。
    #[serde(default)]
    pub new_name: Option<String>,
    /// "rule" / "llm"。
    #[serde(default)]
    pub name_source: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sensitive: Option<bool>,
    pub reasons: Vec<String>,
}

/// 計画を作る設定。いまは足場で、項目は移植しながら増やす。
#[derive(Debug, Clone, Default)]
pub struct Options {
    /// "ja" / "en"。
    pub language: String,
}

/// フォルダの整理計画を作る（何も動かさない）。
///
/// **未実装**。実装する順番は ルール → LLM 呼び出し → 本文の取り出し → 計画の組み立て
/// （進捗・中断つき）。いまは常に [`Error::NotImplemented`] を返す。
pub fn plan_folder(_root: &Path, _options: &Options) -> Result<Plan> {
    Err(Error::NotImplemented("plan_folder"))
}
