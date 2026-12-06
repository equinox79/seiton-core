"""公開サンプル（samples/en）の整合性と、compare --gold のテスト。"""
import json
import os

import pytest

import organize
from dlorg import paths
from tests.conftest import ROOT

SAMPLES = os.path.join(ROOT, "samples", "en")
EN_CFG = os.path.join(ROOT, "dlorg", "data", "locales", "en", "config.json")


def gold_rows():
    with open(os.path.join(SAMPLES, "gold.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def test_every_gold_row_points_to_an_existing_file_with_a_valid_theme():
    themes = json.load(open(EN_CFG, encoding="utf-8"))["themes"]
    rows = gold_rows()
    assert len(rows) >= 30
    assert len({r["path"] for r in rows}) == len(rows)
    for r in rows:
        assert os.path.isfile(os.path.join(SAMPLES, r["path"])), r["path"]
        assert r["theme"] in themes, r
        assert set(r) <= {"path", "theme", "date", "title", "sensitive", "theme_alt", "date_alt"}


def test_only_the_secrets_theme_is_sensitive_and_each_theme_has_samples():
    rows = gold_rows()
    assert {r["theme"] for r in rows if r["sensitive"]} == {"Secrets & credentials"}
    assert all(r["sensitive"] for r in rows if r["theme"] == "Secrets & credentials")
    counts = {}
    for r in rows:
        counts[r["theme"]] = counts.get(r["theme"], 0) + 1
    assert min(counts.values()) >= 2


def test_samples_hold_no_real_looking_secrets_or_contact_details():
    blob = "\n".join(open(os.path.join(SAMPLES, r["path"]), encoding="utf-8").read() for r in gold_rows())
    for bad in ("@gmail", "@yahoo", "sk-", "ghp_", "AKIA", "-----BEGIN"):
        assert bad not in blob, bad


def test_compare_gold_option_scores_a_given_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEITON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SEITON_LANGUAGE", "en")
    monkeypatch.setattr(paths, "local_bases", lambda: [str(tmp_path / "home")])
    code = organize.main(["compare", "--target", SAMPLES, "--gold", os.path.join(SAMPLES, "gold.jsonl"),
                          "--gold-only", "--models", "mock", "--out", str(tmp_path / "out")])
    assert code in (0, None)
    out = capsys.readouterr().out + capsys.readouterr().err
    assert "mock" in out


def test_compare_gold_option_reports_a_missing_file(tmp_path, capsys):
    code = organize.main(["compare", "--target", SAMPLES, "--gold", str(tmp_path / "nope.jsonl"), "--models", "mock",
                          "--out", str(tmp_path / "out")])
    assert code == organize.EXIT_INPUT
