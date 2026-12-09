# Ayentra

Verify whether critical backend behavior holds before code ships across your stack.

[![Live Showcase](https://img.shields.io/badge/Live_Showcase-ayentra--ai.vercel.app-9E3310?style=flat-square)](https://ayentra-ai.vercel.app/)
[![GitHub Repo](https://img.shields.io/badge/GitHub-Somay--Saini%2Fayentra--ai-14161A?style=flat-square)](https://github.com/Somay-Saini/ayentra-ai)
[![GitHub Marketplace](https://img.shields.io/badge/Marketplace-Ayentra-0969DA?style=flat-square)](https://github.com/marketplace/actions/ayentra-ai)
[![Security Policy](https://img.shields.io/badge/Security_Policy-SECURITY.md-115E32?style=flat-square)](https://github.com/Somay-Saini/ayentra-ai/blob/main/SECURITY.md)

## Quickstart in 60 Seconds

```bash
# 1. Install open-source core offline
pip install ayentra

# 2. Discover risks and contracts across Python, TS/JS, Go, Rust, Java, C++, C#, Ruby/PHP
ayentra scan src/

# 3. Verify explicit invariants dynamically (Python & TypeScript/Node.js)
ayentra check src/ledger.py
ayentra check examples/polyglot/escrow_service.ts
```

## Multi-Language Capabilities Matrix

Ayentra separates **universal verification logic** (invariants, state transitions, counterexamples, SARIF 2.1.0, receipts) from **language-specific adapters** because Python, Node.js, Go, Rust, JVM, and C++ have distinct runtimes and memory models:

| Language Stack | Static Risk & Contract Extraction | Dynamic Property Fuzzing | Concurrency Race Explorer | Sandbox Patch Verification |
| :--- | :---: | :---: | :---: | :---: |
| **Python** | Live | Live (Hypothesis) | Live (Threads + asyncio) | Live (3-stage pytest sandbox) |
| **TypeScript / JavaScript** | Live | Live (Node.js) | Live (`Promise.all` TOCTOU) | Live (3-stage Node.js sandbox) |
| **Go** | Live | Toolchain planned | Static goroutine/mutex/WaitGroup | Diff synthesis |
| **Rust** | Live | Toolchain planned | Static MutexGuard-across-await | Diff synthesis |
| **Java / Kotlin** | Live | Toolchain planned | Static Lock & ConcurrentMap | Diff synthesis |
| **C / C++** | Live | Toolchain planned | Static mutex & `std::thread` | Diff synthesis |
| **C# / .NET** | Live | Toolchain planned | Static `async void` & `SemaphoreSlim` | Diff synthesis |
| **Ruby / PHP** | Live | Toolchain planned | Static transaction lock checks | Diff synthesis |

Run `ayentra languages` locally to inspect which runtimes (`python`, `node`, `go`, `rustc`, `javac`, `g++`, `dotnet`, `ruby`) are available on your workstation.

## Commands

- `ayentra scan [PATH]`: Multi-language invariant and structural concurrency scan with JSON and OASIS SARIF 2.1.0 output.
- `ayentra check <TARGET>`: Runs dynamic property verification, minimal counterexample shrinking, and concurrency schedule exploration.
- `ayentra benchmark`: Runs the reproducible 30-case multi-language corpus including clean control (0% false-positive target) and explicit out-of-scope (`UNSUPPORTED`) checks.
- `ayentra languages`: Prints live support and local runtime availability across all 8 language stacks.
- `ayentra apply-patch <FILE>`: Synthesizes a candidate fix, validates it inside a temporary isolated sandbox, and previews a unified diff (`--yes` to apply).
- `ayentra studio --port 8420`: Launches the local web verification studio.

## Verification Confidence States

Instead of returning a binary green checkmark when runtime coverage is limited, Ayentra reports explicit confidence levels:
- `VIOLATION_VERIFIED`: Reproducible counterexample violated an invariant or concurrency property.
- `NO_VIOLATION_FOUND`: Explored inputs and schedules held under declared bounds (not an unbounded proof across external FFI/network state).
- `STATIC_RISK_DETECTED`: Structural concurrency, precision, or safety issue flagged without dynamic execution.
- `INCONCLUSIVE` / `UNSUPPORTED`: Target lacks dynamic runtime support or hits unmodeled external I/O boundaries.

## Security & Privacy

- 100% offline core verification: no source files, ASTs, or secrets leave your workstation or CI runner.
- Reproducible receipts include SHA-256 content hashes alongside coverage limitations.
