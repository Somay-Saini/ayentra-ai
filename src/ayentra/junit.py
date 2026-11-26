"""JUnit XML export so invariant results show up natively in GitLab, Jenkins,
Azure DevOps, CircleCI, Buildkite and any other CI that reads JUnit reports.

Every checked invariant (and transition invariant) becomes one test case. A
case fails when the engine produced a violation for that exact invariant, and
the failure body carries the shrunk counterexample and the execution trace so
a reviewer can reproduce it without rerunning the gate.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Sequence

from ayentra.contracts import invariant

CheckResultTriple = tuple[Path, Any, Sequence[Any]]

_ILLEGAL_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@invariant(
    "all(ord(c) >= 32 or c in '\\t\\n\\r' for c in result)",
    description="Sanitized XML text must contain only valid XML 1.0 characters",
    check_idempotency=True,
)
def _sanitize_xml_text(text: str) -> str:
    return _ILLEGAL_XML_CHARS_RE.sub("", text)


def _relative_posix(path: Path | str, root: Path) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _case_name(spec: Any) -> str:
    expr = " ".join(spec.expression.split())
    return _sanitize_xml_text(f"{spec.target_name}: {expr}")


def _failure_text(violation: Any) -> str:
    lines = [
        f"Target: {violation.failing_target}",
        f"Method: {violation.verification_method}",
        f"Expected: {violation.expected_state_desc}",
        f"Seed: {violation.seed}",
        "Counterexample:",
        json.dumps(violation.counterexample, indent=2, default=str, sort_keys=True),
    ]
    if violation.trace_steps:
        lines.append("Trace:")
        lines.extend(f"  {step}" for step in violation.trace_steps)
    lines.append("State:")
    lines.append(json.dumps(violation.actual_state, indent=2, default=str, sort_keys=True))
    return _sanitize_xml_text("\n".join(lines))


def build_junit_xml(results: Iterable[CheckResultTriple], root: Path) -> str:
    suites = ET.Element("testsuites", name="ayentra")
    total_tests = total_failures = 0
    total_time = 0.0

    for filepath, engine_res, _patches in results:
        rel = _relative_posix(filepath, root)
        specs = list(engine_res.invariants_checked) + list(getattr(engine_res, "transitions_checked", []))
        file_seconds = engine_res.duration_ms / 1000.0
        suite = ET.SubElement(suites, "testsuite", name=rel)
        props = ET.SubElement(suite, "properties")
        ET.SubElement(props, "property", name="seed", value=str(getattr(engine_res, "seed", 42)))
        ET.SubElement(props, "property", name="cases_evaluated", value=str(getattr(engine_res, "total_cases_evaluated", 0)))

        by_key: dict[tuple[str, str], Any] = {}
        for violation in engine_res.violations:
            inv = violation.invariant
            by_key.setdefault((inv.target_name, inv.expression), violation)

        failures = 0
        per_case = file_seconds / len(specs) if specs else 0.0
        seen_keys: set[tuple[str, str]] = set()
        for spec in specs:
            key = (spec.target_name, spec.expression)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            case = ET.SubElement(
                suite,
                "testcase",
                classname=rel,
                name=_case_name(spec),
                file=rel,
                line=str(spec.lineno),
                time=f"{per_case:.6f}",
            )
            violation = by_key.get(key)
            if violation is not None:
                failures += 1
                fail = ET.SubElement(
                    case,
                    "failure",
                    message=_sanitize_xml_text(f"Invariant violated: {' '.join(spec.expression.split())}"),
                    type=_sanitize_xml_text(str(violation.verification_method)),
                )
                fail.text = _failure_text(violation)

        # A violation whose spec was not listed (should not happen) still must fail the build.
        for key, violation in by_key.items():
            if key not in seen_keys:
                failures += 1
                case = ET.SubElement(suite, "testcase", classname=rel, name=_case_name(violation.invariant), time="0")
                fail = ET.SubElement(
                    case,
                    "failure",
                    message="Invariant violated",
                    type=_sanitize_xml_text(str(violation.verification_method)),
                )
                fail.text = _failure_text(violation)
                seen_keys.add(key)

        suite.set("tests", str(len(seen_keys)))
        suite.set("failures", str(failures))
        suite.set("errors", "0")
        suite.set("time", f"{file_seconds:.6f}")
        total_tests += len(seen_keys)
        total_failures += failures
        total_time += file_seconds

    suites.set("tests", str(total_tests))
    suites.set("failures", str(total_failures))
    suites.set("errors", "0")
    suites.set("time", f"{total_time:.6f}")
    ET.indent(suites)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(suites, encoding="unicode") + "\n"
