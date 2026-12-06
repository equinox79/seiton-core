"""固定の正解データ（tests/golden/cases/*.json）。Python 版の mock の計画が、保存済みと一致することを確かめる。
別の実装（Rust など）は、同じ JSON から入力を作り、同じ計画を出すことで適合を確かめる（tests/golden/README.md）。
挙動を意図して変えたときは `python -m tests.golden.generate` で書き直し、差分をレビューする。"""
import glob
import json
import os

import jsonschema
import pytest

from tests.conftest import ROOT
from tests.golden.util import CASES_DIR, run_case

CASES = sorted(glob.glob(os.path.join(CASES_DIR, "*.json")))


def test_rules_vectors_are_up_to_date():
    """tests/golden/rules.json（ルール関数ごとの入出力。Rust 版の正解）が、いまの Python 版の出力と同じ。"""
    from tests.golden import gen_rules
    with open(gen_rules.PATH, encoding="utf-8") as f:
        assert f.read() == gen_rules.render(), "python -m tests.golden.gen_rules で書き直し、差分をレビューしてください"


def test_there_are_golden_cases():
    assert CASES, "tests/golden/cases/ が空です（python -m tests.golden.generate）"


@pytest.mark.parametrize("path", CASES, ids=[os.path.basename(p) for p in CASES])
def test_plan_matches_golden(path):
    with open(path, encoding="utf-8") as f:
        case = json.load(f)
    assert run_case(case) == case["expected"]


@pytest.mark.parametrize("path", CASES, ids=[os.path.basename(p) for p in CASES])
def test_golden_plan_matches_schema(path):
    with open(path, encoding="utf-8") as f:
        case = json.load(f)
    with open(os.path.join(ROOT, "schema", "plan.schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    plan = dict(case["expected"], generated_at="2000-01-01T00:00:00", seconds=0.0, root="/x", prompt_version="x")
    jsonschema.validate(plan, schema)
