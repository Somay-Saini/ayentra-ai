"""Universal Verification Intermediate Representation (IR), confidence states, and runtime probes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import re
import shutil
import subprocess
import sys
from typing import Any


class VerificationStatus(str, Enum):
    """Explicit verification confidence verdict across all language adapters."""

    VIOLATION_VERIFIED = "VIOLATION_VERIFIED"
    NO_VIOLATION_FOUND = "NO_VIOLATION_FOUND"
    STATIC_RISK_DETECTED = "STATIC_RISK_DETECTED"
    INCONCLUSIVE = "INCONCLUSIVE"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class LanguageCapability:
    """Honest capability profile and local runtime probe result for one language stack."""

    language: str
    display_name: str
    extensions: tuple[str, ...]
    adapter_name: str
    static_rules_count: int
    supports_contract_extraction: bool
    supports_dynamic_execution: bool
    supports_concurrency_exploration: bool
    supports_sandbox_repair: bool
    runtime_binary: str
    runtime_available: bool
    runtime_version: str
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class UniversalCounterexample:
    """Language-agnostic minimal counterexample trace."""

    method_or_fn: str
    inputs: dict[str, Any]
    schedule_trace: list[str]
    observed_state: dict[str, Any]
    invariant_expression: str
    seed: int
    shrunk_steps: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UniversalVerificationResult:
    """Normalized verification output across Python, TypeScript/JS, Go, Rust, JVM, C/C++, C#, Ruby/PHP."""

    filepath: str
    language: str
    adapter: str
    status: VerificationStatus
    contracts_checked: list[str] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    counterexamples: list[UniversalCounterexample] = field(default_factory=list)
    cases_evaluated: int = 0
    schedules_explored: int = 0
    duration_ms: float = 0.0
    coverage_limitations: list[str] = field(default_factory=list)
    runtime_used: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "filepath": self.filepath,
            "language": self.language,
            "adapter": self.adapter,
            "status": self.status.value,
            "contracts_checked": list(self.contracts_checked),
            "findings": list(self.findings),
            "counterexamples": [c.to_dict() for c in self.counterexamples],
            "cases_evaluated": self.cases_evaluated,
            "schedules_explored": self.schedules_explored,
            "duration_ms": round(self.duration_ms, 2),
            "coverage_limitations": list(self.coverage_limitations),
            "runtime_used": self.runtime_used,
        }


def _probe_binary(candidates: tuple[str, ...], version_args: tuple[str, ...]) -> tuple[bool, str, str]:
    for binary in candidates:
        resolved = shutil.which(binary)
        if not resolved:
            continue
        try:
            proc = subprocess.run(
                [resolved, *version_args],
                capture_output=True,
                text=True,
                timeout=3,
                shell=False,
            )
            raw = (proc.stdout or proc.stderr or "").strip()
            first_line = raw.splitlines()[0].strip() if raw else "available"
            return True, binary, first_line[:96]
        except Exception:
            return True, binary, "installed"
    return False, candidates[0], "not installed locally"


def _parse_node_major(version_str: str) -> int:
    m = re.search(r"v?(\d+)\.", version_str)
    return int(m.group(1)) if m else 0


def detect_language_capabilities() -> list[LanguageCapability]:
    """Probe system toolchains and return accurate multi-language support capabilities."""
    py_ver = f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    node_ok, node_bin, node_ver = _probe_binary(("node",), ("--version",))
    node_major = _parse_node_major(node_ver) if node_ok else 0

    go_ok, go_bin, go_ver = _probe_binary(("go",), ("version",))
    rust_ok, rust_bin, rust_ver = _probe_binary(("rustc", "cargo"), ("--version",))
    jvm_ok, jvm_bin, jvm_ver = _probe_binary(("javac", "java", "kotlinc"), ("-version",))
    cpp_ok, cpp_bin, cpp_ver = _probe_binary(("g++", "clang++", "gcc", "clang", "cl"), ("--version",))
    cs_ok, cs_bin, cs_ver = _probe_binary(("dotnet",), ("--version",))
    rb_ok, rb_bin, rb_ver = _probe_binary(("ruby", "php"), ("--version",))

    ts_dynamic = node_ok and node_major >= 18
    ts_note = (
        f"Live Node.js runtime ({node_ver}) executes JS/TS contracts, async Promise.all race exploration, and 3-stage sandbox verification."
        if node_ok and node_major >= 22
        else (
            f"Node.js runtime ({node_ver}) runs JS contracts and stripped TS harnesses dynamically."
            if ts_dynamic
            else "Static AST risk & invariant extraction active; install Node.js 22+ for dynamic TS/JS race exploration."
        )
    )

    return [
        LanguageCapability(
            language="python",
            display_name="Python",
            extensions=(".py",),
            adapter_name="Python Native Engine",
            static_rules_count=10,
            supports_contract_extraction=True,
            supports_dynamic_execution=True,
            supports_concurrency_exploration=True,
            supports_sandbox_repair=True,
            runtime_binary="python",
            runtime_available=True,
            runtime_version=py_ver,
            notes="Full Hypothesis shrinking, sys.settrace thread interleaving, asyncio coroutine races, and 3-gate sandbox repair.",
        ),
        LanguageCapability(
            language="typescript",
            display_name="TypeScript / JavaScript",
            extensions=(".ts", ".tsx", ".js", ".mjs", ".cjs"),
            adapter_name="TypeScript Static Preview",
            static_rules_count=7,
            supports_contract_extraction=True,
            supports_dynamic_execution=ts_dynamic,
            supports_concurrency_exploration=ts_dynamic,
            supports_sandbox_repair=ts_dynamic,
            runtime_binary=node_bin,
            runtime_available=node_ok,
            runtime_version=node_ver,
            notes=ts_note,
        ),
        LanguageCapability(
            language="go",
            display_name="Go",
            extensions=(".go",),
            adapter_name="Go Static Preview",
            static_rules_count=8,
            supports_contract_extraction=True,
            supports_dynamic_execution=False,
            supports_concurrency_exploration=False,
            supports_sandbox_repair=False,
            runtime_binary=go_bin,
            runtime_available=go_ok,
            runtime_version=go_ver,
            notes="Static goroutine, sync.Mutex, WaitGroup race, SQL, and precision checks + diff synthesis.",
        ),
        LanguageCapability(
            language="rust",
            display_name="Rust",
            extensions=(".rs",),
            adapter_name="Rust Structural Adapter",
            static_rules_count=7,
            supports_contract_extraction=True,
            supports_dynamic_execution=False,
            supports_concurrency_exploration=False,
            supports_sandbox_repair=False,
            runtime_binary=rust_bin,
            runtime_available=rust_ok,
            runtime_version=rust_ver,
            notes="Static MutexGuard-across-await, unsafe pointer, unwrap panic, checked_sub, and precision checks + diff synthesis.",
        ),
        LanguageCapability(
            language="jvm",
            display_name="Java / Kotlin",
            extensions=(".java", ".kt"),
            adapter_name="JVM Structural Adapter",
            static_rules_count=6,
            supports_contract_extraction=True,
            supports_dynamic_execution=False,
            supports_concurrency_exploration=False,
            supports_sandbox_repair=False,
            runtime_binary=jvm_bin,
            runtime_available=jvm_ok,
            runtime_version=jvm_ver,
            notes="Static synchronized/ReentrantLock leak, BigDecimal precision, ConcurrentHashMap check-then-act, and SQL checks.",
        ),
        LanguageCapability(
            language="cpp",
            display_name="C / C++",
            extensions=(".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"),
            adapter_name="C/C++ Structural Adapter",
            static_rules_count=6,
            supports_contract_extraction=True,
            supports_dynamic_execution=False,
            supports_concurrency_exploration=False,
            supports_sandbox_repair=False,
            runtime_binary=cpp_bin,
            runtime_available=cpp_ok,
            runtime_version=cpp_ver,
            notes="Static mutex lock/unlock pairing, std::thread shared ref races, unsafe buffer APIs, and float currency checks.",
        ),
        LanguageCapability(
            language="csharp",
            display_name="C# / .NET",
            extensions=(".cs",),
            adapter_name="C#/.NET Structural Adapter",
            static_rules_count=5,
            supports_contract_extraction=True,
            supports_dynamic_execution=False,
            supports_concurrency_exploration=False,
            supports_sandbox_repair=False,
            runtime_binary=cs_bin,
            runtime_available=cs_ok,
            runtime_version=cs_ver,
            notes="Static async void hazards, SemaphoreSlim finally pairing, await TOCTOU, and decimal currency enforcement.",
        ),
        LanguageCapability(
            language="web",
            display_name="Ruby / PHP",
            extensions=(".rb", ".php"),
            adapter_name="Ruby/PHP Structural Adapter",
            static_rules_count=4,
            supports_contract_extraction=True,
            supports_dynamic_execution=False,
            supports_concurrency_exploration=False,
            supports_sandbox_repair=False,
            runtime_binary=rb_bin,
            runtime_available=rb_ok,
            runtime_version=rb_ver,
            notes="Static transaction lock boundaries, JSON parse safety, SQL interpolation, and float money detection.",
        ),
    ]


def build_universal_receipt(result: UniversalVerificationResult, source_sha256: str) -> dict[str, Any]:
    """Build a normalized verification receipt JSON object with explicit scope and hash metadata."""
    return {
        "schema_version": "ayentra-universal-receipt-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_sha256": source_sha256,
        "hash_note": "SHA-256 digest verifies file content identity; cryptographic signature requires Ed25519 attestation.",
        **result.to_dict(),
    }
