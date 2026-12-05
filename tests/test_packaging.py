"""配布まわり: 同梱データ、個人用ファイルの探す場所、出力先、--version。
手元の *.local.* に左右されないよう、探す場所は tmp に差し替えて確かめる。"""
import json
import os
import subprocess
import sys

import pytest

import dlorg
from dlorg import api, paths
from tests.conftest import ROOT


@pytest.fixture
def home(tmp_path, monkeypatch):
    """clone でもない・個人用ファイルも無い、素のインストール環境。置き場は tmp/home。"""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("SEITON_HOME", str(h))
    monkeypatch.setattr(paths, "is_checkout", lambda: False)
    return h


def test_public_data_ships_inside_the_package():
    for rel in (("config.json",), ("prompts", "system.md"), ("prompts", "fewshot.jsonl"), ("eval", "gold.jsonl")):
        assert os.path.isfile(paths.public(*rel)), rel
        assert os.path.dirname(os.path.abspath(paths.public(*rel))).startswith(paths.PKG)


def test_no_personal_files_inside_the_package_data():
    """dlorg/data に *.local.* があると配布物に入りうる。置かないこと（個人用は直下かユーザーフォルダ）。"""
    leaked = [os.path.join(dp, f) for dp, _, fs in os.walk(paths.DATA) for f in fs if ".local." in f]
    assert leaked == []


def test_resolve_falls_back_to_public_data(home):
    assert paths.resolve("prompts", "system.md") == paths.public("prompts", "system.md")
    assert paths.local_file("config.json") is None


def test_local_file_in_seiton_home_wins_but_public_never_sees_it(home):
    (home / "prompts").mkdir()
    (home / "prompts" / "system.local.md").write_text("個人用", encoding="utf-8")
    assert paths.resolve("prompts", "system.md") == str(home / "prompts" / "system.local.md")
    assert paths.public("prompts", "system.md") == os.path.join(paths.DATA, "prompts", "system.md")   # クラウド用


def test_load_config_overlays_local_config_from_home(home):
    base = api.load_config()
    (home / "config.local.json").write_text(json.dumps({"models": ["my-model"], "llm": {"timeout_sec": 5}}),
                                            encoding="utf-8")
    cfg = api.load_config()
    assert cfg["models"] == ["my-model"] and cfg["llm"]["timeout_sec"] == 5
    assert cfg["llm"]["num_ctx"] == base["llm"]["num_ctx"]            # 書かなかった項目は同梱の既定のまま


def test_checkout_looks_in_repo_root_before_user_home(tmp_path, monkeypatch):
    monkeypatch.delenv("SEITON_HOME", raising=False)
    monkeypatch.setattr(paths, "is_checkout", lambda: True)
    monkeypatch.setattr(paths, "user_home", lambda: str(tmp_path / "u"))
    assert paths.local_bases() == [paths.ROOT, str(tmp_path / "u")]


def test_out_dir_follows_seiton_home_then_checkout_then_user_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "h"))
    assert paths.out_dir() == str(tmp_path / "h" / "out")
    monkeypatch.delenv("SEITON_HOME")
    monkeypatch.setattr(paths, "is_checkout", lambda: True)
    assert paths.out_dir() == os.path.join(paths.ROOT, "out")
    monkeypatch.setattr(paths, "is_checkout", lambda: False)
    monkeypatch.setattr(paths, "user_home", lambda: str(tmp_path / "u"))
    assert paths.out_dir() == str(tmp_path / "u" / "out")


@pytest.mark.skipif(os.name != "nt", reason="Windows の既定の置き場")
def test_default_user_home_is_under_localappdata(tmp_path, monkeypatch):
    monkeypatch.delenv("SEITON_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert paths.user_home() == str(tmp_path / "Seiton-core")


def test_self_dirs(monkeypatch):
    monkeypatch.setattr(paths, "is_checkout", lambda: True)
    assert paths.self_dirs() == [paths.ROOT]
    monkeypatch.setattr(paths, "is_checkout", lambda: False)
    monkeypatch.setattr(paths, "FROZEN", False)
    assert paths.self_dirs() == []
    monkeypatch.setattr(paths, "FROZEN", True)
    assert paths.self_dirs() == [os.path.dirname(os.path.abspath(sys.executable))]


def test_plan_default_out_dir_is_not_the_repo_when_installed(home, tmp_path, make_file, cfg):
    make_file("a.txt", "メモ")
    api.plan(str(tmp_path), "mock", cfg=cfg)                          # out_dir を渡さない
    assert (home / "out").is_dir()


def test_cli_version():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), "--version"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and r.stdout.strip() == f"seiton-core {dlorg.__version__}"
