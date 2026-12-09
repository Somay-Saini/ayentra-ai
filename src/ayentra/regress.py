"""Turn every shrunk counterexample into a permanent pytest regression test.

When Ayentra finds an invariant break it has already done the expensive part:
it searched the input space and shrank the failure to a minimal reproducer.
Throwing that away after the CI run means the same bug can quietly come back
in six months. `ayentra check --emit-tests DIR` writes a plain pytest file per
target that replays each minimal counterexample against the real code.

The generated test fails while the bug exists and passes once it is fixed, so
the usual workflow is: emit, fix, commit both. From then on the regression is
guarded by your normal test suite, even in environments that never run the
Ayentra gate.
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta
from decimal import Decimal
import enum
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable, Sequence
import uuid

from ayentra.contracts import InvariantSpec, TransactionPolicy, TransitionSpec

PAYLOAD_SCHEMA = "ayentra-counterexample/1"

CheckResultTriple = tuple[Path, Any, Sequence[Any]]


def _jsonable(value: Any) -> Any:
    if isinstance(value, enum.Enum):
        return _jsonable(value.value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {k: _jsonable(v) for k, v in dataclasses.asdict(value).items()}
    if isinstance(value, tuple) and hasattr(value, "_fields"):
        return {f: _jsonable(getattr(value, f)) for f in value._fields}
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def violation_to_payload(violation: Any) -> dict[str, Any]:
    inv = violation.invariant
    spec: dict[str, Any] = {
        "type": "transition" if isinstance(inv, TransitionSpec) else "invariant",
        "expression": inv.expression,
        "target_name": inv.target_name,
        "kind": inv.kind,
        "lineno": inv.lineno,
        "description": inv.description,
        "domain_bounds": _jsonable(inv.domain_bounds),
        "requires": getattr(inv, "requires", ""),
    }
    if isinstance(inv, TransitionSpec):
        spec["policy"] = inv.policy.value
        spec["allowed_fields"] = _jsonable(inv.allowed_fields)
    else:
        spec["check_concurrency"] = inv.check_concurrency
        spec["check_idempotency"] = getattr(inv, "check_idempotency", False)
        spec["check_determinism"] = getattr(inv, "check_determinism", False)
    payload = {
        "schema": PAYLOAD_SCHEMA,
        "invariant": spec,
        "verification_method": violation.verification_method,
        "failing_target": violation.failing_target,
        "counterexample": _jsonable(violation.counterexample),
        "trace_steps": list(violation.trace_steps),
        "expected_state_desc": violation.expected_state_desc,
        "seed": violation.seed,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    payload["id"] = f"{violation.failing_target}-{digest}"
    return payload


def violation_from_payload(payload: dict[str, Any], filepath: str = "") -> Any:
    from ayentra.engine import InvariantViolation

    if payload.get("schema") != PAYLOAD_SCHEMA:
        raise ValueError(f"Unsupported counterexample payload schema: {payload.get('schema')!r}")
    spec = payload["invariant"]
    inv: InvariantSpec | TransitionSpec
    if spec.get("type") == "transition":
        inv = TransitionSpec(
            expression=spec["expression"],
            target_name=spec["target_name"],
            kind=spec["kind"],
            lineno=int(spec.get("lineno", 0)),
            filepath=filepath,
            policy=TransactionPolicy(spec.get("policy", TransactionPolicy.STRICT_ATOMIC.value)),
            allowed_fields=dict(spec.get("allowed_fields") or {}),
            description=spec.get("description", ""),
            domain_bounds=dict(spec.get("domain_bounds") or {}),
            requires=spec.get("requires", ""),
        )
    else:
        inv = InvariantSpec(
            expression=spec["expression"],
            target_name=spec["target_name"],
            kind=spec["kind"],
            lineno=int(spec.get("lineno", 0)),
            filepath=filepath,
            description=spec.get("description", ""),
            check_concurrency=bool(spec.get("check_concurrency", False)),
            domain_bounds=dict(spec.get("domain_bounds") or {}),
            requires=spec.get("requires", ""),
            check_idempotency=bool(spec.get("check_idempotency", False)),
            check_determinism=bool(spec.get("check_determinism", False)),
        )
    return InvariantViolation(
        invariant=inv,
        verification_method=payload["verification_method"],
        failing_target=payload["failing_target"],
        counterexample=payload.get("counterexample", {}),
        trace_steps=list(payload.get("trace_steps", [])),
        expected_state_desc=payload.get("expected_state_desc", ""),
        actual_state={},
        seed=int(payload.get("seed", 42)),
        cases_evaluated=1,
        domain_bounds={},
    )


def assert_counterexample_holds(target: Path | str, payload: dict[str, Any]) -> None:
    """Replay one stored counterexample; raise AssertionError while the bug still reproduces."""
    from ayentra.engine import replay_counterexample

    target_path = Path(target)
    if not target_path.is_file():
        raise AssertionError(f"Ayentra regression target no longer exists: {target_path.as_posix()}")
    violation = violation_from_payload(payload, filepath=str(target_path))
    if not replay_counterexample(target_path, violation):
        detail = json.dumps(payload.get("counterexample", {}), indent=2, default=str, sort_keys=True)
        raise AssertionError(
            f"Invariant `{payload['invariant']['expression']}` on {payload['failing_target']} "
            f"still breaks for the recorded minimal counterexample:\n{detail}"
        )


_TEMPLATE = '''"""Ayentra regression tests for {target_rel}.

Generated by `ayentra check --emit-tests`. Each case replays a minimal
counterexample that once broke an invariant. A case fails while that bug
exists and passes once the code is fixed; keep this file in version control
so the bug cannot come back unnoticed.
"""

import json
from pathlib import Path

import pytest

from ayentra.regress import assert_counterexample_holds

TARGET = {target_expr}

PAYLOADS = json.loads({payload_literal})


@pytest.mark.parametrize("payload", PAYLOADS, ids=[p["id"] for p in PAYLOADS])
def test_ayentra_counterexample(payload):
    assert_counterexample_holds(TARGET, payload)
'''


def _target_expression(target: Path, out_dir: Path) -> tuple[str, str]:
    target = target.resolve()
    try:
        rel = os.path.relpath(target, out_dir.resolve())
    except ValueError:
        # Different drive on Windows: fall back to an absolute path.
        return repr(target.as_posix()), target.as_posix()
    rel_posix = Path(rel).as_posix()
    return f"(Path(__file__).resolve().parent / {rel_posix!r}).resolve()", rel_posix


def _safe_stem(path: Path) -> str:
    stem = "".join(ch if ch.isalnum() else "_" for ch in path.stem)
    return stem or "target"


def emit_regression_tests(results: Iterable[CheckResultTriple], out_dir: Path) -> list[Path]:
    """Write one pytest module per target file that had violations. Returns written paths."""
    written: list[Path] = []
    out_dir.mkdir(parents=True, exist_ok=True)
    for filepath, engine_res, _patches in results:
        if not engine_res.violations:
            continue
        target = Path(filepath)
        payloads = [violation_to_payload(v) for v in engine_res.violations]
        target_expr, target_rel = _target_expression(target, out_dir)
        body = _TEMPLATE.format(
            target_rel=target_rel,
            target_expr=target_expr,
            payload_literal=repr(json.dumps(payloads, indent=2, sort_keys=True)),
        )
        name = f"test_ayentra_regression_{_safe_stem(target)}.py"
        out_path = out_dir / name
        if out_path.exists() and out_path in written:
            name = f"test_ayentra_regression_{_safe_stem(target)}_{hashlib.sha256(str(target).encode()).hexdigest()[:6]}.py"
            out_path = out_dir / name
        out_path.write_text(body, encoding="utf-8")
        written.append(out_path)
    return written
