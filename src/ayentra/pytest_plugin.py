"""Run Ayentra invariant verification inside an ordinary pytest session.

Enable it with `pytest --ayentra`. Every non-test Python module that declares
`@invariant` / `@transition_invariant` contracts (or has entries in a sibling
`ayentra.toml`) becomes one pytest item. The item runs the full property and
concurrency engine and fails with the shrunk counterexample, the trace and an
exact replay command. No separate CI step, no extra workflow file: if your
pipeline already runs pytest, it can now run the invariant gate.

The plugin is inert unless `--ayentra` is passed, so installing the package
never changes the behaviour of an existing test suite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

_SKIP_NAMES = {"conftest.py", "__init__.py", "setup.py", "__main__.py"}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("ayentra", "Ayentra invariant verification")
    group.addoption(
        "--ayentra",
        action="store_true",
        default=False,
        help="Verify modules that declare Ayentra invariants as pytest items.",
    )
    group.addoption(
        "--ayentra-seed",
        type=int,
        default=42,
        help="Deterministic seed for Ayentra property search (default: 42).",
    )
    group.addoption(
        "--ayentra-max-examples",
        type=int,
        default=120,
        help="Max property examples per target (default: 120).",
    )
    group.addoption(
        "--ayentra-baseline",
        type=str,
        default=None,
        help="Baseline JSON path; fail only on violations not recorded in the baseline.",
    )


def _declares_invariants(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    from ayentra.ast_analyzer import analyze_source
    from ayentra.contracts import _find_toml_file, load_toml_invariants, load_toml_transitions

    toml_file = _find_toml_file(str(path), None)
    if "invariant" not in text and toml_file is None:
        return False

    try:
        if analyze_source(path).explicit_decorator_lines:
            return True
    except SyntaxError:
        return False
    if toml_file is None:
        return False
    return bool(load_toml_invariants(toml_file, str(path)) or load_toml_transitions(toml_file, str(path)))


def pytest_collect_file(file_path: Path, parent: pytest.Collector) -> pytest.Collector | None:
    config = parent.config
    if not config.getoption("ayentra"):
        return None
    if file_path.suffix != ".py" or file_path.name in _SKIP_NAMES:
        return None
    if file_path.name.startswith("test_") or file_path.name.endswith("_test.py"):
        return None
    if not _declares_invariants(file_path):
        return None
    return AyentraFile.from_parent(parent, path=file_path)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    ayentra_items = [i for i in items if isinstance(i, AyentraItem)]
    if len(ayentra_items) <= 1:
        return
    from ayentra.cloud import UPGRADE_URL, is_gating_enforced, resolve_credentials

    if is_gating_enforced() and not resolve_credentials():
        # Same open-core rule as `ayentra check <directory>`: the free tier
        # verifies one module per run. Extra modules are skipped loudly, never
        # silently passed.
        reason = (
            "Multi-module invariant gates require an Ayentra Team or Scale license "
            f"(set AYENTRA_API_KEY). Free tier verifies one module per run. {UPGRADE_URL}"
        )
        for item in ayentra_items[1:]:
            item.add_marker(pytest.mark.skip(reason=reason))


class AyentraViolationError(Exception):
    def __init__(self, engine_res: Any, seed: int) -> None:
        super().__init__(f"{len(engine_res.violations)} invariant violation(s)")
        self.engine_res = engine_res
        self.seed = seed


class AyentraFile(pytest.File):
    def collect(self):  # type: ignore[override]
        yield AyentraItem.from_parent(self, name="ayentra-invariants")


class AyentraItem(pytest.Item):
    def runtest(self) -> None:
        from ayentra.baseline import diff_against_baseline, load_baseline
        from ayentra.engine import run_verification_engine

        seed = int(self.config.getoption("ayentra_seed"))
        max_examples = int(self.config.getoption("ayentra_max_examples"))
        baseline_opt = self.config.getoption("ayentra_baseline")
        engine_res = run_verification_engine(self.path, seed_val=seed, max_examples=max_examples)
        self.user_properties.append(("ayentra_cases_evaluated", engine_res.total_cases_evaluated))
        self.user_properties.append(("ayentra_invariants_checked", len(engine_res.invariants_checked)))
        if engine_res.violations:
            if baseline_opt:
                known = load_baseline(Path(baseline_opt))
                root = Path(str(self.config.rootpath))
                diff = diff_against_baseline([(self.path, engine_res, [])], known, root)
                if not diff.has_new:
                    return
                filtered_violations = [v for _, v in diff.new]
                engine_res.violations = filtered_violations
            raise AyentraViolationError(engine_res, seed)

    def repr_failure(self, excinfo: pytest.ExceptionInfo[BaseException], style: Any = None) -> str:  # type: ignore[override]
        err = excinfo.value
        if not isinstance(err, AyentraViolationError):
            return super().repr_failure(excinfo)
        out: list[str] = []
        for idx, v in enumerate(err.engine_res.violations, start=1):
            expr = " ".join(v.invariant.expression.split())
            out.append(f"[{idx}] Invariant violated: {expr}")
            out.append(f"    target:  {v.failing_target}")
            out.append(f"    method:  {v.verification_method}")
            out.append(f"    line:    {v.invariant.lineno}")
            cx = json.dumps(v.counterexample, indent=2, default=str, sort_keys=True)
            out.append("    minimal counterexample:")
            out.extend(f"      {line}" for line in cx.splitlines())
            if v.trace_steps:
                out.append("    trace:")
                out.extend(f"      {step}" for step in v.trace_steps[:20])
                if len(v.trace_steps) > 20:
                    out.append(f"      ... {len(v.trace_steps) - 20} more steps")
            out.append("")
        out.append(f"Replay: ayentra check {self.path.as_posix()} --seed {err.seed}")
        out.append(f"Keep as regression test: ayentra check {self.path.as_posix()} --seed {err.seed} --emit-tests tests/")
        return "\n".join(out)

    def reportinfo(self) -> tuple[Path, int, str]:
        return self.path, 0, f"ayentra invariants: {self.path.name}"
