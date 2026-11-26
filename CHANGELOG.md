# Changelog

All notable changes to this project will be documented in this file.

## [2026-11-26] Recursive Self-Improvement Release

### Added & Changed
- **Contracts, Config & Safe Expression Engine**:
  - Added `@requires(...)` preconditions, `check_idempotency` and `check_determinism` behavioral checks, `[tool.ayentra]` configuration in `pyproject.toml`, and hardened AST expression evaluation with `timedelta`, `implies`, `is_sorted`, `no_duplicates`, `is_finite`, `ord`, and `chr`.
- **Rich Type Synthesis & Deterministic Asyncio Interleaving**:
  - Added Hypothesis strategy synthesis for `timedelta`, `NewType`, `Annotated`, `Final`, `TypedDict`, `NamedTuple`, `Sequence`, `Mapping`, and `AbstractSet`, plus recursive `@dataclass` rehydration and fixed `@domain` range/tuple handling.
  - Added deterministic `asyncio` coroutine interleaving (`explore_async_interleavings`), 3-worker thread preemption contention, timeout deadlock detection, and mid-flight dirty-read checks.
- **Repair Synthesis & Static Discovery**:
  - Added safe AST import insertion preserving module docstrings and `__future__`, scope-aware return guarding, `asyncio.Lock` synthesis (`async with self._async_lock`), split-commit atomic rollback transforms, `Decimal` zero-division guards, and iterative multi-violation sandbox verification.
  - Expanded `ast_analyzer.py` with 7 high-signal bug detectors and fixed `__init__`-only attribute false positives.
- **Developer Workflow, Adoption & Polyglot Adapters**:
  - Added native pytest plugin (`pytest --ayentra`, `--ayentra-baseline`), violation baselines (`--baseline`, `--update-baseline`), JUnit XML exports (`--junit`), counterexample regression test generation (`--emit-tests`), `--changed-only` git gating, `ayentra doctor`, `ayentra dogfood --self`, and `ayentra scan` static preview adapters for Go and TypeScript/JavaScript with OASIS SARIF 2.1.0 rules `AYENTRA001` through `AYENTRA003`.
  - Expanded and verified automated test suite to `175` passing tests.

## [2026-11-16] Production Release

### Added & Changed
- **Production Release & Repository Naming (`Somay-Saini/ayentra-ai`)**:
  - Promoted package classifier to `Development Status :: 5 - Production/Stable` and updated PyPI/GitHub metadata to `Somay-Saini/ayentra-ai`.
  - Added multi-step state transition verification (`TransitionSpec`, `TransactionPolicy` with `strict_atomic` and `selective_drop`, `SecurityPrincipal`, `StateSnapshot`, `transition_invariant`, `load_toml_transitions`).
  - Added field-allowlist + security audit dispatch AST repair synthesis and anti-silent-drop / anti-silent-403 regression assertions.
  - Emitted OASIS SARIF 2.1.0 compliant non-empty fix `replacements` when patched diffs are present, expanded suite to `139` passing tests.

## [2026-11-03] Initial Release

### Added

- **Invariant Verification Engine**:
  - Declarative `@invariant(...)` decorators and `ayentra.toml` workspace contract configuration.
  - Automatic hypothesis strategy synthesis from Python type annotations (primitives, `decimal.Decimal`, `datetime.date`, `datetime.datetime`, `Optional`, `Union`, `list`, `dict`, `tuple`, `set`, `frozenset`, `Literal`, `Enum`, and nested `@dataclass`).
  - Support for synchronous functions and `async def` coroutines.
  - Property-based adversarial input shrinking to isolate minimal counterexample vectors.
  - Machine-readable JSON execution receipts (`ayentra-receipt.json`) with target file SHA-256 digests, seeds, case counts, and execution metrics.

- **Deterministic Concurrency Exploration**:
  - `@invariant(..., check_concurrency=True)` decorator support for state machines.
  - Thread preemption with line-level execution tracing using `sys.settrace`.
  - Barrier synchronization across concurrent single-method, multi-argument, and cross-method invocation sequences (such as `reserve` and `release`).
  - Automated detection and trace shrinking for time-of-check to time-of-use (TOCTOU) race conditions.

- **Three-Stage Sandbox Auto-Patch Verification**:
  - Non-destructive candidate patch synthesis generating unified diffs.
  - Isolated temporary directory sandbox verification executing three sequential gates:
    1. Replay of minimal failing counterexample.
    2. Full property-based and concurrency invariant test sweep.
    3. Project existing pytest regression test execution.
  - Safe patch application to disk via `ayentra apply-patch <target> --yes`.

- **Security & CI Integrations**:
  - Native OASIS SARIF 2.1.0 report generation (`ayentra check --sarif <path.sarif>`) compatible with GitHub Advanced Security code scanning.
  - GitHub Actions composite action (`action.yml`) with automated `GITHUB_STEP_SUMMARY` generation and PR review commenting.
  - Plain-English business risk categorization: Critical (financial drift), High (operational integrity), and Medium (logic discrepancies).
  - Mock PR review generator (`ayentra pr-mock`) for local preview of bot feedback and unified diffs.

- **Ayentra Studio Local Inspector**:
  - Offline browser-based verification interface (`ayentra studio --port 8420`).
  - Soft Neutral Light design system: `#F6F5F2` base parchment, `#FCFCFA` cards, `#FFFFFF` panels, `#1E232A` slate text.
  - Status filtering by `All Invariants`, `Violations Only`, and `Candidate Suggestions`.
  - Global keyboard shortcuts (`Ctrl+Enter` and `Alt+Enter`) to trigger verification gates.
  - One-click unified diff clipboard export and gated patch application via `POST /api/apply-patch`.
  - One-click receipt export to download `ayentra-receipt.json`.

- **Dogfood Hub & Production Failure Patterns**:
  - Curated pattern repository in `dogfood_receipt.json` covering Celery queues, Redis token buckets, Requests connection pools, escrow payment ledgers, telemetry parsers, inventory ledgers, and scheduler race conditions.
  - Full reproducible CLI verification and auto-patch commands for all reference patterns.

- **Test Suite & Verification**:
  - 106 automated tests covering engine invariants, AST extraction, concurrency exploration, sandbox repairs, CLI subcommands, PR mock lifecycle, and studio web endpoints.
