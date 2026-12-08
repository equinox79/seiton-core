"""LLM プロバイダ層（dlorg/llm.py と api.py の一部）の正解データ。Rust 版が同じ入力で同じ要求を送ることを確かめる。

通信は差し替える（`llm._post_json`）。実在のサーバー・APIキーは使わない（キーは "sk-test"）。
個人用の config.local.json・prompts/*.local.* は読まない（公開データだけ。generate.py と同じ理由）。
出力：tests/golden/llm/vectors.json
"""
from __future__ import annotations
import contextlib, hashlib, json, os, sys, tempfile

from tests.golden.util import ROOT, public_config_path

PATH = os.path.join(ROOT, "tests", "golden", "llm", "vectors.json")
TEXT = "請求書 2024-03-01 保険料 契約\n担当 山田"
EN_TEXT = "Invoice 2024-03-01 insurance premium contract"
IMG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


@contextlib.contextmanager
def _isolated(lang):
    """公開データだけ・言語固定・個人用プロンプトは読まない・通信は記録して差し替える。"""
    from dlorg import llm, messages
    keys = ("SEITON_HOME", "SEITON_LANGUAGE", "ANTHROPIC_API_KEY", "LMSTUDIO_KEY")
    saved = {k: os.environ.get(k) for k in keys}
    orig_prompt = llm.load_prompt
    orig_post = llm._post_json
    try:
        with tempfile.TemporaryDirectory() as home:
            os.environ["SEITON_HOME"] = home
            os.environ["SEITON_LANGUAGE"] = lang
            os.environ["ANTHROPIC_API_KEY"] = "sk-test"
            os.environ["LMSTUDIO_KEY"] = "lm-test"
            llm.load_prompt = lambda themes, public=False, lang=None: orig_prompt(themes, True, lang)
            yield
    finally:
        llm.load_prompt, llm._post_json = orig_prompt, orig_post
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        messages.set_language("ja")


def _config(lang, patch=None):
    from dlorg import api
    cfg = api.load_config(public_config_path())
    return api._merge(cfg, patch) if patch else cfg


PROVIDERS = {
    "ollama": {"type": "ollama"},
    "lmstudio": {"type": "openai", "base_url": "http://127.0.0.1:1234/v1", "api_key_env": "LMSTUDIO_KEY", "models": ["local-model"],
                 "extra_body": {"top_p": 0.5}},
    "claude": {"type": "anthropic", "enabled": True, "api_key_env": "ANTHROPIC_API_KEY", "allow_images": True,
               "models": ["claude-haiku-5-5"], "temperature": 0.2},
}


def _reply(kind, theme="健康・医療", title="診療明細"):
    obj = {"theme": theme, "doc_date": "2024-03-01", "title": title, "kind": "文書", "is_sensitive": False, "confidence": 0.9}
    if kind == "ollama":
        return {"message": {"content": json.dumps(obj, ensure_ascii=False)}}
    if kind == "openai":
        return {"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}]}
    return {"content": [{"type": "text", "text": "ok"}, {"type": "tool_use", "name": "classify_file", "input": obj}]}


def _slim(body):
    """毎回同じ長い部分（システムプロンプトと few-shot）は、要求には入れず、prompts_vectors に一度だけ記録する。"""
    b = dict(body)
    msgs = b["messages"]
    if isinstance(b.get("system"), str):                       # Anthropic：system は別の項目
        b["system"] = "<SYSTEM>"
        b["messages"] = [{"<SHOTS>": len(msgs) - 1}, msgs[-1]]
    else:                                                      # Ollama / OpenAI 互換：先頭が system
        assert msgs[0]["role"] == "system"
        b["messages"] = [{"role": "system", "content": "<SYSTEM>"}, {"<SHOTS>": len(msgs) - 2}, msgs[-1]]
    return b


def _run(lang, spec, calls, patch=None):
    """calls = [{"args": [...], "script": [{"ok": 応答} | {"http_error": コード, "body": 文}]}]。
    Python 版が送った要求と結果を記録する。"""
    from dlorg import llm
    cfg = _config(lang, {"providers": PROVIDERS, **(patch or {})})
    out = []
    state = {"script": [], "sent": []}

    def fake(url, body, headers, timeout, secrets=()):
        state["sent"].append({"url": url, "headers": headers, "body": _slim(body)})
        step = state["script"].pop(0)
        if "http_error" in step:
            raise llm.LLMHTTPError(step["http_error"], step.get("body", ""))
        return step["ok"]

    llm._post_json = fake
    client = llm.make_client(cfg, spec)             # 1 つを使い回す（OpenAI 互換の「落とした形式」は次の問い合わせにも残る）
    client.consented = True                        # 同意の確認は別（consent_vectors）。ここは送る中身を見る
    for call in calls:
        state["script"], state["sent"] = list(call["script"]), []
        res = client.classify(*call["args"])
        res.pop("_sec", None)
        out.append({"args": call["args"], "script": call["script"], "requests": state["sent"], "result": res})
    return {"lang": lang, "spec": spec, "patch": patch or {}, "calls": out}


def requests_vectors():
    out = []
    ja_args = ["download (3).pdf", "2024-03-01", "pdf", TEXT, None]
    en_args = ["scan0001.pdf", "2024-03-01", "pdf", EN_TEXT, None]
    for lang, args in (("ja", ja_args), ("en", en_args)):
        with _isolated(lang):
            ok = lambda kind, **kw: {"ok": _reply(kind, **kw)}
            # 基本：3 種類のプロバイダ（本文あり・画像あり・本文なし）
            for spec, kind in (("qwen3.5:4b", "ollama"), ("lmstudio/local-model", "openai"), ("claude", "anthropic")):
                calls = [{"args": args, "script": [ok(kind)]},
                         {"args": [args[0], args[1], "image", "", IMG], "script": [ok(kind)]},
                         {"args": [args[0], args[1], "pdf", "", None], "script": [ok(kind)]}]
                out.append(_run(lang, spec, calls))
            # 小さいモデルの崩れた出力・未知のテーマ・JSON でない出力（修復パース）
            def content(kind, text):
                if kind == "ollama":
                    return {"ok": {"message": {"content": text}}}
                return {"ok": {"choices": [{"message": {"content": text}}]}}
            noisy = 'はい、結果です。{"theme": "健康・医療", "doc_date": "", "title": "x", "kind": "文書", "is_sensitive": true, "confidence": 0.4} 以上'
            unknown = json.dumps({"theme": "存在しないテーマ", "title": "t"}, ensure_ascii=False)
            for spec, kind in (("qwen3.5:4b", "ollama"), ("lmstudio/local-model", "openai")):
                calls = [{"args": args, "script": [content(kind, noisy)]},
                         {"args": args, "script": [content(kind, unknown)]},
                         {"args": args, "script": [content(kind, "JSON ではありません")]},
                         {"args": args, "script": [content(kind, "[1, 2]")]},
                         {"args": args, "script": [content(kind, "")]}]
                out.append(_run(lang, spec, calls))
            # Ollama：think 非対応モデルは 400 → think を外して再試行
            out.append(_run(lang, "qwen3.5:4b", [{"args": args, "script": [
                {"http_error": 400, "body": "think not supported"}, ok("ollama")]}]))
            # OpenAI 互換：json_schema → json_object → なし と落ちる。落ちた状態は次の問い合わせにも残る
            out.append(_run(lang, "lmstudio/local-model", [
                {"args": args, "script": [{"http_error": 400, "body": "no schema"}, {"http_error": 422, "body": "no object"}, ok("openai")]},
                {"args": args, "script": [ok("openai")]}]))
            # Anthropic：tool_use が無い応答
            out.append(_run(lang, "claude", [{"args": args, "script": [{"ok": {"content": [{"type": "text", "text": "hi"}]}}]}]))
    return out


def prompts_vectors():
    """言語ごとのシステムプロンプト（{{THEMES}} 展開後）と、few-shot の（問い合わせ文, 答えの JSON 文字列）の組。"""
    from dlorg import llm
    out = []
    for lang in ("ja", "en"):
        with _isolated(lang):
            cfg = _config(lang)
            c = llm.make_client(cfg, "qwen3.5:4b")
            out.append({"lang": lang, "system": c.sysmsg, "shots": [list(p) for p in c._shot_pairs()]})
            # 自然言語ルールを足したシステムプロンプト（few-shot は変わらない）
            rules = RULES_CASES[-1]
            c = llm.make_client(_config(lang, {"rules_text": rules}), "qwen3.5:4b")
            out.append({"lang": lang, "rules_text": rules, "system": c.sysmsg})
    return out


def parse_vectors():
    from dlorg import llm
    inputs = [
        '{"theme": "a"}', ' {"theme": "a"} ', 'x {"a": 1} y {"b": 2} z', "no json", "", "[1]", "3", "null", '{"a": ',
        '前置き\n{\n "a": 1,\n "b": [1, 2]\n}\n後書き', "{} {}", '{"a": {"b": 1}} trailing {', {"theme": "dict"}, None, 5,
    ]
    out = []
    for raw in inputs:
        d, ok = llm.parse_judgement(raw)
        out.append({"raw": raw, "dict": d, "ok": ok})
    return out


def message_vectors():
    from dlorg import llm
    out = []
    for lang in ("ja", "en"):
        for name, date, cat, text, img in (("a.pdf", "2024-01-02", "pdf", "本文", False), ("b.png", "2024-01-02", "image", "", True),
                                           ("c.txt", "2024-01-02", "text", "", False), ("改行.txt", "2024-01-02", "text", "a\nb", False)):
            out.append({"lang": lang, "args": [name, date, cat, text, img], "out": llm.user_message(name, date, cat, text, img, lang)})
    return out


def schema_vectors():
    from dlorg import llm
    out = []
    for lang in ("ja", "en"):
        with _isolated(lang):
            cfg = _config(lang)
            for strict in (False, True):
                out.append({"lang": lang, "strict": strict, "themes": cfg["themes"], "kinds": cfg.get("kinds"),
                            "out": llm.schema(cfg["themes"], strict=strict, kinds=cfg.get("kinds"), lang=lang)})
    out.append({"lang": "ja", "strict": False, "themes": ["a"], "kinds": None, "out": llm.schema(["a"], lang="ja")})
    return out


def dumps_vectors():
    values = [{"a": 1, "b": [1, 2, {"c": None}], "d": "日本語\n\"q\"\\", "e": 0.9, "f": True, "g": 1.0, "h": {}, "i": []},
              [], {}, "x", 3, [1, [2, [3]]], {"temperature": 0, "num_ctx": 4096, "timeout_sec": 180, "text_chars": 900, "image_px": 896},
              "\u007f\u0001tab\t", {"k": "😀"}]
    return [{"value": v, "out": json.dumps(v, ensure_ascii=False)} for v in values]


def prompt_version_vectors():
    """prompt_version（キャッシュ名の版）。改行は LF にそろえて計算する（CRLF で checkout した手元と CI で、同じ値にするため）。
    Rust 版もそろえて計算する。api.prompt_version と違うのは、CRLF の checkout のときだけ。"""
    from dlorg import llm, messages, paths
    out = []
    for lang in ("ja", "en"):
        for rules in RULES_CASES:
            with _isolated(lang):
                cfg = _config(lang, {"rules_text": rules} if rules is not None else None)
                h = hashlib.sha1()
                for p in (paths.public("prompts", "system.md", lang=lang), paths.public("prompts", "fewshot.jsonl", lang=lang)):
                    with open(p, "rb") as f:
                        h.update(f.read().replace(b"\r\n", b"\n"))
                h.update(json.dumps([cfg["themes"], cfg["llm"], cfg.get("kinds")], ensure_ascii=False).encode())
                if lang != "ja":
                    h.update(json.dumps({k: messages.tr_in(lang, k) for k in sorted(messages.EN) if k.startswith("prompt.")}).encode())
                kept = llm.user_rules(cfg)
                if kept:
                    h.update(json.dumps([messages.tr_in(lang, "llm.rules_heading"), kept], ensure_ascii=False).encode())
                out.append({"lang": lang, "rules_text": rules, "version": h.hexdigest()[:8]})
    return out


# 自然言語ルール（rules_text。#19）の場合分け：無し／空だけ／文字列1つ／並び（前後の空白・空の項目を含む）
RULES_CASES = (None, [" ", ""], "請求書は「お金・保険・公的書類」", ["  管理組合の書類は住まいへ ", "", "Receipts use the payment date"])


def resolve_vectors():
    """設定の違い → make_client の結果（またはエラー文）。"""
    from dlorg import llm
    cases = []
    base = dict(PROVIDERS)
    scenarios = [
        ("ollama 既定", "ja", {}, "qwen3.5:4b", {}),
        ("ollama モデル指定", "ja", {}, "gemma4:e4b", {}),
        ("openai 互換", "ja", {}, "lmstudio/local-model", {}),
        ("プロバイダ名だけ（既定モデル）", "ja", {}, "claude", {}),
        ("プロバイダ名/モデル", "en", {}, "claude/claude-opus-5-5", {}),
        ("models が空", "ja", {"providers": {"lmstudio": {"models": []}}}, "lmstudio", {}),
        ("クラウドが無効", "ja", {"providers": {"claude": {"enabled": False}}}, "claude", {}),
        ("クラウドが無効（英語）", "en", {"providers": {"claude": {"enabled": False}}}, "claude", {}),
        ("キーの環境変数が未設定", "ja", {}, "claude", {"ANTHROPIC_API_KEY": None}),
        ("設定に api_key", "ja", {"providers": {"claude": {"api_key": "x"}}}, "claude", {}),
        ("type が不正", "ja", {"providers": {"weird": {"type": "nope"}}}, "weird/x", {}),
        ("base_url なし", "ja", {"providers": {"nourl": {"type": "openai", "models": ["m"]}}}, "nourl", {}),
        ("anthropic に api_key_env なし", "ja", {"providers": {"claude": {"api_key_env": ""}}}, "claude", {}),
        ("外部の openai 互換（クラウド扱い・有効）", "ja",
         {"providers": {"remote": {"type": "openai", "base_url": "https://api.example.com/v1", "enabled": True, "api_key_env": "LMSTUDIO_KEY", "models": ["m"]}}},
         "remote", {}),
        ("外部の openai 互換（無効）", "ja",
         {"providers": {"remote": {"type": "openai", "base_url": "https://api.example.com/v1", "models": ["m"]}}}, "remote", {}),
        ("localhost はローカル扱い", "ja",
         {"providers": {"loc": {"type": "openai", "base_url": "http://localhost:8080/v1", "models": ["m"]}}}, "loc", {}),
        ("ホスト名がローカルでない（192.168…）", "ja",
         {"providers": {"lan": {"type": "openai", "base_url": "http://192.168.1.5:8080/v1", "models": ["m"]}}}, "lan", {}),
        ("::1 はローカル", "ja", {"providers": {"v6": {"type": "openai", "base_url": "http://[::1]:8080/v1", "models": ["m"]}}}, "v6", {}),
        ("ollama_url を設定", "ja", {"ollama_url": "http://127.0.0.1:9999/"}, "qwen3.5:4b", {}),
        ("ollama をクラウドの URL にする", "ja", {"providers": {"ollama": {"type": "ollama", "url": "https://ollama.example.com"}}}, "qwen3.5:4b", {}),
        ("モデル名に / を含む", "ja", {}, "org/model:7b", {}),
    ]
    for title, lang, patch, spec, env in scenarios:
        with _isolated(lang):
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
            cfg = _config(lang, {"providers": PROVIDERS, **{k: v for k, v in patch.items() if k != "providers"}})
            if "providers" in patch:
                from dlorg import api
                cfg = api._merge(cfg, {"providers": patch["providers"]})
            try:
                c = llm.make_client(cfg, spec)
                res = {"name": c.name, "model": c.model, "type": c.type, "url": c.url, "cloud": c.is_cloud, "label": c.label,
                       "spec": c.spec, "allow_images": c.allow_images, "public_prompts": c.public_prompts,
                       "describe": c.describe(), "capabilities": c.capabilities().as_dict()}
            except llm.ProviderError as e:
                res = {"error": str(e)}
        cases.append({"title": title, "lang": lang, "patch": patch, "spec": spec,
                      "unset_env": [k for k, v in env.items() if v is None], "out": res})
    return cases


def guard_vectors():
    from dlorg import api, rules
    out = []
    for lang in ("ja", "en"):
        with _isolated(lang):
            cfg = _config(lang)
            rl = rules.roles(cfg)
            for theme, text in ((rl["sensitive"], ""), ("", "password: abc"), ("", "PASSWORD: abc"), ("", "カード 4012888888881881"),
                                ("", "普通の本文"), (rl["other"], ""), ("", "")):
                it = rules.Item("a.txt", "a.txt", ".txt", "text", 1, 0.0, 0, "a.txt", theme=theme)
                out.append({"lang": lang, "theme": theme, "text": text, "out": api.cloud_guard(cfg, it, text)})
    return out


def consent_vectors():
    from dlorg import api
    ds = [{"provider": "claude", "type": "anthropic", "host": "api.anthropic.com", "model": "m", "allow_images": False, "text_chars": 900,
           "prompts": "公開用のみ", "files": 3},
          {"provider": "claude", "type": "anthropic", "host": "api.anthropic.com", "model": "m", "allow_images": True, "text_chars": 900,
           "prompts": "公開用のみ"},
          {"provider": "x", "type": "openai", "host": "ホスト", "model": None, "allow_images": False, "text_chars": 1, "prompts": "p"}]
    return [{"d": d, "fingerprint": api._consent_fingerprint(d)} for d in ds]


def safe_vectors():
    from dlorg import api
    names = ["qwen3.5:4b", "claude_claude-haiku-5-5", "lmstudio_org/model:7b", "日本語 モデル", "a  b", "..", "x-y.z"]
    return [{"in": n, "out": api._safe(n)} for n in names]


def build() -> dict:
    return {"providers": PROVIDERS, "env": {"ANTHROPIC_API_KEY": "sk-test", "LMSTUDIO_KEY": "lm-test"},
            "requests": requests_vectors(), "prompts": prompts_vectors(), "parse": parse_vectors(), "messages": message_vectors(), "schema": schema_vectors(),
            "dumps": dumps_vectors(), "prompt_version": prompt_version_vectors(), "resolve": resolve_vectors(),
            "guard": guard_vectors(), "consent": consent_vectors(), "safe": safe_vectors()}


def render() -> dict:
    return {PATH: _dump(build())}


if __name__ == "__main__":
    for path, text in render().items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("書いた:", path)
    sys.exit(0)
