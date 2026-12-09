from __future__ import annotations

import json
from pathlib import Path

from ayentra.benchmark_suite import run_multilang_benchmark
from ayentra.cli import main


def test_thirty_case_multilang_benchmark_zero_fp_and_high_recall(tmp_path: Path) -> None:
    out_json = tmp_path / "bench.json"
    rc = main(["benchmark", "--seed", "42", "--max-examples", "40", "--json-out", str(out_json)])
    assert rc == 0
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["total_cases"] == 30
    assert doc["false_positives"] == 0, f"Unexpected false positives: {[r for r in doc['results'] if r['outcome'] == 'FALSE_POSITIVE']}"
    assert doc["buggy_caught"] == doc["buggy_cases"], f"Missed buggy cases: {[r for r in doc['results'] if r['outcome'] == 'MISSED']}"
    assert doc["unsupported_controls"] == 2
