"""--verbose（plan / apply）のテスト。通常の出力は変えず、指定したときだけ詳しく出す。"""
import json
import os

import pytest

import organize
from dlorg import paths


@pytest.fixture
def folder(make_file, tmp_path, monkeypatch):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "local_bases", lambda: [str(tmp_path / "home")])
    for i in range(3):
        make_file(f"D/note_{i}.txt", f"meeting notes about project {i}", 30)
    make_file("D/wifi.txt", "wifi password: abc123", 30)
    return str(tmp_path / "D")


def plan(folder, tmp_path, *extra):
    return organize.main(["plan", "--model", "mock", "--target", folder, "--out", str(tmp_path / "out"), *extra])


def test_plan_verbose_lists_every_decision(folder, tmp_path, capsys):
    assert plan(folder, tmp_path, "--verbose") == 0
    out = capsys.readouterr().out
    assert "判定の一覧（4件）" in out
    for name in ("note_0.txt", "note_1.txt", "note_2.txt", "wifi.txt"):
        assert name in out
    assert "keep" in out and "→" in out


def test_plan_without_verbose_is_unchanged(folder, tmp_path, capsys):
    assert plan(folder, tmp_path) == 0
    out = capsys.readouterr().out
    assert "判定の一覧" not in out and "note_0.txt" not in out


def test_short_flag_and_english_label(folder, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SEITON_LANGUAGE", "en")
    assert plan(folder, tmp_path, "-v") == 0
    assert "Decisions (4):" in capsys.readouterr().out


def test_verbose_keeps_stdout_pure_json_when_json_goes_to_stdout(folder, tmp_path, capsys):
    assert plan(folder, tmp_path, "-v", "--json", "-") == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out)["summary"]["total"] == 4          # 標準出力はJSONだけ
    assert "判定の一覧" in cap.err                                # 詳細は標準エラー


def test_apply_verbose_does_not_truncate(tmp_path, make_file, capsys, monkeypatch):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "local_bases", lambda: [str(tmp_path / "home")])
    n = 60
    for i in range(n):
        make_file(f"D/f{i:02d}.txt", f"x{i}", 30)
    root = str(tmp_path / "D")
    pj = str(tmp_path / "plan.json")
    assert organize.main(["plan", "--model", "mock", "--target", root, "--out", str(tmp_path / "out"), "--json", pj]) == 0
    capsys.readouterr()
    assert organize.main(["apply", pj, "--out", str(tmp_path / "out")]) == 0
    short = capsys.readouterr().out
    assert "他 10 件" in short and "f59.txt" not in short          # 通常は50件で省略
    assert organize.main(["apply", pj, "--out", str(tmp_path / "out"), "-v"]) == 0
    full = capsys.readouterr().out
    assert "f59.txt" in full and "他 " not in full
