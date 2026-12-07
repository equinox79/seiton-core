//! 提案名の裏取り（#25）：LLM が付けた日付・語が本文に実在するか（`dlorg/rules.py` の `name_evidence` の移植）。
//!
//! 正解は `tests/golden/rules.json` の `title_terms` / `name_evidence`。位置（`offset`）は Unicode の
//! コードポイント単位（Python の文字列の添字と同じ）。

use fancy_regex::Regex;
use serde_json::{json, Value};

/// これより短い本文（画像・スキャン PDF など）は照合しない（`checked: false`）。
pub const MIN_TEXT: usize = 20;
const MAX_TERMS: usize = 8;
const CONTEXT: usize = 15;
const TERM_SPLIT: &str =
    r"[\s_・/／、。,，()（）「」『』【】\[\]〔〕<>＜＞~〜～|:：;；!！?？+＋&＆-]+";
const TERM_NUMERIC: &str = r"\A[0-9\-./年月日]+\z";

/// 照合用の正規化。全角英数記号（U+FF01–FF5E）を半角に、A–Z を小文字にする。1 文字は 1 文字のまま。
pub fn fold(s: &str) -> String {
    s.chars()
        .map(|c| {
            let mut o = c as u32;
            if (0xFF01..=0xFF5E).contains(&o) {
                o -= 0xFEE0;
            }
            if (0x41..=0x5A).contains(&o) {
                o += 0x20;
            }
            char::from_u32(o).unwrap_or(c)
        })
        .collect()
}

fn excerpt(text: &[char], start: usize, end: usize) -> String {
    let s: String = text[start.saturating_sub(CONTEXT)..(end + CONTEXT).min(text.len())]
        .iter()
        .collect();
    let ws = Regex::new(r"\s+").unwrap();
    ws.replace_all(&s, " ").trim().to_string()
}

/// YYYY-MM[-DD] が本文に書かれうる形（西暦・令和・平成、区切り - / . 年 月）。
fn date_regexes(value: &str) -> Vec<String> {
    let parts: Vec<i64> = value.split('-').filter_map(|x| x.parse().ok()).collect();
    if parts.len() < 2 {
        return vec![];
    }
    let (y, m, d) = (parts[0], parts[1], parts.get(2).copied());
    let mut years = vec![y.to_string()];
    if y >= 2019 {
        let r = y - 2018;
        years.push(format!(r"令和\s*{r}"));
        years.push(format!(r"r\s*{r}"));
        if r == 1 {
            years.push(r"令和\s*元".to_string());
        }
    }
    if (1989..=2019).contains(&y) {
        let h = y - 1988;
        years.push(format!(r"平成\s*{h}"));
        years.push(format!(r"h\s*{h}"));
        if h == 1 {
            years.push(r"平成\s*元".to_string());
        }
    }
    let full = format!(r"(?<![0-9a-z])(?:{})\s*[-/.年]\s*0?{m}", years.join("|"));
    match d {
        None => vec![format!(r"{full}(?![0-9])")],
        Some(d) => vec![
            format!(r"{full}\s*[-/.月]\s*0?{d}(?![0-9])"),
            format!(r"(?<![0-9]){y:04}{m:02}{d:02}(?![0-9])"),
            format!(r"(?<![0-9])0?{m}\s*月\s*0?{d}\s*日"),
        ],
    }
}

/// 提案名の語（区切りで分けた 2 文字以上。数字・日付だけのものは除く。重複なし・最大 8 語）。
pub fn title_terms(title: &str) -> Vec<String> {
    let split = Regex::new(TERM_SPLIT).unwrap();
    let numeric = Regex::new(TERM_NUMERIC).unwrap();
    let mut out: Vec<String> = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let mut last = 0;
    let mut segs: Vec<&str> = Vec::new();
    for m in split.find_iter(title).flatten() {
        segs.push(&title[last..m.start()]);
        last = m.end();
    }
    segs.push(&title[last..]);
    for seg in segs {
        let key = fold(seg);
        if seg.chars().count() < 2 || numeric.is_match(&key).unwrap_or(false) {
            continue;
        }
        if !seen.insert(key) {
            continue;
        }
        out.push(seg.to_string());
        if out.len() >= MAX_TERMS {
            break;
        }
    }
    out
}

/// LLM の提案名の根拠。本文に、提案の日付（YYYY-MM[-DD]）と語が実在するかを確かめる。
/// 本文が短い（画像・スキャン）なら `{"checked": false}`。
pub fn name_evidence(title: &str, date: Option<&str>, text: &str) -> Value {
    if text.trim().chars().count() < MIN_TEXT {
        return json!({"checked": false});
    }
    let ft = fold(text);
    let chars: Vec<char> = text.chars().collect();
    let char_at = |byte: usize| ft[..byte].chars().count();
    let date_v = date.map(|date| {
        let hit = date_regexes(date).iter().find_map(|p| {
            Regex::new(p)
                .ok()
                .and_then(|re| re.find(&ft).ok().flatten())
                .map(|m| (char_at(m.start()), char_at(m.end())))
        });
        match hit {
            Some((s, e)) => {
                json!({"value": date, "found": true, "offset": s, "excerpt": excerpt(&chars, s, e)})
            }
            None => json!({"value": date, "found": false}),
        }
    });
    let terms: Vec<Value> = title_terms(title)
        .into_iter()
        .map(|t| match ft.find(&fold(&t)) {
            Some(b) => {
                let s = char_at(b);
                let e = s + t.chars().count();
                json!({"text": t, "found": true, "offset": s, "excerpt": excerpt(&chars, s, e)})
            }
            None => json!({"text": t, "found": false}),
        })
        .collect();
    json!({"checked": true, "date": date_v, "terms": terms})
}
