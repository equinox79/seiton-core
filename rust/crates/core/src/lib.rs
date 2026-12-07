//! Seiton-core の Rust 版（issue #29）。
//!
//! 設計の原則：計画を作る部分は副作用のない関数にし、ファイル読み・LLM 呼び出し・移動は部品として差し込む。
//! 境界は計画 JSON（`schema/plan.schema.json`）。Python 版（`dlorg`）が出す計画と同じものを出すことが、
//! 移植の合格条件（`tests/golden/`）。
//!
//! いまの範囲：走査 → ルール → 問い合わせ（Mock）→ 確定 → 計画（[`plan::plan_folder`]）。LLM は [`engine::Classifier`]
//! として差し込む。まだ無い物は [`plan::plan_folder_with`] の説明を参照（本物の LLM・PDF/Office/zip の本文・進捗と中断など）。

pub mod api;
pub mod apply;
pub mod ask;
pub mod config;
pub mod engine;
pub mod evidence;
pub mod extract;
pub mod llm;
pub mod messages;
pub mod plan;
pub mod rules;
pub mod scan;

pub use config::{Config, Roles};
pub use plan::{Action, Entry, EntryType, Plan, Summary};

/// このクレートのエラー。
#[derive(Debug)]
pub enum Error {
    /// まだ実装していない（移植の途中）。
    NotImplemented(&'static str),
    /// 設定が読めない（JSON・正規表現の誤りなど）。
    Config(String),
    /// クラウドへの送信が確認されていない（何も送っていない）。
    ConsentRequired(String),
    /// 入力（計画 JSON・ログ CSV）が読めない・形が違う。
    Input(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::NotImplemented(what) => write!(f, "not implemented yet: {what}"),
            Error::Config(msg) => write!(f, "config: {msg}"),
            Error::ConsentRequired(msg) | Error::Input(msg) => f.write_str(msg),
        }
    }
}

impl std::error::Error for Error {}

pub type Result<T> = std::result::Result<T, Error>;
