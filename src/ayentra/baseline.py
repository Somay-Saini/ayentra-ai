"""Violation baselines for adopting Ayentra on an existing codebase.

A team that turns on an invariant gate in a large repository usually finds a
handful of old violations on day one. Blocking every pull request until all of
them are fixed is how gates get switched off. A baseline records the known
violations once, and from then on CI fails only when a *new* invariant break
appears. Known entries that stop reproducing are reported as fixed so the file
can shrink over time.

Fingerprints deliberately ignore line numbers, seeds and concrete
counterexample values: those change when unrelated code moves or when the
shrinker finds a different minimal input for the same bug. A fingerprint is
stable as long as the same invariant on the same target still breaks in the
same way.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from ayentra.contracts import invariant

BASELINE_SCHEMA = "ayentra-baseline/1"

CheckResultTriple = tuple[Path, Any, Sequence[Any]]


def _relative_posix(path: Path | str, root: Path) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


@invariant(
    "result == ' '.join(result.split())",
    description="Normalized expression must collapse whitespace deterministically and idempotently",
    check_idempotency=True,
    check_determinism=True,
)
def _normalize_expression(expr: str) -> str:
    return " ".join(expr.split())


def violation_fingerprint(filepath: Path | str, violation: Any, root: Path) -> str:
    """Return a short stable identifier for one invariant violation."""
    inv = violation.invariant
    parts = [
        _relative_posix(filepath, root),
        inv.target_name,
        _normalize_expression(inv.expression),
        violation.verification_method,
        violation.failing_target,
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:24]


def _entry_for(filepath: Path | str, violation: Any, root: Path) -> dict[str, str]:
    inv = violation.invariant
    return {
        "fingerprint": violation_fingerprint(filepath, violation, root),
        "file": _relative_posix(filepath, root),
        "target": violation.failing_target,
        "invariant": _normalize_expression(inv.expression),
        "method": violation.verification_method,
    }


def build_baseline(results: Iterable[CheckResultTriple], root: Path) -> dict[str, Any]:
    entries: dict[str, dict[str, str]] = {}
    for filepath, engine_res, _patches in results:
        for violation in engine_res.violations:
            entry = _entry_for(filepath, violation, root)
            entries[entry["fingerprint"]] = entry
    return {
        "schema": BASELINE_SCHEMA,
        "entries": sorted(entries.values(), key=lambda e: (e["file"], e["target"], e["invariant"])),
    }


def write_baseline(path: Path, results: Iterable[CheckResultTriple], root: Path) -> int:
    doc = build_baseline(results, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return len(doc["entries"])


def load_baseline(path: Path) -> dict[str, dict[str, str]]:
    """Load baseline entries keyed by fingerprint. A missing file is an empty baseline."""
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"Baseline file {path.as_posix()} is not valid JSON: {err}") from err
    if not isinstance(doc, dict) or doc.get("schema") != BASELINE_SCHEMA:
        raise ValueError(
            f"Baseline file {path.as_posix()} has an unknown schema; expected '{BASELINE_SCHEMA}'. "
            "Regenerate it with --update-baseline."
        )
    entries = doc.get("entries", [])
    if not isinstance(entries, list):
        raise ValueError(f"Baseline file {path.as_posix()} has a malformed 'entries' list.")
    out: dict[str, dict[str, str]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("fingerprint"), str):
            out[entry["fingerprint"]] = entry
    return out


@dataclass
class BaselineDiff:
    new: list[tuple[Path, Any]] = field(default_factory=list)
    known: list[tuple[Path, Any]] = field(default_factory=list)
    fixed: list[dict[str, str]] = field(default_factory=list)

    @property
    def has_new(self) -> bool:
        return bool(self.new)


def diff_against_baseline(
    results: Iterable[CheckResultTriple],
    baseline: dict[str, dict[str, str]],
    root: Path,
) -> BaselineDiff:
    diff = BaselineDiff()
    seen: set[str] = set()
    checked_files: set[str] = set()
    for filepath, engine_res, _patches in results:
        checked_files.add(_relative_posix(filepath, root))
        for violation in engine_res.violations:
            fp = violation_fingerprint(filepath, violation, root)
            seen.add(fp)
            if fp in baseline:
                diff.known.append((Path(filepath), violation))
            else:
                diff.new.append((Path(filepath), violation))
    # Only entries for files that were actually checked can be declared fixed;
    # a partial run must not erase knowledge about files it never looked at.
    for fp, entry in sorted(baseline.items()):
        if fp not in seen and entry.get("file") in checked_files:
            diff.fixed.append(entry)
    return diff
