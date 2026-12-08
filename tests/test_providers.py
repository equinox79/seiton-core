"""providers（ollama / openai互換 / anthropic）とクラウドLLMの安全策のテスト。ネットワークは使わない。

通信は llm._post_json を差し替えて捕まえる。確かめること:
  - プロバイダの解決、設定の誤り（無効・キー未設定・キーの直書き）
  - 各プロバイダの送信形式（JSON強制の方法・画像の付け方）
  - クラウドの安全策: 既定は無効／機密は送らない（本文の中身が実際に送信に出ない）／画像は別スイッチ／
    確認なしでは通信しない／個人用プロンプトは送らない／キーは設定ファイルに書かせない
"""
import copy
import json
import os

import pytest

import organize
from dlorg import api, llm, rules
from tests.conftest import ROOT

KEY = "sk-test-SECRET-123"
ANSWER = {"theme": "仕事・学習", "doc_date": "", "title": "テスト書類", "kind": "文書", "is_sensitive": False,
          "confidence": 0.9}


@pytest.fixture
def pcfg(cfg):
    """claude を有効にした設定の写し（元の cfg は変えない）。"""
    c = copy.deepcopy(cfg)
    c["providers"]["claude"]["enabled"] = True
    return c


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)


class Net:
    """llm._post_json の代わり。呼ばれた内容を記録し、responder の答えを返す。"""
    def __init__(self, responder):
        self.calls, self.responder = [], responder

    def __call__(self, url, body, headers, timeout, secrets=()):
        self.calls.append({"url": url, "body": body, "headers": headers})
        return self.responder(self, url, body)

    @property
    def sent(self):
        return json.dumps([c["body"] for c in self.calls], ensure_ascii=False)


def anthropic_ok(net, url, body):
    return {"content": [{"type": "tool_use", "name": "classify_file", "input": dict(ANSWER)}]}


def openai_ok(net, url, body):
    return {"choices": [{"message": {"content": json.dumps(ANSWER, ensure_ascii=False)}}]}


@pytest.fixture
def net(monkeypatch):
    n = Net(anthropic_ok)
    monkeypatch.setattr(llm, "_post_json", n)
    return n


def item(name, cat="text", ext=".txt", theme=""):
    it = rules.Item(name, name, ext, cat, 1, 0, 0, name)
    it.theme = theme
    return it


# ---------- 解決 ----------
def test_resolve_plain_name_is_ollama(cfg):
    assert llm.resolve(cfg, "qwen3.5:4b")[0::2] == ("ollama", "qwen3.5:4b")


def test_resolve_provider_prefix_and_default_model(cfg):
    assert llm.resolve(cfg, "lmstudio/qwen2.5-7b")[0::2] == ("lmstudio", "qwen2.5-7b")
    assert llm.resolve(cfg, "claude")[0::2] == ("claude", "claude-haiku-5-5")
    assert llm.resolve(cfg, "ollama")[0::2] == ("ollama", cfg["models"][0])


def test_resolve_keeps_slash_in_model_names_of_unknown_prefix(cfg):
    assert llm.resolve(cfg, "hf.co/org/model:q4")[0::2] == ("ollama", "hf.co/org/model:q4")


def test_provider_without_default_model_needs_explicit_model(cfg):
    with pytest.raises(llm.ProviderError, match="lmstudio/<モデル名>"):
        llm.resolve(cfg, "lmstudio")


# ---------- 設定の誤り ----------
def test_cloud_provider_is_disabled_by_default(cfg, key):
    with pytest.raises(llm.ProviderError, match="enabled"):
        llm.make_client(cfg, "claude")


def test_missing_api_key_env_is_reported_without_value(pcfg, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(llm.ProviderError, match="ANTHROPIC_API_KEY"):
        llm.make_client(pcfg, "claude")


def test_api_key_in_config_is_refused(pcfg, key):
    pcfg["providers"]["claude"]["api_key"] = "sk-live-xxxx"
    with pytest.raises(llm.ProviderError) as e:
        llm.make_client(pcfg, "claude")
    assert "sk-live-xxxx" not in str(e.value) and "api_key_env" in str(e.value)


def test_unknown_provider_type_is_refused(pcfg):
    pcfg["providers"]["x"] = {"type": "nope", "base_url": "http://127.0.0.1:1/v1", "models": ["m"]}
    with pytest.raises(llm.ProviderError, match="type"):
        llm.make_client(pcfg, "x")


def test_loopback_openai_server_is_local_and_needs_no_enabled(cfg):
    c = llm.make_client(cfg, "lmstudio/foo")
    assert c.is_cloud is False and c.consented is True and c.allow_images is True


def test_non_loopback_server_counts_as_cloud(pcfg):
    pcfg["providers"]["lan"] = {"type": "openai", "base_url": "http://192.168.1.20:8080/v1", "models": ["m"]}
    with pytest.raises(llm.ProviderError, match="enabled"):
        llm.make_client(pcfg, "lan")
    pcfg["providers"]["lan"]["enabled"] = True
    assert llm.make_client(pcfg, "lan").is_cloud is True


# ---------- 送信形式 ----------
def test_ollama_uses_format_schema(cfg, net):
    net.responder = lambda n, u, b: {"message": {"content": json.dumps(ANSWER, ensure_ascii=False)}}
    out = llm.make_client(cfg, "qwen3.5:4b").classify("a.txt", "2024-01-01", "text", "本文")
    c = net.calls[0]
    assert c["url"].endswith("/api/chat") and c["body"]["format"]["required"] and out["title"] == "テスト書類"


def test_openai_sends_json_schema_and_image_parts(cfg, net):
    net.responder = openai_ok
    c = llm.make_client(cfg, "lmstudio/foo")
    out = c.classify("a.png", "2024-01-01", "image", "", image_b64="QUJD")
    call = net.calls[0]
    assert call["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert call["body"]["response_format"]["type"] == "json_schema"
    assert call["body"]["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
    assert call["body"]["messages"][0]["role"] == "system"
    parts = call["body"]["messages"][-1]["content"]
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,QUJD"
    assert "Authorization" not in call["headers"] and out["theme"] == "仕事・学習"


def test_openai_falls_back_when_server_rejects_response_format(cfg, net):
    def responder(n, url, body):
        if "response_format" in body and body["response_format"]["type"] == "json_schema":
            raise llm.LLMHTTPError(400, "unsupported")
        if "response_format" in body and body["response_format"]["type"] == "json_object":
            raise llm.LLMHTTPError(400, "unsupported")
        return openai_ok(n, url, body)
    net.responder = responder
    c = llm.make_client(cfg, "lmstudio/foo")
    assert c.classify("a.txt", "2024-01-01", "text", "x")["title"] == "テスト書類"
    assert [("response_format" in x["body"]) for x in net.calls] == [True, True, False]
    net.calls.clear()
    c.classify("b.txt", "2024-01-01", "text", "y")          # 使える形式を覚えていて、最初から落とした形で送る
    assert len(net.calls) == 1 and "response_format" not in net.calls[0]["body"]


def test_openai_sends_bearer_key_when_configured(cfg, net, monkeypatch):
    monkeypatch.setenv("LMS_KEY", "lm-secret")
    c2 = copy.deepcopy(cfg)
    c2["providers"]["lmstudio"]["api_key_env"] = "LMS_KEY"
    net.responder = openai_ok
    llm.make_client(c2, "lmstudio/foo").classify("a.txt", "2024-01-01", "text", "x")
    assert net.calls[0]["headers"]["Authorization"] == "Bearer lm-secret"


def test_anthropic_forces_tool_use_and_reads_tool_input(pcfg, key, net):
    c = llm.make_client(pcfg, "claude")
    c.consented = True
    out = c.classify("a.png", "2024-01-01", "image", "", image_b64="QUJD")
    call = net.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == KEY and call["headers"]["anthropic-version"]
    b = call["body"]
    assert b["tool_choice"] == {"type": "tool", "name": "classify_file"}
    assert b["tools"][0]["input_schema"]["required"] and isinstance(b["system"], str)
    assert b["messages"][-1]["content"][0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
    assert "temperature" not in b and out["title"] == "テスト書類" and out["_json_ok"] is True
    assert KEY not in net.sent                                     # キーは本文に入らない


def test_anthropic_without_tool_use_is_not_json_ok(pcfg, key, net):
    net.responder = lambda n, u, b: {"content": [{"type": "text", "text": "すみません"}]}
    c = llm.make_client(pcfg, "claude")
    c.consented = True
    out = c.classify("a.txt", "2024-01-01", "text", "x")
    assert out["_json_ok"] is False and out["theme"] == "その他"


def test_http_error_text_hides_the_key(monkeypatch):
    import io
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(f"bad key {KEY}".encode()))
    monkeypatch.setattr(llm.urllib.request, "urlopen", boom)
    with pytest.raises(llm.LLMHTTPError) as e:
        llm._post_json("http://x", {}, {}, 1, (KEY,))
    assert KEY not in str(e.value) and "401" in str(e.value)


# ---------- クラウドの安全策 ----------
def test_cloud_client_uses_public_prompts_only(pcfg, key):
    c = llm.make_client(pcfg, "claude")
    pub_sys, pub_shots = llm.load_prompt(pcfg["themes"], public=True)
    assert c.public_prompts is True and c.sysmsg == pub_sys and c.shots == pub_shots
    with open(os.path.join(ROOT, "dlorg", "data", "prompts", "system.md"), encoding="utf-8") as f:
        assert c.sysmsg == f.read().replace("{{THEMES}}", "、".join(pcfg["themes"]))


def test_cloud_client_does_not_talk_before_consent(pcfg, key, net):
    c = llm.make_client(pcfg, "claude")
    with pytest.raises(llm.ConsentRequired):
        c.classify("a.txt", "2024-01-01", "text", "x")
    assert net.calls == []


def test_ask_does_not_swallow_missing_consent(pcfg, key, net, tmp_path):
    c = llm.make_client(pcfg, "claude")
    with pytest.raises(llm.ConsentRequired):
        api.ask(c, api.Cache(str(tmp_path / "c.jsonl")), pcfg, str(tmp_path), item("ふつう.txt"), "本文", False)
    assert net.calls == []


def test_authorize_asks_once_and_remembers(pcfg, key, tmp_path):
    out = str(tmp_path)
    stats = {"files": 3, "images": 0, "blocked_sensitive": 1, "images_withheld": 0}
    asked = []

    def yes(d):
        asked.append(d)
        return True
    c = llm.make_client(pcfg, "claude")
    api.authorize(c, pcfg, out, stats, yes)
    assert c.consented and len(asked) == 1
    assert asked[0]["host"] == "api.anthropic.com" and asked[0]["files"] == 3 and asked[0]["blocked_sensitive"] == 1
    assert os.path.exists(os.path.join(out, "cloud_consent.json"))

    c2 = llm.make_client(pcfg, "claude")                      # 次回: 確認なしで通る（confirm=None でも可）
    api.authorize(c2, pcfg, out, stats, None)
    assert c2.consented

    c3 = llm.make_client(pcfg, "claude/claude-opus-5-5")      # モデルが変わったら、また確認する
    with pytest.raises(llm.ConsentRequired):
        api.authorize(c3, pcfg, out, stats, None)
    assert not c3.consented


def test_authorize_declined_or_missing_confirm_raises(pcfg, key, tmp_path):
    stats = {"files": 1, "images": 0, "blocked_sensitive": 0, "images_withheld": 0}
    for confirm in (None, lambda d: False):
        c = llm.make_client(pcfg, "claude")
        with pytest.raises(llm.ConsentRequired):
            api.authorize(c, pcfg, str(tmp_path), stats, confirm)
        assert not c.consented
    assert not os.path.exists(tmp_path / "cloud_consent.json")


def test_authorize_with_nothing_to_send_does_not_ask(pcfg, key, tmp_path):
    c = llm.make_client(pcfg, "claude")
    api.authorize(c, pcfg, str(tmp_path), {"files": 0, "images": 0, "blocked_sensitive": 2, "images_withheld": 0},
                  lambda d: pytest.fail("送るものが無いのに確認した"))


def test_disclosure_text_shows_what_is_sent(pcfg, key):
    d = {**llm.make_client(pcfg, "claude").describe(), "files": 5, "images": 0, "blocked_sensitive": 2, "images_withheld": 0}
    t = api.format_disclosure(d)
    for s in ("api.anthropic.com", "claude-haiku-5-5", "5 件を送る", "送らない 2 件", "ANTHROPIC_API_KEY", "公開用のみ"):
        assert s in t
    assert KEY not in t


@pytest.mark.parametrize("name,text,theme", [
    ("memo.txt", "パスワード: abc", ""),
    ("memo.txt", "カード 4012 8888 8888 1881", ""),
    ("vault.kdbx", "", "機密・認証情報"),
])
def test_ask_never_sends_sensitive_to_cloud(pcfg, key, net, tmp_path, name, text, theme):
    c = llm.make_client(pcfg, "claude")
    c.consented = True
    out = api.ask(c, api.Cache(str(tmp_path / "c.jsonl")), pcfg, str(tmp_path), item(name, theme=theme), text, False)
    assert "_skipped" in out and net.calls == []


def test_ask_sends_ordinary_file_once_consented(pcfg, key, net, tmp_path):
    c = llm.make_client(pcfg, "claude")
    c.consented = True
    out = api.ask(c, api.Cache(str(tmp_path / "c.jsonl")), pcfg, str(tmp_path), item("ふつう.txt"), "会議のメモ", False)
    assert out["title"] == "テスト書類" and len(net.calls) == 1


def test_images_are_not_sent_to_cloud_unless_allowed(pcfg, key, net, tmp_path, monkeypatch):
    monkeypatch.setattr(api.extract, "image_b64", lambda *a, **k: "QUJD")
    img = item("IMG_0001.png", cat="image", ext=".png")
    c = llm.make_client(pcfg, "claude")
    c.consented = True
    cache = api.Cache(str(tmp_path / "c.jsonl"))
    assert api.ask(c, cache, pcfg, str(tmp_path), img, "", True) is None and net.calls == []
    pcfg["providers"]["claude"]["allow_images"] = True
    c2 = llm.make_client(pcfg, "claude")
    c2.consented = True
    assert api.ask(c2, cache, pcfg, str(tmp_path), img, "", True)["title"] == "テスト書類"
    assert net.calls[0]["body"]["messages"][-1]["content"][0]["type"] == "image"


def test_cache_is_separate_per_provider_and_uses_public_prompt_version(pcfg, key, tmp_path):
    local = llm.make_client(pcfg, "qwen3.5:4b")
    cloud = llm.make_client(pcfg, "claude")
    a = api.client_cache_path(pcfg, str(tmp_path), local, "x")
    b = api.client_cache_path(pcfg, str(tmp_path), cloud, "x")
    assert os.path.basename(a).startswith("cache_qwen3.5_4b_")        # ollama は従来どおりの名前
    assert os.path.basename(b).startswith("cache_claude_claude-haiku-5-5_") and a != b


# ---------- plan まで通した確認（機密の中身が送信に出ない） ----------
@pytest.fixture
def folder(tmp_path, make_file):
    make_file("download.txt", "ふつうの会議メモ。来週の予定について。")          # 意味のない名前 → LLMに回る
    make_file("scan_0001.txt", "パスワード: hunter2secret ログイン情報")          # 意味のない名前＋機密 → 送らない
    return str(tmp_path)


def test_plan_to_cloud_never_sends_sensitive_content(pcfg, key, net, folder, tmp_path_factory):
    out = str(tmp_path_factory.mktemp("out"))
    p = api.plan(folder, "claude", cfg=pcfg, out_dir=out, confirm=lambda d: True)
    assert p["cloud"] is True and p["provider"] == "claude" and p["llm_skipped"] == 1 and p["llm_targets"] == 1
    assert "hunter2secret" not in net.sent and "scan_0001" not in net.sent and KEY not in net.sent
    assert "会議メモ" in net.sent                                             # 送ってよいものは送っている
    e = {x["path"]: x for x in p["entries"]}
    assert e["scan_0001.txt"]["sensitive"] is True
    assert any("クラウドLLMには送らない" in r for r in e["scan_0001.txt"]["reasons"])


def test_plan_to_cloud_without_confirmation_sends_nothing(pcfg, key, net, folder, tmp_path_factory):
    with pytest.raises(llm.ConsentRequired):
        api.plan(folder, "claude", cfg=pcfg, out_dir=str(tmp_path_factory.mktemp("out")))
    assert net.calls == []


def test_plan_with_local_provider_needs_no_confirmation_and_marks_not_cloud(cfg, net, folder, tmp_path_factory, monkeypatch):
    net.responder = lambda n, u, b: {"message": {"content": json.dumps(ANSWER, ensure_ascii=False)}}
    # 問い合わせ前の疎通確認（#34）。実在の Ollama に頼らない（CI には無い）
    monkeypatch.setattr(llm, "_get_json", lambda *a, **k: {"models": [{"name": "qwen3.5:4b"}]})
    p = api.plan(folder, "qwen3.5:4b", cfg=cfg, out_dir=str(tmp_path_factory.mktemp("out")))
    assert p["cloud"] is False and p["provider"] == "ollama" and p["llm_skipped"] == 0
    assert "hunter2secret" in net.sent                    # ローカルには従来どおり送る（機密判定は計画側で扱う）


# ---------- CLI ----------
def cli(monkeypatch, cfg, *args):
    monkeypatch.setattr(organize, "load_cfg", lambda: cfg)
    return organize.main(list(args))


def test_cli_cloud_not_enabled_is_exit_3(cfg, key, folder, tmp_path_factory, monkeypatch, capsys):
    code = cli(monkeypatch, cfg, "plan", "--model", "claude", "--target", folder,
               "--out", str(tmp_path_factory.mktemp("o")), "--json", "-")
    cap = capsys.readouterr()
    assert code == organize.EXIT_INPUT and json.loads(cap.out)["error"]["code"] == 3 and "enabled" in cap.err


def test_cli_cloud_without_confirmation_is_exit_5_and_sends_nothing(pcfg, key, net, folder, tmp_path_factory,
                                                                    monkeypatch, capsys):
    code = cli(monkeypatch, pcfg, "plan", "--model", "claude", "--target", folder,
               "--out", str(tmp_path_factory.mktemp("o")), "--json", "-")
    cap = capsys.readouterr()
    assert code == organize.EXIT_CONSENT == 5 and json.loads(cap.out)["error"]["code"] == 5
    assert net.calls == [] and "送らない" in cap.err                        # 内容は表示されるが送られない


def test_cli_allow_cloud_runs_and_keeps_stdout_pure(pcfg, key, net, folder, tmp_path_factory, monkeypatch, capsys):
    code = cli(monkeypatch, pcfg, "plan", "--model", "claude", "--target", folder,
               "--out", str(tmp_path_factory.mktemp("o")), "--allow-cloud", "--json", "-")
    cap = capsys.readouterr()
    assert code == 0
    plan = json.loads(cap.out)                             # 標準出力はJSONだけ（確認の表示は標準エラー）
    assert plan["cloud"] is True and "クラウドLLMへの送信確認" in cap.err
    assert "hunter2secret" not in net.sent


def test_cli_interactive_yes_and_no(pcfg, key, net, folder, tmp_path_factory, monkeypatch, capsys):
    class Tty:
        def __init__(self, ans): self.ans = ans
        def isatty(self): return True
        def readline(self): return self.ans
    base = ("plan", "--model", "claude", "--target", folder)
    monkeypatch.setattr(organize.sys, "stdin", Tty("n\n"))
    assert cli(monkeypatch, pcfg, *base, "--out", str(tmp_path_factory.mktemp("o"))) == organize.EXIT_CONSENT
    assert net.calls == []
    monkeypatch.setattr(organize.sys, "stdin", Tty("y\n"))
    assert cli(monkeypatch, pcfg, *base, "--out", str(tmp_path_factory.mktemp("o"))) == 0
    assert net.calls
