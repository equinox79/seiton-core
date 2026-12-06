//! Seiton-core の Rust 版（issue #29）。
//!
//! 設計の原則：計画を作る部分は副作用のない関数にし、ファイル読み・LLM 呼び出し・移動は部品として差し込む。
//! 境界は計画 JSON（`schema/plan.schema.json`）。Python 版（`dlorg`）が出す計画と同じものを出すことが、
//! 移植の合格条件（`tests/golden/`）。
//!
//! いまは足場だけ：計画の型（[`plan::Plan`]）と、まだ何も組み立てない [`plan::plan_folder`]。

pub mod config;
pub mod plan;
pub mod rules;

pub use config::{Config, Roles};
pub use plan::{Action, Entry, EntryType, Plan, Summary};

/// このクレートのエラー。
#[derive(Debug)]
pub enum Error {
    /// まだ実装していない（移植の途中）。
    NotImplemented(&'static str),
    /// 設定が読めない（JSON・正規表現の誤りなど）。
    Config(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::NotImplemented(what) => write!(f, "not implemented yet: {what}"),
            Error::Config(msg) => write!(f, "config: {msg}"),
        }
    }
}

impl std::error::Error for Error {}

pub type Result<T> = std::result::Result<T, Error>;
