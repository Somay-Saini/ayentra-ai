from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ayentra.baseline import BASELINE_SCHEMA, build_baseline, diff_against_baseline, load_baseline, write_baseline
from ayentra.cli import main
from ayentra.engine import run_verification_engine
from ayentra.junit import build_junit_xml
from ayentra.regress import emit_regression_tests, violation_from_payload, violation_to_payload

pytest_plugins = ["pytester"]

BUGGY = textwrap.dedent(
    '''
    from ayentra import invariant


    @invariant("result >= 0")
    def withdraw(balance: int, amount: int) -> int:
        return balance - amount


    @invariant("result >= 0")
    def fee(amount: int) -> int:
        return abs(amount) // 100
    '''
)

FIXED = BUGGY.replace(
    "    return balance - amount",
    "    if amount < 0 or amount > balance:\n        raise ValueError('invalid amount')\n    return balance - amount",
)


def _check(path: Path):
    res = run_verification_engine(path, seed_val=42, max_examples=60)
    return [(path, res, [])]


def test_engine_finds_seeded_bug(tmp_path: Path) -> None:
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    results = _check(target)
    violations = results[0][1].violations
    assert len(violations) == 1
    assert violations[0].invariant.target_name == "withdraw"


def test_baseline_roundtrip_new_known_fixed(tmp_path: Path) -> None:
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    results = _check(target)
    base_path = tmp_path / "ayentra-baseline.json"
    assert write_baseline(base_path, results, tmp_path) == 1

    doc = json.loads(base_path.read_text(encoding="utf-8"))
    assert doc["schema"] == BASELINE_SCHEMA
    assert doc["entries"][0]["file"] == "wallet.py"

    known = load_baseline(base_path)
    diff = diff_against_baseline(results, known, tmp_path)
    assert not diff.has_new and len(diff.known) == 1 and not diff.fixed

    # Fingerprint is stable when unrelated lines shift the invariant down the file.
    target.write_text("# moved\n# moved\n" + BUGGY, encoding="utf-8")
    shifted = _check(target)
    assert not diff_against_baseline(shifted, known, tmp_path).has_new

    # Once fixed, the entry is reported as fixed and nothing is new.
    target.write_text(FIXED, encoding="utf-8")
    fixed_diff = diff_against_baseline(_check(target), known, tmp_path)
    assert not fixed_diff.has_new and len(fixed_diff.fixed) == 1


def test_baseline_never_marks_unchecked_files_fixed(tmp_path: Path) -> None:
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    known = build_baseline(_check(target), tmp_path)
    entries = {e["fingerprint"]: e for e in known["entries"]}
    other = tmp_path / "other.py"
    other.write_text(FIXED, encoding="utf-8")
    diff = diff_against_baseline(_check(other), entries, tmp_path)
    assert diff.fixed == []


def test_baseline_rejects_unknown_schema(tmp_path: Path) -> None:
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"schema": "nope", "entries": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_baseline(bad)
    assert load_baseline(tmp_path / "missing.json") == {}


def test_junit_marks_only_violated_invariant_failed(tmp_path: Path) -> None:
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    xml_text = build_junit_xml(_check(target), tmp_path)
    root = ET.fromstring(xml_text.split("\n", 1)[1])
    assert root.get("tests") == "2" and root.get("failures") == "1"
    cases = root.findall(".//testcase")
    failed = [c for c in cases if c.find("failure") is not None]
    assert len(failed) == 1 and failed[0].get("name").startswith("withdraw")
    assert "Counterexample" in failed[0].find("failure").text


def test_counterexample_payload_roundtrip(tmp_path: Path) -> None:
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    v = _check(target)[0][1].violations[0]
    payload = json.loads(json.dumps(violation_to_payload(v)))
    back = violation_from_payload(payload)
    assert back.invariant.expression == v.invariant.expression
    assert back.counterexample == payload["counterexample"]


def _run_pytest(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", str(path), "-q", "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        cwd=path.parent,
        timeout=300,
    )


def test_emitted_regression_test_fails_then_passes_after_fix(tmp_path: Path) -> None:
    target = tmp_path / "src" / "wallet.py"
    target.parent.mkdir()
    target.write_text(BUGGY, encoding="utf-8")
    written = emit_regression_tests(_check(target), tmp_path / "tests")
    assert len(written) == 1

    red = _run_pytest(written[0])
    assert red.returncode == 1, red.stdout + red.stderr
    assert "still breaks" in red.stdout

    target.write_text(FIXED, encoding="utf-8")
    green = _run_pytest(written[0])
    assert green.returncode == 0, green.stdout + green.stderr


def test_cli_baseline_gate_fails_only_on_new_violations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    base = tmp_path / "ayentra-baseline.json"

    assert main(["check", str(target), "--max-examples", "60", "--summary"]) == 1
    assert main(["check", str(target), "--max-examples", "60", "--summary", "--baseline", str(base), "--update-baseline"]) == 0
    assert main(["check", str(target), "--max-examples", "60", "--summary", "--baseline", str(base)]) == 0

    target.write_text(BUGGY.replace("abs(amount) // 100", "amount // 100"), encoding="utf-8")
    assert main(["check", str(target), "--max-examples", "60", "--summary", "--baseline", str(base)]) == 1

    junit = tmp_path / "out" / "junit.xml"
    emit = tmp_path / "regressions"
    main(["check", str(target), "--max-examples", "60", "--summary", "--junit", str(junit), "--emit-tests", str(emit)])
    assert junit.is_file() and list(emit.glob("test_ayentra_regression_*.py"))


def test_cli_update_baseline_requires_path(tmp_path: Path) -> None:
    target = tmp_path / "wallet.py"
    target.write_text(BUGGY, encoding="utf-8")
    assert main(["check", str(target), "--update-baseline"]) == 2


def test_python_dash_m_entrypoint() -> None:
    proc = subprocess.run([sys.executable, "-m", "ayentra", "--help"], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0
    assert "check" in proc.stdout


def test_pytest_plugin_is_inert_without_flag_and_reports_with_flag(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(wallet=BUGGY, test_plain="def test_ok():\n    assert True\n")

    plain = pytester.runpytest_subprocess("-q", "-p", "no:cacheprovider")
    plain.assert_outcomes(passed=1)

    gated = pytester.runpytest_subprocess("-q", "-p", "no:cacheprovider", "--ayentra", "--ayentra-max-examples", "60")
    gated.assert_outcomes(passed=1, failed=1)
    out = gated.stdout.str()
    assert "Invariant violated: result >= 0" in out
    assert "minimal counterexample" in out
    assert "--emit-tests" in out


def test_pytest_plugin_baseline_filters_known_violations(pytester: pytest.Pytester) -> None:
    wallet_path = pytester.path / "wallet.py"
    wallet_path.write_text(BUGGY, encoding="utf-8")
    base_file = pytester.path / "ayentra-baseline.json"
    assert main(["check", str(wallet_path), "--max-examples", "60", "--summary", "--baseline", str(base_file), "--update-baseline"]) == 0
    pytester.makepyfile(test_plain="def test_ok():\n    assert True\n")

    baselined = pytester.runpytest_subprocess(
        "-q",
        "-p",
        "no:cacheprovider",
        "--ayentra",
        "--ayentra-max-examples",
        "60",
        "--ayentra-baseline",
        str(base_file),
    )
    baselined.assert_outcomes(passed=2)


def test_junit_sanitizes_control_chars_and_emits_properties(tmp_path: Path) -> None:
    target = tmp_path / "ctrl.py"
    target.write_text(
        textwrap.dedent(
            r"""
            from ayentra import invariant

            @invariant("chr(0) not in result")
            def echo_ctrl(s: str) -> str:
                return "\x00bad"
            """
        ),
        encoding="utf-8",
    )
    xml_text = build_junit_xml(_check(target), tmp_path)
    assert "\x00" not in xml_text
    root = ET.fromstring(xml_text.split("\n", 1)[1])
    assert root.find(".//property[@name='seed']") is not None
    assert root.find(".//property[@name='cases_evaluated']") is not None


def test_pyproject_config_and_doctor_and_changed_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.ayentra]\nseed = 17\nmax_examples = 25\n',
        encoding="utf-8",
    )
    mod = tmp_path / "safe.py"
    mod.write_text(
        textwrap.dedent(
            """
            from ayentra import invariant

            @invariant("result >= 0")
            def non_neg(x: int) -> int:
                return abs(x)
            """
        ),
        encoding="utf-8",
    )
    receipt = tmp_path / "receipt.json"
    assert main(["check", str(mod), "--json-out", str(receipt)]) == 0
    data = json.loads(receipt.read_text(encoding="utf-8"))
    assert data["seed"] == 17

    doc_json = tmp_path / "doctor.json"
    assert main(["doctor", "--path", str(tmp_path), "--json-out", str(doc_json)]) == 0
    doc_data = json.loads(doc_json.read_text(encoding="utf-8"))
    assert doc_data["instrumented_python_files"] == 1

    # Verify --changed-only skips unchanged committed file in a temporary git repo
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@ayentra.dev"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    assert main(["check", str(mod), "--changed-only"]) == 0
