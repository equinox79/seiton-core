//! 計画 JSON の型（`schema/plan.schema.json`）と、計画を作る入口。

use std::collections::{BTreeMap, HashMap};
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::config::Config;
use crate::engine::{apply_rules, finalize, local_date, Answer, Classifier, Mock, Request};
use crate::extract::read;
use crate::messages::why;
use crate::rules::Category;
use crate::scan::{scan, Item, NameSource, ScanOptions, Scanned, Verdict};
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
    /// 疎通確認で LLM を使えなかった理由（このときはルールだけで判定した, #34）。使えたときは無い。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub llm_unavailable: Option<String>,
    /// `llm_unavailable` のとき、LLM の答えなしでルールだけで判定した件数（`llm_targets` に含まない）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub llm_offline: Option<u64>,
    /// `dest_dir` の形。既定（`{year}/{theme}`）のときは無い。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub dest_template: Option<String>,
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
    /// 中身の読み取りの結果（#27。対象直下のファイルの行だけ）。形は `schema/plan.schema.json` の `content`。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub content: Option<serde_json::Value>,
    /// LLM の提案名の根拠（#25。`name_source` が `llm` の行だけ）。形は `schema/plan.schema.json` の `evidence`。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub evidence: Option<serde_json::Value>,
}

/// 計画を作る設定。
#[derive(Debug, Clone, Default)]
pub struct Options {
    /// "ja" / "en"。
    pub language: String,
    /// 対象ごとの扱い（`profiles` のキー）。省略するとフォルダ名から決める（Desktop → desktop、
    /// Documents / My Documents / ドキュメント → documents、それ以外 → default）。
    pub profile: Option<String>,
    /// 画像も LLM に見せる（`--images`）。
    pub images: bool,
    /// LLM に問い合わせる最大件数（0 なら制限なし）。
    pub limit: usize,
    /// 「いま」（UNIX 秒）。古いインストーラの判定に使う。省略すると実際の現在時刻。
    pub now: Option<f64>,
    /// 個人用の設定（`config.local.json` の中身）。同梱の設定の上に重ねる。
    pub local_config: Option<serde_json::Value>,
    /// 走査しない追加のフォルダ（絶対パス）。整理済み・隔離フォルダは、指定しなくても走査しない。
    pub exclude: Vec<std::path::PathBuf>,
}

fn profile_name(root: &Path, options: &Options) -> String {
    if let Some(p) = &options.profile {
        return p.clone();
    }
    let base = root
        .file_name()
        .map(|n| n.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    match base.as_str() {
        "desktop" => "desktop",
        "documents" | "my documents" | "ドキュメント" => "documents",
        _ => "default",
    }
    .to_string()
}

fn strings(v: &serde_json::Value) -> Vec<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default()
}

/// フォルダの整理計画を作る（何も動かさない）。LLM は Mock（キーワードで答えるダミー）。
///
/// 本物の LLM を使うときは [`plan_folder_with`] に [`Classifier`] を渡す（LLM 呼び出しはまだ移植していない）。
pub fn plan_folder(root: &Path, options: &Options) -> Result<Plan> {
    let cfg = Config::load(&options.language, options.local_config.as_ref())?;
    plan_folder_with(root, options, &cfg, &Mock { cfg: &cfg }, "mock", "mock")
}

/// 進み具合（LLM に 1 件問い合わせるごと）。`dlorg/api.py` の `on_progress(done, total, current)`。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Progress {
    pub done: usize,
    pub total: usize,
    /// 対象からの相対パス（`/` 区切り）。
    pub current: String,
}

/// 進捗の通知と中断の合図。
#[derive(Default)]
pub struct Control<'a> {
    /// 1 件判定が終わるごとに呼ぶ。
    pub on_progress: Option<&'a mut dyn FnMut(&Progress)>,
    /// `true` を返すと、次の 1 件の前で止める。そこまでの計画を返し、未判定のものは「要確認」にする
    /// （`cancelled: true`。同じ条件で作り直せば、キャッシュで続きから進む）。
    pub cancel: Option<&'a dyn Fn() -> bool>,
}

/// [`plan_folder`] の LLM 差し替え版（進捗・中断なし）。[`plan_folder_ctl`] を参照。
pub fn plan_folder_with(
    root: &Path,
    options: &Options,
    cfg: &Config,
    classifier: &dyn Classifier,
    model: &str,
    provider: &str,
) -> Result<Plan> {
    plan_folder_ctl(
        root,
        options,
        cfg,
        classifier,
        model,
        provider,
        &mut Control::default(),
    )
}

/// 走査 → ルール → 問い合わせ → 確定 → 計画、の順（`dlorg/api.py` の `_plan_steps` と `to_plan`）。
///
/// まだ無い物：`prompt_version`（出力しない）、画像の取り出し（#30）、`detectors`。
pub fn plan_folder_ctl(
    root: &Path,
    options: &Options,
    cfg: &Config,
    classifier: &dyn Classifier,
    model: &str,
    provider: &str,
    ctl: &mut Control,
) -> Result<Plan> {
    let t0 = std::time::Instant::now();
    let root = std::path::absolute(root).map_err(|e| Error::Config(format!("root: {e}")))?;
    let profile = profile_name(&root, options);
    let prof = cfg.value["profiles"]
        .get(&profile)
        .ok_or_else(|| Error::Config(format!("profile {profile:?} is not defined")))?;
    let template = dest_template(cfg, &profile)?;
    let mut exclude: Vec<std::path::PathBuf> =
        cfg.box_names().iter().map(|n| root.join(n)).collect();
    exclude.extend(options.exclude.iter().cloned());
    let scanned = scan(
        &root,
        &ScanOptions {
            keep_ext: strings(&prof["keep_ext"]),
            keep_folders: prof["keep_folders"].as_bool().unwrap_or(false),
            exclude_folders: strings(&prof["exclude_folders"]),
            exclude,
        },
    );
    let Scanned { mut items, dirs } = scanned;
    let text_chars = cfg.value["llm"]["text_chars"].as_u64().unwrap_or(900) as usize;
    let mut snippets: HashMap<String, String> = HashMap::new();
    // 対象直下のファイルの本文。読み取りの結果は content に残す（#27）。
    for it in items.iter_mut() {
        if it.depth != 0 {
            continue;
        }
        if matches!(it.cat, Category::Pdf | Category::Office | Category::Text) || it.ext == ".zip" {
            let (text, info) = read(&root.join(&it.rel), &it.ext, text_chars);
            snippets.insert(it.rel.clone(), text);
            it.content = Some(info);
        } else {
            let st = if it.cat == Category::Image {
                "image"
            } else {
                "unsupported"
            };
            it.content = Some(serde_json::json!({ "status": st }));
        }
    }
    let now = options.now.unwrap_or_else(|| {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64())
    });
    let extra = apply_rules(cfg, &mut items, &dirs, &snippets, now);

    let mut targets: Vec<usize> = (0..items.len())
        .filter(|&k| items[k].needs_llm && (options.images || items[k].cat != Category::Image))
        .collect();
    if options.limit > 0 {
        targets.truncate(options.limit);
    }
    let empty = String::new();
    let lang = cfg.lang().to_string();
    // クラウドは、何が送られるかの確認（同意）がここで取れなければ、何も送らずに止まる。
    let pairs: Vec<(&Item, &str)> = targets
        .iter()
        .map(|&k| {
            (
                &items[k],
                snippets.get(&items[k].rel).unwrap_or(&empty).as_str(),
            )
        })
        .collect();
    // 問い合わせる対象があるときだけ疎通を確かめる。使えなければルールだけで判定する（#34）。
    let unavailable = if targets.is_empty() {
        None
    } else {
        classifier.unavailable()
    };
    classifier.prepare(&pairs)?;
    let (mut done, mut skipped, mut errors, mut offline, mut cancelled) =
        (0usize, 0u64, 0u64, 0u64, false);
    for (n, &k) in targets.iter().enumerate() {
        if ctl.cancel.is_some_and(|c| c()) {
            cancelled = true;
            break;
        }
        let answer = {
            let it = &items[k];
            if it.cat == Category::Image && !options.images {
                Answer::None
            } else {
                let text = snippets.get(&it.rel).unwrap_or(&empty);
                classifier.classify(&Request {
                    root: &root,
                    item: it,
                    text,
                    use_images: options.images,
                })?
            }
        };
        match answer {
            Answer::None => {}
            Answer::Offline => {
                offline += 1;
                items[k]
                    .reasons
                    .push(why(&lang, "api.llm_offline_reason", &[]));
            }
            Answer::Ok(l) => items[k].llm = Some(l),
            Answer::Skipped(why) => {
                skipped += 1;
                items[k].reasons.push(why);
            }
            Answer::Error(err) => {
                errors += 1;
                let err: String = err.chars().take(80).collect();
                items[k]
                    .reasons
                    .push(why(&lang, "api.llm_error_reason", &[("err", &err)]));
            }
        }
        done = n + 1;
        if let Some(f) = ctl.on_progress.as_mut() {
            f(&Progress {
                done,
                total: targets.len(),
                current: items[k].rel.clone(),
            });
        }
    }
    finalize(cfg, &mut items, &snippets);
    // 中断で未判定のもの：動かさない（apply は「要確認」を見送る）。
    let unfinished = if cancelled { targets.len() - done } else { 0 };
    if cancelled {
        for &k in &targets[done..] {
            items[k].verdict = Verdict::Review;
            items[k].reasons.push(why(&lang, "api.not_judged", &[]));
        }
    }

    let mut entries: Vec<Entry> = items
        .iter()
        .map(|it| {
            let sensitive =
                it.theme == cfg.roles.sensitive || it.llm.as_ref().is_some_and(|l| l.is_sensitive);
            Entry {
                path: it.rel.clone(),
                kind: EntryType::File,
                category: Some(it.cat.as_str().to_string()),
                size: Some(it.size),
                modified: Some(local_date(it.mtime)),
                sha256: (!it.sha256.is_empty()).then(|| it.sha256.clone()),
                action: action_of(it.verdict),
                theme: Some(it.theme.clone()),
                year: Some(it.year.clone()),
                dest_dir: dest_dir(it, &template),
                new_name: (!it.new_name.is_empty()).then(|| it.new_name.clone()),
                name_source: it.name_source.map(|s| {
                    match s {
                        NameSource::Rule => "rule",
                        NameSource::Llm => "llm",
                    }
                    .to_string()
                }),
                sensitive: Some(sensitive),
                reasons: it
                    .reasons
                    .iter()
                    .filter(|r| !r.is_empty())
                    .cloned()
                    .collect(),
                content: it.content.clone(),
                evidence: it.evidence.clone(),
            }
        })
        .collect();
    entries.sort_by(|a, b| a.path.cmp(&b.path));
    for f in extra {
        entries.push(Entry {
            path: f.path,
            kind: EntryType::Folder,
            category: Some("folder".into()),
            size: Some(0),
            modified: None,
            sha256: None,
            action: action_of(f.verdict),
            theme: Some(String::new()),
            year: Some(String::new()),
            dest_dir: String::new(),
            new_name: None,
            name_source: None,
            sensitive: Some(false),
            reasons: vec![f.why],
            content: None,
            evidence: None,
        });
    }
    let count = |a: Action| entries.iter().filter(|e| e.action == a).count() as u64;
    let summary = Summary {
        total: entries.len() as u64,
        keep: count(Action::Keep),
        delete_candidate: count(Action::DeleteCandidate),
        review: count(Action::Review),
        renamed: entries.iter().filter(|e| e.new_name.is_some()).count() as u64,
        sensitive: entries.iter().filter(|e| e.sensitive == Some(true)).count() as u64,
    };
    let rl = &cfg.roles;
    let roles: BTreeMap<String, String> = [
        ("photo", &rl.photo),
        ("it", &rl.it),
        ("sensitive", &rl.sensitive),
        ("other", &rl.other),
        ("photo_kind", &rl.photo_kind),
    ]
    .into_iter()
    .map(|(k, v)| (k.to_string(), v.clone()))
    .collect();
    Ok(Plan {
        schema_version: 1,
        generated_at: Some(chrono::Local::now().format("%Y-%m-%dT%H:%M:%S").to_string()),
        root: Some(root.to_string_lossy().into_owned()),
        model: model.to_string(),
        provider: Some(provider.to_string()),
        profile: Some(profile),
        language: Some(cfg.lang().to_string()),
        roles: Some(roles),
        cloud: Some(classifier.is_cloud()),
        prompt_version: classifier.prompt_version(),
        images: Some(options.images),
        limit: Some(options.limit as u64),
        seconds: Some((t0.elapsed().as_secs_f64() * 10.0).round() / 10.0),
        llm_targets: Some(done as u64 - skipped - offline),
        llm_skipped: Some(skipped),
        cancelled: Some(cancelled),
        llm_unfinished: Some(unfinished as u64),
        llm_errors: Some(errors),
        llm_offline: unavailable.is_some().then_some(offline),
        llm_unavailable: unavailable,
        dest_template: (template != DEST_TEMPLATE).then_some(template),
        summary,
        entries,
    })
}

fn action_of(v: Verdict) -> Action {
    match v {
        Verdict::Keep => Action::Keep,
        Verdict::Delete => Action::DeleteCandidate,
        Verdict::Review => Action::Review,
    }
}

/// 移動先フォルダの既定の形。
pub const DEST_TEMPLATE: &str = "{year}/{theme}";
const DEST_FIELDS: [&str; 3] = ["year", "theme", "category"];

/// 移動先フォルダの形（`api.dest_template`）：プロファイルの `dest_template` → `apply.dest_template` → 既定。
/// 使える置き換えは `{year}` `{theme}` `{category}`。`..`・絶対パス・`\`・`:`・知らない名前は設定の誤り。
pub fn dest_template(cfg: &Config, profile: &str) -> Result<String> {
    let pick = |v: &serde_json::Value| v.as_str().filter(|s| !s.is_empty()).map(String::from);
    let t = pick(&cfg.value["profiles"][profile]["dest_template"])
        .or_else(|| pick(&cfg.value["apply"]["dest_template"]))
        .unwrap_or_else(|| DEST_TEMPLATE.to_string());
    let mut ok = !t.trim_matches('/').is_empty()
        && !t.starts_with('/')
        && !t.contains(['\\', ':'])
        && !t.split('/').any(|p| p == "." || p == "..");
    // {名前} を外したあとに { や } が残っていたら誤り。名前は決まったものだけ。
    let mut rest = String::new();
    let mut s = t.as_str();
    while ok {
        match s.find('{') {
            None => {
                rest.push_str(s);
                break;
            }
            Some(i) => {
                rest.push_str(&s[..i]);
                match s[i + 1..].find(['{', '}']) {
                    Some(j) if s.as_bytes()[i + 1 + j] == b'}' => {
                        ok = DEST_FIELDS.contains(&&s[i + 1..i + 1 + j]);
                        s = &s[i + 2 + j..];
                    }
                    _ => ok = false,
                }
            }
        }
    }
    if !ok || rest.contains('}') {
        let fields = DEST_FIELDS.map(|f| format!("{{{f}}}")).join(" ");
        return Err(Error::Config(crate::messages::msg(
            cfg.lang(),
            "api.dest_template_bad",
            &[("template", &t), ("fields", &fields)],
        )));
    }
    Ok(t)
}

/// 提案フォルダ（対象からの相対、`/` 区切り）。削除候補は空。対象の下のフォルダの中のものは、その最上位フォルダ名を足す。
fn dest_dir(it: &Item, template: &str) -> String {
    if it.verdict == Verdict::Delete {
        return String::new();
    }
    let clean = |s: &str| s.replace(['/', '\\'], "_");
    let base = template
        .replace("{year}", &clean(&it.year))
        .replace("{theme}", &clean(&it.theme))
        .replace("{category}", &clean(it.cat.as_str()));
    if it.depth == 0 {
        base
    } else {
        format!("{base}/{}", it.top)
    }
}
