//! 計画の中身を決める部分（`dlorg/rules.py` の `apply_rules` / `finalize` と、`dlorg/llm.py` の `Mock`）。
//! ファイルには触れない。LLM は [`Classifier`] として差し込む（このクレートには Mock だけ）。

use std::collections::{HashMap, HashSet};

use fancy_regex::Regex;

use crate::config::Config;
use crate::messages::why;
use crate::rules::{
    app_key, has_card_number, has_copy_suffix, keyword_theme, normalize_name, sanitize,
    year_from_name, Category,
};
use crate::scan::{splitext, Item, NameSource, Verdict};

/// LLM（または Mock）の答え。空文字は「無し」。
#[derive(Debug, Clone, Default)]
pub struct Llm {
    pub theme: String,
    pub doc_date: String,
    pub title: String,
    pub kind: String,
    pub is_sensitive: bool,
    pub confidence: f64,
}

/// 1 件の問い合わせの入力。
pub struct Request<'a> {
    pub root: &'a std::path::Path,
    pub item: &'a Item,
    /// 取り出した本文（無ければ空）。
    pub text: &'a str,
    /// 画像も見せてよいか（`--images`）。
    pub use_images: bool,
}

/// 問い合わせの結果（Python 版の `api.ask` の戻り値）。
#[derive(Debug, Clone)]
pub enum Answer {
    /// 答えが無い（画像を見せない設定の画像、など）。
    None,
    Ok(Llm),
    /// 送らなかった（クラウドの安全策など）。理由が計画の `reasons` に入る。
    Skipped(String),
    /// 失敗した（接続・応答の形式など）。理由が計画の `reasons` に入る。
    Error(String),
    /// LLM を使えないので問い合わせなかった（[`Classifier::unavailable`] のあと。ルールだけで判定する, #34）。
    Offline,
}

/// LLM への問い合わせ。キャッシュ・クラウドの安全策・画像の取り出しは、この中（`api.ask` 相当）で行う。
pub trait Classifier {
    /// 問い合わせを始める前に 1 度呼ぶ（対象は（項目, 本文）の組）。クラウドの送信確認など。
    /// 確認が取れなければ [`crate::Error::ConsentRequired`] を返す（何も送らずに計画づくりを止める）。
    fn prepare(&self, _targets: &[(&Item, &str)]) -> crate::Result<()> {
        Ok(())
    }

    /// 問い合わせの前の疎通確認（問い合わせる対象があるときだけ、[`Self::prepare`] の前に 1 度呼ぶ）。
    /// 使えなければ理由を返し、以後の [`Self::classify`] はキャッシュにある答えか [`Answer::Offline`] を返す
    /// （計画はルールだけで判定する, #34）。設定の `llm.require` が真・クラウドなら確かめない（`None`）。
    fn unavailable(&self) -> Option<String> {
        None
    }

    /// 1 件の問い合わせ。`Err` は計画づくりを止める（確認なしの送信など）。1 件の失敗は [`Answer::Error`]。
    fn classify(&self, req: &Request) -> crate::Result<Answer>;

    /// 計画の `prompt_version`（キャッシュ・同意の指紋に使う版）。
    fn prompt_version(&self) -> Option<String> {
        None
    }

    /// 外部（クラウド）に送るものか。
    fn is_cloud(&self) -> bool {
        false
    }
}

impl Llm {
    /// LLM の答え（辞書）から。足りない項目は空・偽・0。
    pub fn from_value(v: &serde_json::Value) -> Llm {
        let text = |k: &str| v[k].as_str().unwrap_or("").to_string();
        let truthy = match &v["is_sensitive"] {
            serde_json::Value::Bool(b) => *b,
            serde_json::Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
            serde_json::Value::String(s) => !s.is_empty(),
            _ => false,
        };
        let confidence = match &v["confidence"] {
            serde_json::Value::Number(n) => n.as_f64().unwrap_or(0.0),
            serde_json::Value::String(s) => s.trim().parse().unwrap_or(0.0),
            _ => 0.0,
        };
        Llm {
            theme: text("theme"),
            doc_date: text("doc_date"),
            title: text("title"),
            kind: text("kind"),
            is_sensitive: truthy,
            confidence,
        }
    }
}

/// Ollama なしで動くダミー（キーワードで答える）。`dlorg/llm.py` の `Mock`。
pub struct Mock<'a> {
    pub cfg: &'a Config,
}

impl Classifier for Mock<'_> {
    fn classify(&self, req: &Request) -> crate::Result<Answer> {
        Ok(Answer::Ok(self.mock(
            &req.item.name,
            req.item.cat,
            req.text,
        )))
    }

    fn prompt_version(&self) -> Option<String> {
        let themes: Vec<String> = self.cfg.value["themes"]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|t| t.as_str().map(String::from))
                    .collect()
            })
            .unwrap_or_default();
        Some(crate::llm::prompt_version(
            self.cfg,
            &crate::llm::Prompts::bundled(self.cfg.lang(), &themes)
                .with_rules(crate::llm::user_rules(self.cfg), self.cfg.lang()),
        ))
    }
}

impl Mock<'_> {
    fn mock(&self, name: &str, cat: Category, text: &str) -> Llm {
        let mut theme = keyword_theme(self.cfg, name, name, cat, text);
        if theme.is_empty() {
            theme = self.cfg.roles.other.clone();
        }
        static DATE: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
        static WS: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
        let date_re =
            DATE.get_or_init(|| Regex::new(r"(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})").unwrap());
        let doc_date = match date_re.captures(text) {
            Ok(Some(m)) => {
                let n = |i: usize| m[i].parse::<u32>().unwrap_or(0);
                format!("{}-{:02}-{:02}", &m[1], n(2), n(3))
            }
            _ => String::new(),
        };
        let src = if text.is_empty() { name } else { text };
        let ws = WS.get_or_init(|| Regex::new(r"\s+").unwrap());
        let joined = ws.replace_all(src.trim(), "_");
        let title: String = joined.chars().take(20).collect();
        Llm {
            theme,
            doc_date,
            title: if title.is_empty() {
                "不明".to_string()
            } else {
                title
            },
            kind: "文書".to_string(),
            is_sensitive: false,
            confidence: 0.3,
        }
    }
}

/// 計画に行として足す、フォルダの判定。
pub struct ExtraFolder {
    pub verdict: Verdict,
    pub path: String,
    pub why: String,
}

fn rule_strings(cfg: &Config, key: &str) -> Vec<String> {
    cfg.value["rules"][key]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|v| v.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default()
}

fn is_driver_dir(items: &[&Item]) -> bool {
    const DRIVER_EXT: [&str; 11] = [
        ".inf", ".cat", ".sys", ".dll", ".dl_", ".ch_", ".in_", ".da_", ".ex_", ".dsi", ".cab",
    ];
    if items.len() < 3 {
        return false;
    }
    let hit = items
        .iter()
        .filter(|i| DRIVER_EXT.contains(&i.ext.as_str()))
        .count();
    hit as f64 / items.len() as f64 >= 0.4
}

/// ルールを当てる（重複・旧版・途中ファイル・ドライバ・保存ページ・機密・ルール改名・LLM に回すか）。
/// `snippets`：相対パス → 本文。`now`：UNIX 秒。空フォルダ・仮名フォルダは行として返す。
pub fn apply_rules(
    cfg: &Config,
    items: &mut [Item],
    dirs: &std::collections::BTreeMap<String, usize>,
    snippets: &HashMap<String, String>,
    now: f64,
) -> Vec<ExtraFolder> {
    let lang = cfg.lang().to_string();
    let w = |key: &str, args: &[(&str, &str)]| why(&lang, key, args);
    let stale_days = cfg.value["rules"]["installer_stale_days"].clone();
    let stale = stale_days.as_f64().unwrap_or(90.0);
    let never_delete = rule_strings(cfg, "never_delete_themes");
    let llm_files = rule_strings(cfg, "llm_file_types");
    let llm_images = rule_strings(cfg, "llm_image_types");
    let rl = &cfg.roles;

    let existing_lower: HashSet<String> = items
        .iter()
        .filter(|i| i.depth == 0)
        .map(|i| i.name.to_lowercase())
        .collect();
    let top_dirs: Vec<&String> = dirs.keys().filter(|d| !d.contains('/')).collect();
    let mut by_top: HashMap<&str, Vec<&Item>> = HashMap::new();
    for i in items.iter().filter(|i| i.depth > 0) {
        by_top.entry(i.top.as_str()).or_default().push(i);
    }
    let driver_dirs: HashSet<String> = top_dirs
        .iter()
        .filter(|d| is_driver_dir(by_top.get(d.as_str()).map_or(&[][..], |v| v)))
        .map(|d| d.to_string())
        .collect();
    let saved_page_dirs: HashSet<String> = top_dirs
        .iter()
        .filter(|d| d.ends_with("_files"))
        .map(|d| d.to_string())
        .collect();

    // 重複：残す側を決める（(n)なし → 浅い → 古い → 短いパス。同点なら先のもの）。
    let mut groups: HashMap<&str, Vec<usize>> = HashMap::new();
    for (k, i) in items.iter().enumerate() {
        if !i.sha256.is_empty() {
            groups.entry(i.sha256.as_str()).or_default().push(k);
        }
    }
    let mut dup_keep: HashMap<String, String> = HashMap::new();
    for g in groups.values().filter(|g| g.len() > 1) {
        let key = |k: usize| {
            let x = &items[k];
            (
                has_copy_suffix(&x.name),
                x.depth,
                x.mtime,
                x.rel.chars().count(),
            )
        };
        let keep = g.iter().copied().fold(g[0], |best, k| {
            let (a, b) = (key(k), key(best));
            let less = (a.0, a.1)
                .cmp(&(b.0, b.1))
                .then(a.2.partial_cmp(&b.2).unwrap_or(std::cmp::Ordering::Equal))
                .then(a.3.cmp(&b.3))
                .is_lt();
            if less {
                k
            } else {
                best
            }
        });
        for &k in g {
            if k != keep {
                dup_keep.insert(items[k].rel.clone(), items[keep].rel.clone());
            }
        }
    }

    // インストーラの旧版（同じソフトで一番新しいもの以外。同点なら先のものを新しい側とする）。
    let mut inst: HashMap<String, Vec<usize>> = HashMap::new();
    for (k, i) in items.iter().enumerate() {
        if i.cat == Category::Installer {
            inst.entry(app_key(&i.name)).or_default().push(k);
        }
    }
    let mut superseded: HashSet<String> = HashSet::new();
    for v in inst.values().filter(|v| v.len() > 1) {
        let newest = v.iter().copied().fold(v[0], |best, k| {
            if items[k].mtime > items[best].mtime {
                k
            } else {
                best
            }
        });
        for &k in v {
            if k != newest {
                superseded.insert(items[k].rel.clone());
            }
        }
    }

    let by_top_count = |top: &str| dirs.get(top).copied().unwrap_or(0);
    let top_set: HashSet<&str> = top_dirs.iter().map(|&d| d.as_str()).collect();
    let empty = String::new();
    for it in items.iter_mut() {
        let text = snippets.get(&it.rel).unwrap_or(&empty);
        it.theme = keyword_theme(cfg, &it.rel, &it.name, it.cat, text);
        it.year = year_of(it);
        let age = (now - it.mtime) / 86400.0;
        if let Some(keep) = dup_keep.get(&it.rel) {
            it.verdict = Verdict::Delete;
            it.reasons.push(w("why.dup", &[("keep", keep)]));
        } else if it.cat == Category::Partial {
            it.verdict = Verdict::Delete;
            it.reasons.push(w("why.partial", &[]));
        } else if superseded.contains(&it.rel) {
            it.verdict = Verdict::Delete;
            it.reasons.push(w("why.newer_version", &[]));
        } else if it.cat == Category::Installer && age > stale {
            it.verdict = Verdict::Delete;
            it.reasons
                .push(w("why.old_installer", &[("days", &stale_days.to_string())]));
        } else if it.depth > 0 && driver_dirs.contains(&it.top) {
            it.verdict = Verdict::Delete;
            it.reasons.push(w("why.driver_folder", &[("top", &it.top)]));
        } else if it.depth > 0 && saved_page_dirs.contains(&it.top) {
            it.verdict = Verdict::Delete;
            it.reasons.push(w("why.web_page_files", &[]));
        } else if it.depth == 0 && it.cat == Category::Archive {
            let stem = splitext(&it.name).0;
            if top_set.contains(stem) && by_top_count(stem) > 0 {
                it.verdict = Verdict::Review;
                it.reasons.push(w("why.extracted_twin", &[]));
            }
        }
        if !text.is_empty() && (cfg.has_sensitive_words(text) || has_card_number(text)) {
            it.theme = rl.sensitive.clone();
        }
        if never_delete.contains(&it.theme)
            && it.verdict == Verdict::Delete
            && !dup_keep.contains_key(&it.rel)
        {
            it.verdict = Verdict::Keep;
            it.reasons.push(w("why.important_kept", &[]));
        }
        if it.theme == rl.sensitive {
            it.reasons.push(w("why.secrets", &[]));
        }
        // 改名（ルール分）
        if it.depth == 0
            && it.verdict != Verdict::Delete
            && !cfg.is_photo_zip(&it.name)
            && !matches!(
                it.cat,
                Category::Image | Category::Raw | Category::Video | Category::Audio
            )
        {
            if let Some((nn, whys)) = normalize_name(&it.name, &existing_lower) {
                it.new_name = sanitize(&nn, "");
                it.name_source = Some(NameSource::Rule);
                let parts: Vec<String> = whys
                    .iter()
                    .map(|y| w(&format!("why.{}", y.key()), &[]))
                    .collect();
                it.reasons.push(parts.join(&w("why.join", &[])));
            }
        }
        // LLM に回すか
        it.meaningless = cfg.is_meaningless_name(&it.name);
        if it.depth == 0 && it.verdict != Verdict::Delete {
            let cat = it.cat.as_str();
            if llm_files.iter().any(|c| c == cat) && (it.theme.is_empty() || it.meaningless) {
                it.needs_llm = true;
            }
            if llm_images.iter().any(|c| c == cat) && it.meaningless {
                it.needs_llm = true;
            }
        }
    }
    // 空フォルダ・仮名フォルダは行として追加
    let mut sorted: Vec<&String> = top_dirs;
    sorted.sort();
    let mut extra = Vec::new();
    for d in sorted {
        if dirs.get(d).copied().unwrap_or(0) == 0 {
            extra.push(ExtraFolder {
                verdict: Verdict::Delete,
                path: d.clone(),
                why: w("why.empty_folder", &[]),
            });
        } else if d.starts_with("新しいフォルダー") || d.to_lowercase().starts_with("new folder")
        {
            extra.push(ExtraFolder {
                verdict: Verdict::Review,
                path: d.clone(),
                why: w("why.placeholder_folder", &[]),
            });
        }
    }
    extra
}

/// 年：ファイル名から決まらなければ更新日の年。
pub fn year_of(it: &Item) -> String {
    year_from_name(&it.name).unwrap_or_else(|| local_date(it.mtime)[..4].to_string())
}

/// UNIX 秒 → ローカル時刻の `YYYY-MM-DD`（Python の `datetime.fromtimestamp`）。
pub fn local_date(secs: f64) -> String {
    use chrono::{Local, TimeZone};
    let s = secs.floor() as i64;
    let ns = ((secs - secs.floor()) * 1e9) as u32;
    Local
        .timestamp_opt(s, ns)
        .single()
        .map(|d| d.format("%Y-%m-%d").to_string())
        .unwrap_or_else(|| "1970-01-01".to_string())
}

const UNSURE: &str = "内容未確認|内容不明|確認不可|判読不可|^不明|_不明|不明ファイル";

/// LLM の答えを取り込み、最終の提案フォルダ・提案名を確定する。同じ提案名には `_2`, `_3` … を付ける。
/// `snippets`（相対パス → 本文）で、LLM の提案名の日付・語を本文と照合し、`evidence` と理由に残す（#25。名前は変えない）。
pub fn finalize(cfg: &Config, items: &mut [Item], snippets: &HashMap<String, String>) {
    let lang = cfg.lang().to_string();
    let w = |key: &str| why(&lang, key, &[]);
    let rl = &cfg.roles;
    let unsure_src = cfg.value["unsure_title_pattern"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or(UNSURE);
    let unsure = Regex::new(unsure_src).unwrap_or_else(|_| Regex::new(UNSURE).unwrap());
    let date_ok = Regex::new(r"\A\d{4}-\d{2}(-\d{2})?\z").unwrap();
    for it in items.iter_mut() {
        let Some(l) = it.llm.clone() else {
            if it.theme.is_empty() {
                it.theme = rl.other.clone();
            }
            continue;
        };
        let lt = l.theme.as_str();
        if !lt.is_empty() && it.theme.is_empty() {
            it.theme = lt.to_string();
        } else if !lt.is_empty()
            && it.theme == rl.photo
            && l.kind != rl.photo_kind
            && lt != rl.photo
            && lt != rl.other
        {
            it.theme = lt.to_string(); // 書類の写真・スクリーンショットは中身のテーマへ
        }
        if lt == rl.sensitive {
            it.theme = rl.sensitive.clone();
        } else if l.is_sensitive && it.theme != rl.sensitive {
            it.reasons.push(w("why.personal"));
        }
        let title = l.title.trim();
        if !title.is_empty() && it.new_name.is_empty() && it.meaningless {
            if unsure.is_match(title).unwrap_or(false) || l.confidence < 0.3 {
                it.reasons.push(w("why.llm_unsure"));
            } else {
                let raw_title = title;
                let title = sanitize(title, &it.ext);
                let date = l.doc_date.trim();
                let date = if date_ok.is_match(date).unwrap_or(false) {
                    it.new_name = format!("{date}_{title}{}", it.ext);
                    it.year = date.chars().take(4).collect();
                    Some(date)
                } else {
                    it.new_name = format!("{title}{}", it.ext);
                    None
                };
                it.name_source = Some(NameSource::Llm);
                let text = snippets.get(&it.rel).map_or("", String::as_str);
                let ev = crate::evidence::name_evidence(raw_title, date, text);
                // 理由に書くのは日付だけ（語は言い換えが多く、見つからないのが普通。evidence に残す）
                if ev["date"]["found"] == serde_json::Value::Bool(false) {
                    it.reasons.push(why(
                        &lang,
                        "why.date_unverified",
                        &[("date", date.unwrap_or(""))],
                    ));
                }
                it.evidence = Some(ev);
            }
        }
        if it.theme.is_empty() {
            it.theme = rl.other.clone();
        }
    }
    // 提案名の重複：提案先フォルダ（年\テーマ）ごとに見て、2 件目以降に _2, _3 … を付ける。
    let mut taken: HashMap<(String, String), HashSet<String>> = HashMap::new();
    for it in items
        .iter()
        .filter(|i| i.depth == 0 && i.new_name.is_empty())
    {
        taken
            .entry((it.year.clone(), it.theme.clone()))
            .or_default()
            .insert(it.name.to_lowercase());
    }
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|&a, &b| items[a].rel.cmp(&items[b].rel));
    for k in order {
        let it = &mut items[k];
        if it.new_name.is_empty() {
            continue;
        }
        let bx = taken
            .entry((it.year.clone(), it.theme.clone()))
            .or_default();
        let (stem, ext) = {
            let (s, e) = splitext(&it.new_name);
            (s.to_string(), e.to_string())
        };
        let mut cand = it.new_name.clone();
        let mut n = 2;
        while bx.contains(&cand.to_lowercase()) {
            cand = format!("{stem}_{n}{ext}");
            n += 1;
        }
        if cand != it.new_name {
            it.reasons.push(w("why.numbered"));
        }
        bx.insert(cand.to_lowercase());
        it.new_name = cand;
    }
}
