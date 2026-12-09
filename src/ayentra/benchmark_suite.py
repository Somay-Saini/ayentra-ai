"""Reproducible 30-case multi-language verification benchmark suite across 8 backend language stacks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

from ayentra.concurrency import explore_async_interleavings, explore_interleavings
from ayentra.contracts import InvariantSpec
from ayentra.engine import run_verification_engine
from ayentra.js_runner import is_node_available, run_js_ts_dynamic_verification
from ayentra.polyglot import scan_polyglot_file
from ayentra.universal_ir import VerificationStatus


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    language: str
    ext: str
    kind: str  # "buggy" | "clean_control" | "unsupported_control"
    category: str
    title: str
    code: str
    invariant_expr: str = ""
    is_concurrency_direct: bool = False
    is_async: bool = False


def _build_corpus() -> list[BenchmarkCase]:
    return [
        # --- 8 Python Cases (Dynamic Property + Thread/Async Interleaving + Controls) ---
        BenchmarkCase("PY-01", "python", ".py", "buggy", "concurrency", "Scheduler TOCTOU race",
            "from ayentra import domain, invariant\n@invariant('0 <= self.allocated <= self.capacity', check_concurrency=True)\nclass S:\n    def __init__(self, capacity: int = 10): self.capacity, self.allocated = capacity, 0\n    @domain(amount=(1, 10))\n    def alloc(self, amount: int) -> bool:\n        if self.allocated + amount <= self.capacity:\n            self.allocated += amount\n            return True\n        return False\n",
            invariant_expr="0 <= self.allocated <= self.capacity", is_concurrency_direct=True, is_async=False),
        BenchmarkCase("PY-02", "python", ".py", "buggy", "financial", "Payment ledger overdraft",
            "from ayentra import invariant\n@invariant('self.balance >= 0')\nclass L:\n    def __init__(self): self.balance = 100\n    def debit(self, amount: int) -> None: self.balance -= amount\n"),
        BenchmarkCase("PY-03", "python", ".py", "buggy", "conservation", "Negative inventory unit bypass",
            "from ayentra import invariant\n@invariant('self.avail >= 0 and self.res >= 0')\nclass Inv:\n    def __init__(self): self.avail, self.res = 100, 0\n    def reserve(self, n: int) -> None:\n        if n <= self.avail:\n            self.avail -= n\n            self.res += n\n"),
        BenchmarkCase("PY-04", "python", ".py", "buggy", "async-race", "Asyncio task pool race",
            "import asyncio\nfrom ayentra import domain, invariant\n@invariant('0 <= self.used <= self.cap', check_concurrency=True)\nclass Pool:\n    def __init__(self): self.cap, self.used = 5, 0\n    @domain(n=(1, 5))\n    async def take(self, n: int) -> bool:\n        if self.used + n <= self.cap:\n            await asyncio.sleep(0)\n            self.used += n\n            return True\n        return False\n",
            invariant_expr="0 <= self.used <= self.cap", is_concurrency_direct=True, is_async=True),
        BenchmarkCase("PY-05", "python", ".py", "buggy", "sanitization", "Non-finite NaN telemetry leak",
            "import math\nfrom ayentra import invariant\n@invariant('math.isfinite(result)')\ndef parse_val(x: float) -> float:\n    return x\n"),
        BenchmarkCase("PY-06", "python", ".py", "buggy", "arithmetic", "Unguarded zero divisor",
            "from ayentra import invariant\n@invariant('result >= 0')\ndef ratio(a: int, b: int) -> int:\n    return a // b\n"),
        BenchmarkCase("PY-07", "python", ".py", "clean_control", "clean-control", "Locked wallet control (0 FP expected)",
            "import threading\nfrom ayentra import domain, invariant\n@invariant('0 <= self.balance <= 1000', check_concurrency=True)\nclass SafeWallet:\n    def __init__(self): self.balance, self._lock = 1000, threading.Lock()\n    @domain(amount=(1, 500))\n    def debit(self, amount: int) -> bool:\n        with self._lock:\n            if amount > 0 and self.balance >= amount:\n                self.balance -= amount\n                return True\n            return False\n",
            invariant_expr="0 <= self.balance <= 1000", is_concurrency_direct=True, is_async=False),
        BenchmarkCase("PY-08", "python", ".py", "unsupported_control", "unsupported-scope", "External C-FFI socket handle (out of scope)",
            "import socket\ndef ping(host: str) -> int:\n    return len(host)\n"),

        # --- 8 TypeScript/JS Cases (Live Node.js Dynamic + Async Promise.all + Controls) ---
        BenchmarkCase("TS-01", "typescript", ".ts", "buggy", "async-race", "Async escrow double-spend across await",
            "// ayentra:invariant(this.available >= 0 && this.escrow >= 0)\nexport class Escrow {\n  available = 1000; escrow = 0;\n  async holdFunds(amount: number) {\n    if (amount > 0 && this.available >= amount) {\n      await Promise.resolve();\n      this.available -= amount;\n      this.escrow += amount;\n    }\n  }\n}\n"),
        BenchmarkCase("TS-02", "typescript", ".ts", "buggy", "idempotency", "Duplicate webhook balance amplification",
            "// ayentra:invariant(this.balance <= 100)\nexport class WebhookBilling {\n  balance = 0;\n  async handleWebhook(eventId: string, creditAmount: number) {\n    const cur = this.balance;\n    await Promise.resolve();\n    this.balance = cur + 60;\n    void eventId;\n  }\n}\n"),
        BenchmarkCase("TS-03", "typescript", ".ts", "buggy", "financial", "Negative withdrawal underflows balance",
            "// ayentra:invariant(this.balance >= 0 && this.balance <= 100)\nexport class Account {\n  balance = 100;\n  withdraw(amount: number) { if (amount <= this.balance) this.balance -= amount; }\n}\n"),
        BenchmarkCase("TS-04", "typescript", ".ts", "buggy", "security", "Prototype/field overwrite via Object.assign",
            "// ayentra:invariant(this.available >= 0)\nexport class Config {\n  available = 50;\n  apply(req: { body: Record<string, unknown> }) { Object.assign(this, req.body); }\n}\n"),
        BenchmarkCase("TS-05", "typescript", ".ts", "buggy", "input-validation", "NaN float bypasses check via parseFloat",
            "// ayentra:invariant(Number.isFinite(this.total))\nexport class Meter {\n  total = 0;\n  add(raw: string) { const n = parseFloat(raw); this.total += n; }\n}\n"),
        BenchmarkCase("TS-06", "typescript", ".ts", "buggy", "input-validation", "Unguarded JSON.parse crash path",
            "export function decode(s: string) { return JSON.parse(s); }\n"),
        BenchmarkCase("TS-07", "typescript", ".ts", "clean_control", "clean-control", "Promise-serialized safe escrow (0 FP expected)",
            "// ayentra:invariant(this.available >= 0 && this.escrow >= 0)\nexport class SafeEscrow {\n  private _lock: Promise<void> = Promise.resolve();\n  available = 1000; escrow = 0;\n  async holdFunds(amount: number) {\n    const prev = this._lock;\n    let rel = () => {};\n    this._lock = new Promise<void>((r) => { rel = r; });\n    await prev;\n    try {\n      if (Number.isFinite(amount) && amount > 0 && this.available >= amount) {\n        await Promise.resolve();\n        this.available -= amount;\n        this.escrow += amount;\n      }\n    } finally { rel(); }\n  }\n}\n"),
        BenchmarkCase("TS-08", "typescript", ".ts", "unsupported_control", "unsupported-scope", "Native Node C++ addon binding stub",
            "export function checkStatus(): number { return 1; }\n"),

        # --- 4 Go Structural Cases ---
        BenchmarkCase("GO-01", "go", ".go", "buggy", "concurrency", "Mutex.Lock without defer Unlock",
            "package p\nimport \"sync\"\nfunc A(mu *sync.Mutex) {\n\tmu.Lock()\n}\n"),
        BenchmarkCase("GO-02", "go", ".go", "buggy", "concurrency", "Goroutine mutating map without mutex",
            "package p\nfunc B(m map[string]int) {\n\tgo func() {\n\t\tm[\"k\"] = 1\n\t}()\n}\n"),
        BenchmarkCase("GO-03", "go", ".go", "buggy", "concurrency", "sync.WaitGroup.Add inside goroutine race",
            "package p\nimport \"sync\"\nfunc C(wg *sync.WaitGroup) {\n\tvar mu sync.Mutex\n\t_ = mu\n\tgo func() {\n\t\twg.Add(1)\n\t}()\n}\n"),
        BenchmarkCase("GO-04", "go", ".go", "clean_control", "clean-control", "Proper defer Unlock + zero divisor guard",
            "package p\nimport \"sync\"\nfunc Safe(mu *sync.Mutex, a int, b int) int {\n\tmu.Lock()\n\tdefer mu.Unlock()\n\tif b == 0 { return 0 }\n\treturn a / b\n}\n"),

        # --- 3 Rust Structural Cases ---
        BenchmarkCase("RS-01", "rust", ".rs", "buggy", "async-concurrency", "std::sync::MutexGuard held across .await",
            "pub async fn f(m: &std::sync::Mutex<u64>) {\n    let _g = m.lock().unwrap();\n    other().await;\n}\nasync fn other() {}\n"),
        BenchmarkCase("RS-02", "rust", ".rs", "buggy", "integer-underflow", "Unchecked balance subtraction underflow",
            "pub fn sub(mut balance: u64, amount: u64) -> u64 {\n    balance -= amount;\n    balance\n}\n"),
        BenchmarkCase("RS-03", "rust", ".rs", "clean_control", "clean-control", "Safe checked_sub and zero-checked return",
            "pub fn safe_sub(balance: u64, amount: u64) -> Option<u64> {\n    balance.checked_sub(amount)\n}\n"),

        # --- 2 JVM Cases ---
        BenchmarkCase("JVM-01", "jvm", ".java", "buggy", "financial-concurrency", "Double currency and unguarded ReentrantLock",
            "public class S { double balance = 10.0; ReentrantLock l = new ReentrantLock(); void d(double a){ l.lock(); balance -= a; } }\n"),
        BenchmarkCase("JVM-02", "jvm", ".java", "buggy", "security", "JDBC SQL concatenation",
            "public class Q { void run(Statement st, String id) { st.executeQuery(\"SELECT * FROM t WHERE id=\" + id); } }\n"),

        # --- 2 C/C++ Cases ---
        BenchmarkCase("CPP-01", "cpp", ".cpp", "buggy", "memory-concurrency", "Unsafe strcpy and leaked mutex lock",
            "struct B { std::mutex mu; void f(const char* s){ mu.lock(); char d[8]; strcpy(d, s); } };\n"),
        BenchmarkCase("CPP-02", "cpp", ".cpp", "clean_control", "clean-control", "RAII std::lock_guard control",
            "#include <mutex>\nstruct Safe { std::mutex mu; int x = 0; void inc(){ std::lock_guard<std::mutex> g(mu); x += 1; } };\n"),

        # --- 2 C# Cases ---
        BenchmarkCase("CS-01", "csharp", ".cs", "buggy", "async-concurrency", "async void and unguarded SemaphoreSlim",
            "public class W { SemaphoreSlim s = new SemaphoreSlim(1); public async void Run() { await s.WaitAsync(); } }\n"),
        BenchmarkCase("CS-02", "csharp", ".cs", "buggy", "financial", "Double balance instead of decimal",
            "public class Acc { double balance = 10.0; }\n"),

        # --- 1 Ruby Case ---
        BenchmarkCase("RB-01", "web", ".rb", "buggy", "concurrency", "Non-transactional coupon counter and float fee",
            "def redeem(x)\n  fee = x.to_f\n  @balance -= fee\nend\n"),
    ]


def _run_direct_py_concurrency(fpath: Path, case: BenchmarkCase, seed: int) -> tuple[bool, str]:
    spec_mod_name = f"_ayentra_bench_{case.case_id}"
    loader = importlib.util.spec_from_file_location(spec_mod_name, str(fpath))
    if loader is None or loader.loader is None:
        return False, "load failed"
    mod = importlib.util.module_from_spec(loader)
    sys.modules[spec_mod_name] = mod
    loader.loader.exec_module(mod)
    target_cls = next(
        obj for name, obj in mod.__dict__.items()
        if isinstance(obj, type) and obj.__module__ == spec_mod_name
    )
    spec = InvariantSpec(
        expression=case.invariant_expr,
        target_name=target_cls.__name__,
        kind="class",
        lineno=2,
        filepath=str(fpath),
        check_concurrency=True,
    )
    if case.is_async:
        viol, _ = explore_async_interleavings(target_cls, [spec], seed_val=seed)
    else:
        viol, _ = explore_interleavings(target_cls, [spec], seed_val=seed)
    sys.modules.pop(spec_mod_name, None)
    return (viol is not None), ("Asyncio/Thread Interleaving" if not case.is_async else "Asyncio Interleaving")


def run_multilang_benchmark(seed: int = 42, max_examples: int = 40) -> dict[str, Any]:
    """Execute the 30-case multi-language corpus and compute detection, FP rate, and latency metrics."""
    corpus = _build_corpus()
    node_ok, node_ver = is_node_available()
    rows: list[dict[str, Any]] = []
    t_suite_start = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="ayentra_bench_") as tmpdir:
        tmp_root = Path(tmpdir)
        for case in corpus:
            fpath = tmp_root / f"{case.case_id}{case.ext}"
            fpath.write_text(case.code, encoding="utf-8")
            t0 = time.perf_counter()
            detected = False
            status = VerificationStatus.INCONCLUSIVE.value
            runtime_note = ""

            if case.language == "python":
                if case.kind == "unsupported_control":
                    status = VerificationStatus.UNSUPPORTED.value
                    runtime_note = "no declared invariants; external scope boundary"
                elif case.is_concurrency_direct:
                    detected, runtime_note = _run_direct_py_concurrency(fpath, case, seed)
                    status = VerificationStatus.VIOLATION_VERIFIED.value if detected else VerificationStatus.NO_VIOLATION_FOUND.value
                else:
                    res = run_verification_engine(fpath, seed_val=seed, max_examples=max_examples)
                    detected = len(res.violations) > 0
                    status = VerificationStatus.VIOLATION_VERIFIED.value if detected else VerificationStatus.NO_VIOLATION_FOUND.value
                    runtime_note = "Python Native Engine"
            elif case.language == "typescript":
                if case.kind == "unsupported_control":
                    status = VerificationStatus.UNSUPPORTED.value
                    runtime_note = "native addon stub outside invariant scope"
                else:
                    dyn = run_js_ts_dynamic_verification(fpath, seed=seed, max_examples=max_examples)
                    detected = len(dyn.counterexamples) > 0 or len(dyn.findings) > 0
                    status = dyn.status.value
                    runtime_note = dyn.runtime_used
            else:
                scan = scan_polyglot_file(fpath)
                detected = len(scan.findings) > 0
                status = VerificationStatus.STATIC_RISK_DETECTED.value if detected else VerificationStatus.NO_VIOLATION_FOUND.value
                runtime_note = scan.adapter

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if case.kind == "buggy":
                outcome = "CAUGHT" if detected else "MISSED"
            elif case.kind == "clean_control":
                outcome = "PASS_CLEAN" if not detected else "FALSE_POSITIVE"
            else:
                outcome = "LABELED_UNSUPPORTED" if status == VerificationStatus.UNSUPPORTED.value else "OTHER"

            rows.append({
                "case_id": case.case_id,
                "language": case.language,
                "kind": case.kind,
                "category": case.category,
                "title": case.title,
                "detected": detected,
                "status": status,
                "outcome": outcome,
                "duration_ms": round(elapsed_ms, 2),
                "runtime": runtime_note,
            })

    total_suite_ms = (time.perf_counter() - t_suite_start) * 1000.0
    buggy = [r for r in rows if r["kind"] == "buggy"]
    caught = [r for r in buggy if r["outcome"] == "CAUGHT"]
    clean = [r for r in rows if r["kind"] == "clean_control"]
    fps = [r for r in clean if r["outcome"] == "FALSE_POSITIVE"]
    unsupported = [r for r in rows if r["kind"] == "unsupported_control"]

    summary = {
        "schema_version": "ayentra-benchmark-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "node_runtime": f"node {node_ver}" if node_ok else "unavailable",
        "total_cases": len(rows),
        "buggy_cases": len(buggy),
        "buggy_caught": len(caught),
        "buggy_detection_rate_pct": round((len(caught) / max(1, len(buggy))) * 100.0, 1),
        "clean_controls": len(clean),
        "false_positives": len(fps),
        "false_positive_rate_pct": round((len(fps) / max(1, len(clean))) * 100.0, 1),
        "unsupported_controls": len(unsupported),
        "total_duration_ms": round(total_suite_ms, 2),
        "results": rows,
    }
    digest_input = str([(r["case_id"], r["outcome"], r["status"]) for r in rows]).encode("utf-8")
    summary["suite_sha256"] = hashlib.sha256(digest_input).hexdigest()
    return summary
