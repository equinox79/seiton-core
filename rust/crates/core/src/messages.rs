//! 計画の `reasons` に入る文言（`dlorg/messages.py` の `why.*` と、`api.*` のうち理由に入る 3 つ）。日本語と英語。
//! 正解は `tests/golden/messages.json`（Python 版のカタログ。`tests/golden/gen_rules.py` が作る）。

/// (鍵, 日本語, 英語)。置換する箇所は `{名前}`。
pub(crate) const WHY: [(&str, &str, &str); 19] = [
    (
        "api.not_judged",
        "中断のため未判定（計画を作り直すと続きから）",
        "Not judged because planning was cancelled (plan again to continue)",
    ),
    (
        "api.llm_error_reason",
        "LLMエラー: {err}",
        "LLM error: {err}",
    ),
    (
        "api.cloud_sensitive",
        "機密の可能性があるためクラウドLLMには送らない",
        "Not sent to a cloud LLM because it may be sensitive",
    ),
    (
        "why.dup",
        "完全重複（残す側: {keep}）",
        "Exact duplicate (kept: {keep})",
    ),
    (
        "why.partial",
        "ダウンロード途中のファイル",
        "Unfinished download",
    ),
    (
        "why.newer_version",
        "同じソフトの新しい版が別にある",
        "A newer version of the same software exists",
    ),
    (
        "why.old_installer",
        "{days}日以上前のインストーラ（再入手可）",
        "Installer older than {days} days (can be downloaded again)",
    ),
    (
        "why.driver_folder",
        "ドライバ展開フォルダ {top}（再入手可）",
        "Extracted driver folder {top} (can be downloaded again)",
    ),
    (
        "why.web_page_files",
        "保存したWebページの付属ファイル",
        "Files that belong to a saved web page",
    ),
    (
        "why.extracted_twin",
        "同名の展開済みフォルダあり（どちらか一方で十分）",
        "A folder with the same name is already extracted (one of them is enough)",
    ),
    (
        "why.important_kept",
        "重要書類のため削除対象外",
        "Important document: never a delete candidate",
    ),
    (
        "why.secrets",
        "パスワード・カード番号等を含む可能性：Downloadsに置かず安全な場所へ",
        "May contain passwords or card numbers: move it to a safe place instead of leaving it in Downloads",
    ),
    (
        "why.personal",
        "個人情報を含む可能性（LLM判定）",
        "May contain personal data (judged by the LLM)",
    ),
    (
        "why.llm_unsure",
        "LLMも中身を判断できず（名前は変えない）",
        "The LLM could not tell what it is either (name left as is)",
    ),
    (
        "why.numbered",
        "同じ名前の提案があるため連番を付加",
        "Numbered because another file got the same proposed name",
    ),
    (
        "why.notion",
        "Notion書き出しのUUID接頭辞を除去",
        "Removed the Notion export UUID prefix",
    ),
    (
        "why.copy_suffix",
        "ブラウザ連番(n)を除去",
        "Removed the browser's (n) copy number",
    ),
    (
        "why.date_prefix",
        "先頭日付をYYYY-MM-DDに統一",
        "Unified the leading date to YYYY-MM-DD",
    ),
    (
        "why.empty_folder",
        "空フォルダ",
        "Empty folder",
    ),
];

/// 上の表に入れない 2 つ（置換なし）。
pub(crate) const PLACEHOLDER_FOLDER: (&str, &str) = (
    "仮名フォルダ：中身に合わせて改名",
    "Placeholder folder name: rename it to fit the contents",
);
pub(crate) const JOIN: (&str, &str) = ("・", ", ");

fn pick(lang: &str, ja: &'static str, en: &'static str) -> &'static str {
    if lang == "ja" {
        ja
    } else {
        en
    }
}

/// 理由の文を作る。`args` は `{名前}` の置換。知らない鍵は鍵をそのまま返す。
pub fn why(lang: &str, key: &str, args: &[(&str, &str)]) -> String {
    let mut s = match key {
        "why.placeholder_folder" => pick(lang, PLACEHOLDER_FOLDER.0, PLACEHOLDER_FOLDER.1),
        "why.join" => pick(lang, JOIN.0, JOIN.1),
        _ => match WHY.iter().find(|(k, _, _)| *k == key) {
            Some((_, ja, en)) => pick(lang, ja, en),
            None => return key.to_string(),
        },
    }
    .to_string();
    for (name, value) in args {
        s = s.replace(&format!("{{{name}}}"), value);
    }
    s
}
