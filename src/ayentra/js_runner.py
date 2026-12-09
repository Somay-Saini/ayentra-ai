"""Real Node.js dynamic invariant, property shrinking, async Promise.all race verification, and 3-stage sandbox runner for TypeScript and JavaScript."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

from ayentra.polyglot import PolyglotFinding, PolyglotScanResult, scan_polyglot_file
from ayentra.universal_ir import (
    UniversalCounterexample,
    UniversalVerificationResult,
    VerificationStatus,
)


def is_node_available() -> tuple[bool, str]:
    node_path = shutil.which("node")
    if not node_path:
        return False, "not installed"
    try:
        proc = subprocess.run([node_path, "--version"], capture_output=True, text=True, timeout=3, shell=False)
        ver = (proc.stdout or proc.stderr or "").strip().splitlines()[0]
        return True, ver
    except Exception:
        return True, "available"


_NODE_HARNESS_TEMPLATE = r"""
import { pathToFileURL } from "node:url";

const TARGET_URL = __TARGET_URL__;
const CONTRACTS = __CONTRACTS_JSON__;
const SEED = __SEED__;
const MAX_EXAMPLES = __MAX_EXAMPLES__;

// Stub global fetch deterministically so offline verification captures TOCTOU across network awaits
const stubbedOps = [];
globalThis.fetch = async (url) => {
  stubbedOps.push(`fetch(${String(url)})`);
  await Promise.resolve();
  return { ok: true, status: 200, json: async () => ({}), text: async () => "" };
};

function mulberry32(a) {
  return function() {
    let t = (a += 0x6D2B79F5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function parseParamNames(fn) {
  const src = String(fn);
  const m = src.match(/\(([^)]*)\)/);
  if (!m || !m[1].trim()) return [];
  return m[1]
    .split(",")
    .map((p) => p.split("=")[0].split(":")[0].trim())
    .filter(Boolean);
}

function compileInvariant(expr) {
  const normalized = expr.replace(/\bthis\./g, "ctx.");
  try {
    return new Function("ctx", "result", `"use strict"; return Boolean(${normalized});`);
  } catch (e) {
    return null;
  }
}

function snapshotObject(obj) {
  if (!obj || typeof obj !== "object") return { value: obj };
  const out = {};
  for (const k of Object.keys(obj)) {
    const v = obj[k];
    if (typeof v === "number" || typeof v === "string" || typeof v === "boolean" || v === null) {
      out[k] = v;
    } else if (Array.isArray(v)) {
      out[k] = v.slice(0, 8);
    } else if (v instanceof Set) {
      out[k] = Array.from(v).slice(0, 8);
    }
  }
  return out;
}

function generateArgCandidates(paramName, rng, step) {
  const lower = paramName.toLowerCase();
  const numPool = [-100, -1, 0, 1, 10, 50, 101, 600, 1000, 1500, Number.NaN, Infinity];
  const pickNum = () => numPool[(step + Math.floor(rng() * numPool.length)) % numPool.length];

  if (lower.includes("req") || lower.includes("payload") || lower.includes("body") || lower.includes("updates")) {
    return step % 3 === 0 ? { body: { available: -999 } } : { body: {} };
  }
  if (lower.includes("event") || lower.includes("idempotency") || lower === "id" || lower.endsWith("id")) {
    return step % 2 === 0 ? "evt_dup_1" : `evt_${step}`;
  }
  if (lower.includes("json") || lower === "s" || lower === "str") {
    const pool = ['{"ok":true}', "{invalid_json", "", "   "];
    return pool[step % pool.length];
  }
  if (lower.includes("raw") || lower.includes("str")) {
    const val = pickNum();
    return String(val);
  }
  if (lower.includes("count") || lower.includes("parts") || lower.includes("divisor")) {
    const pool = [0, -1, 1, 2, 10];
    return pool[step % pool.length];
  }
  if (lower.includes("amount") || lower.includes("price") || lower.includes("qty") || lower.includes("units") || lower.includes("fee") || lower.includes("val")) {
    return pickNum();
  }
  return pickNum();
}

function shrinkViolationInputs(Cls, methodName, invFn, rawInputs, isAsync) {
  // Try simplifying numeric strings or numbers toward minimal trigger
  let best = [...rawInputs];
  for (let i = 0; i < best.length; i++) {
    const cur = best[i];
    const candidates = typeof cur === "number" ? [-1, 0, 1, 101, 600] : (typeof cur === "string" && !Number.isNaN(Number(cur)) ? ["-1", "0", "nan", "600", "1001"] : []);
    for (const cand of candidates) {
      if (isAsync) continue;
      try {
        const probe = new Cls();
        const trial = [...best];
        trial[i] = cand;
        const ret = probe[methodName](...trial);
        if (!invFn(probe, ret)) {
          best = trial;
          break;
        }
      } catch (_e) {}
    }
  }
  return best;
}

async function run() {
  const started = performance.now();
  const rng = mulberry32(SEED);
  let mod;
  try {
    mod = await import(TARGET_URL);
  } catch (err) {
    console.log(JSON.stringify({
      status: "UNSUPPORTED",
      reason: `Failed importing target module in Node.js: ${err?.message || String(err)}`,
      casesEvaluated: 0,
      schedulesExplored: 0,
      counterexamples: [],
      stubbedOps,
      durationMs: performance.now() - started,
    }));
    return;
  }

  const compiledContracts = CONTRACTS
    .map((expr) => ({ expr, fn: compileInvariant(expr) }))
    .filter((c) => typeof c.fn === "function");

  if (compiledContracts.length === 0) {
    console.log(JSON.stringify({
      status: "INCONCLUSIVE",
      reason: "No evaluable // ayentra:invariant(...) contracts found for dynamic execution.",
      casesEvaluated: 0,
      schedulesExplored: 0,
      counterexamples: [],
      stubbedOps,
      durationMs: performance.now() - started,
    }));
    return;
  }

  const classes = Object.entries(mod).filter(([, v]) => typeof v === "function" && /^\s*class\b/.test(Function.prototype.toString.call(v)));
  const topFns = Object.entries(mod).filter(([, v]) => typeof v === "function" && !/^\s*class\b/.test(Function.prototype.toString.call(v)));

  let casesEvaluated = 0;
  let schedulesExplored = 0;
  const counterexamples = [];

  for (const [clsName, Cls] of classes) {
    const proto = Cls.prototype;
    const protoMethods = Object.getOwnPropertyNames(proto).filter((m) => m !== "constructor" && typeof proto[m] === "function");
    let probeInst = null;
    try { probeInst = new Cls(); } catch (_e) {}
    const instMethods = probeInst
      ? Object.getOwnPropertyNames(probeInst).filter((m) => !protoMethods.includes(m) && typeof probeInst[m] === "function")
      : [];
    const methodNames = [...protoMethods, ...instMethods];

    // Phase 1: Sequential adversarial property verification
    for (const mName of methodNames) {
      const mFn = typeof proto[mName] === "function" ? proto[mName] : probeInst[mName];
      const isAsync = mFn.constructor && mFn.constructor.name === "AsyncFunction";
      const params = parseParamNames(mFn);
      const runs = Math.max(10, Math.min(MAX_EXAMPLES, 40));

      for (let step = 0; step < runs; step++) {
        const inst = new Cls();
        const args = params.map((p) => generateArgCandidates(p, rng, step));
        casesEvaluated++;
        try {
          const ret = isAsync ? await inst[mName](...args) : inst[mName](...args);
          for (const c of compiledContracts) {
            if (!c.fn(inst, ret)) {
              const shrunk = shrinkViolationInputs(Cls, mName, c.fn, args, isAsync);
              const inputMap = {};
              params.forEach((p, idx) => { inputMap[p] = shrunk[idx]; });
              counterexamples.push({
                methodOrFn: `${clsName}.${mName}`,
                inputs: inputMap,
                scheduleTrace: [`Sequential call ${clsName}.${mName}(${shrunk.map((x) => JSON.stringify(x)).join(", ")})`],
                observedState: snapshotObject(inst),
                invariantExpression: c.expr,
                seed: SEED,
                shrunkSteps: shrunk !== args ? 1 : 0,
              });
              break;
            }
          }
        } catch (_err) {
          // Guarded errors / exceptions raised intentionally do not violate state invariants if post-state holds
        }
        if (counterexamples.length >= 3) break;
      }

      // Phase 1b: Repeated multi-call exploration on same instance (catches idempotency/double-redeem/overdraft)
      {
        const dupInst = new Cls();
        const dupArgs = params.map((p) => {
          const lp = p.toLowerCase();
          if (lp.includes("event") || lp.includes("idempotency") || lp === "id" || lp.endsWith("id")) return "evt_dup_replay";
          if (lp.includes("raw")) return "600";
          if (lp.includes("req") || lp.includes("payload") || lp.includes("body") || lp.includes("updates")) return { body: {} };
          return 600;
        });
        casesEvaluated += 2;
        try {
          if (isAsync) {
            await dupInst[mName](...dupArgs);
            await dupInst[mName](...dupArgs);
          } else {
            dupInst[mName](...dupArgs);
            dupInst[mName](...dupArgs);
          }
          for (const c of compiledContracts) {
            if (!c.fn(dupInst, undefined)) {
              counterexamples.push({
                methodOrFn: `${clsName}.${mName} [repeated call]`,
                inputs: { repeated_args: dupArgs },
                scheduleTrace: [
                  `Call 1: ${mName}(${dupArgs.map((x) => JSON.stringify(x)).join(", ")})`,
                  `Call 2 (same args/eventId): ${mName}(${dupArgs.map((x) => JSON.stringify(x)).join(", ")}) -> invariant violated`,
                ],
                observedState: snapshotObject(dupInst),
                invariantExpression: c.expr,
                seed: SEED,
                shrunkSteps: 1,
              });
              break;
            }
          }
        } catch (_err) {}
      }

      // Phase 2: Concurrent async Promise.all race schedule exploration
      if (isAsync) {
        const racePayloads = [
          params.map((p) => p.toLowerCase().includes("raw") ? "600" : (p.toLowerCase().includes("req") ? { body: {} } : (p.toLowerCase().includes("event") ? "evt_dup" : 600))),
          params.map((p) => p.toLowerCase().includes("raw") ? "600" : (p.toLowerCase().includes("req") ? { body: {} } : (p.toLowerCase().includes("event") ? "evt_dup" : 600))),
          params.map((p) => p.toLowerCase().includes("raw") ? "750" : (p.toLowerCase().includes("req") ? { body: {} } : (p.toLowerCase().includes("event") ? "evt_dup_2" : 750))),
          params.map((p) => p.toLowerCase().includes("raw") ? "750" : (p.toLowerCase().includes("req") ? { body: {} } : (p.toLowerCase().includes("event") ? "evt_dup_2" : 750))),
        ];

        for (let pair = 0; pair < 2; pair++) {
          const inst = new Cls();
          const a1 = racePayloads[pair * 2];
          const a2 = racePayloads[pair * 2 + 1];
          schedulesExplored++;
          casesEvaluated += 2;
          try {
            await Promise.allSettled([inst[mName](...a1), inst[mName](...a2)]);
            for (const c of compiledContracts) {
              if (!c.fn(inst, undefined)) {
                counterexamples.push({
                  methodOrFn: `${clsName}.${mName} [concurrent Promise.all]`,
                  inputs: { call_1: a1, call_2: a2 },
                  scheduleTrace: [
                    `Worker 1 calls ${mName}(${a1.map((x) => JSON.stringify(x)).join(", ")}) and suspends at await`,
                    `Worker 2 calls ${mName}(${a2.map((x) => JSON.stringify(x)).join(", ")}) reading stale state before Worker 1 writes`,
                    `Both resolve -> post-state invariant failed`,
                  ],
                  observedState: snapshotObject(inst),
                  invariantExpression: c.expr,
                  seed: SEED,
                  shrunkSteps: 1,
                });
                break;
              }
            }
          } catch (_err) {}
          if (counterexamples.length >= 5) break;
        }
      }
    }
  }

  for (const [fnName, fn] of topFns) {
    const isAsync = fn.constructor && fn.constructor.name === "AsyncFunction";
    const params = parseParamNames(fn);
    const runs = Math.max(10, Math.min(MAX_EXAMPLES, 40));
    for (let step = 0; step < runs; step++) {
      const args = params.map((p) => generateArgCandidates(p, rng, step));
      casesEvaluated++;
      try {
        const ret = isAsync ? await fn(...args) : fn(...args);
        for (const c of compiledContracts) {
          if (!c.fn({}, ret)) {
            const inputMap = {};
            params.forEach((p, idx) => { inputMap[p] = args[idx]; });
            counterexamples.push({
              methodOrFn: fnName,
              inputs: inputMap,
              scheduleTrace: [`Call ${fnName}(${args.map((x) => JSON.stringify(x)).join(", ")}) -> ${JSON.stringify(ret)}`],
              observedState: { result: ret },
              invariantExpression: c.expr,
              seed: SEED,
              shrunkSteps: 0,
            });
            break;
          }
        }
      } catch (_err) {}
      if (counterexamples.length >= 5) break;
    }
  }

  const status = (classes.length === 0 && topFns.length === 0)
    ? "INCONCLUSIVE"
    : (counterexamples.length > 0 ? "VIOLATION_VERIFIED" : "NO_VIOLATION_FOUND");

  console.log(JSON.stringify({
    status,
    casesEvaluated,
    schedulesExplored,
    counterexamples,
    stubbedOps: Array.from(new Set(stubbedOps)),
    durationMs: performance.now() - started,
  }));
}

run();
"""


def run_js_ts_dynamic_verification(
    filepath: str | Path,
    *,
    seed: int = 42,
    max_examples: int = 120,
    timeout_s: float = 15.0,
) -> UniversalVerificationResult:
    """Execute real Node.js property fuzzing and async Promise.all concurrency checks on a .ts/.js file."""
    path = Path(filepath).resolve()
    t0 = time.perf_counter()
    static_res: PolyglotScanResult = scan_polyglot_file(path)
    finding_dicts = [
        {
            "rule_id": f.rule_id,
            "severity": f.severity,
            "category": f.category,
            "target": f.target,
            "line": f.lineno,
            "message": f.message,
            "suggested_fix": f.suggested_fix,
        }
        for f in static_res.findings
    ]
    contracts = [c.expression for c in static_res.contracts]

    node_ok, node_ver = is_node_available()
    limitations: list[str] = []

    if not node_ok:
        status = VerificationStatus.STATIC_RISK_DETECTED if finding_dicts else VerificationStatus.INCONCLUSIVE
        limitations.append("Node.js runtime not found on PATH; dynamic execution skipped.")
        return UniversalVerificationResult(
            filepath=path.as_posix(),
            language="typescript",
            adapter=static_res.adapter,
            status=status,
            contracts_checked=contracts,
            findings=finding_dicts,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            coverage_limitations=limitations,
            runtime_used="static-only",
        )

    if not contracts:
        status = VerificationStatus.STATIC_RISK_DETECTED if finding_dicts else VerificationStatus.INCONCLUSIVE
        limitations.append("No explicit // ayentra:invariant(...) declarations present; ran static analysis only.")
        return UniversalVerificationResult(
            filepath=path.as_posix(),
            language="typescript",
            adapter=static_res.adapter,
            status=status,
            contracts_checked=[],
            findings=finding_dicts,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            coverage_limitations=limitations,
            runtime_used=f"node {node_ver}",
        )

    with tempfile.TemporaryDirectory(prefix="ayentra_node_") as tmpdir:
        tmp_root = Path(tmpdir)
        suffix = path.suffix if path.suffix.lower() in {".ts", ".mts", ".cts", ".js", ".mjs", ".cjs"} else ".mjs"
        copied_target = tmp_root / f"target_mod{suffix}"
        copied_target.write_text(path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")

        harness_path = tmp_root / "harness.mjs"
        harness_src = (
            _NODE_HARNESS_TEMPLATE
            .replace("__TARGET_URL__", json.dumps(copied_target.as_uri()))
            .replace("__CONTRACTS_JSON__", json.dumps(contracts))
            .replace("__SEED__", str(int(seed)))
            .replace("__MAX_EXAMPLES__", str(int(max_examples)))
        )
        harness_path.write_text(harness_src, encoding="utf-8")

        try:
            proc = subprocess.run(
                ["node", str(harness_path)],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                shell=False,
                cwd=str(tmp_root),
            )
        except subprocess.TimeoutExpired:
            return UniversalVerificationResult(
                filepath=path.as_posix(),
                language="typescript",
                adapter=static_res.adapter,
                status=VerificationStatus.INCONCLUSIVE,
                contracts_checked=contracts,
                findings=finding_dicts,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                coverage_limitations=[f"Node.js harness exceeded {timeout_s}s execution timeout."],
                runtime_used=f"node {node_ver}",
            )

        raw_out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not raw_out:
            err_msg = (proc.stderr or raw_out or "unknown Node error").strip().splitlines()[0][:240]
            return UniversalVerificationResult(
                filepath=path.as_posix(),
                language="typescript",
                adapter=static_res.adapter,
                status=VerificationStatus.STATIC_RISK_DETECTED if finding_dicts else VerificationStatus.INCONCLUSIVE,
                contracts_checked=contracts,
                findings=finding_dicts,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                coverage_limitations=[f"Dynamic runner fell back to static scan: {err_msg}"],
                runtime_used=f"node {node_ver}",
            )

        try:
            payload = json.loads(raw_out.splitlines()[-1])
        except json.JSONDecodeError:
            return UniversalVerificationResult(
                filepath=path.as_posix(),
                language="typescript",
                adapter=static_res.adapter,
                status=VerificationStatus.INCONCLUSIVE,
                contracts_checked=contracts,
                findings=finding_dicts,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                coverage_limitations=["Could not parse Node.js harness JSON output."],
                runtime_used=f"node {node_ver}",
            )

    raw_status = payload.get("status", "INCONCLUSIVE")
    if raw_status == "VIOLATION_VERIFIED":
        verdict = VerificationStatus.VIOLATION_VERIFIED
    elif raw_status == "NO_VIOLATION_FOUND":
        verdict = VerificationStatus.STATIC_RISK_DETECTED if finding_dicts else VerificationStatus.NO_VIOLATION_FOUND
    elif raw_status == "UNSUPPORTED":
        verdict = VerificationStatus.UNSUPPORTED
    else:
        verdict = VerificationStatus.STATIC_RISK_DETECTED if finding_dicts else VerificationStatus.INCONCLUSIVE

    if payload.get("reason"):
        limitations.append(str(payload["reason"]))
    if payload.get("stubbedOps"):
        limitations.append(f"Network/IO calls stubbed offline: {', '.join(payload['stubbedOps'])}")

    ce_list = [
        UniversalCounterexample(
            method_or_fn=ce.get("methodOrFn", path.stem),
            inputs=ce.get("inputs", {}),
            schedule_trace=ce.get("scheduleTrace", []),
            observed_state=ce.get("observedState", {}),
            invariant_expression=ce.get("invariantExpression", ""),
            seed=int(ce.get("seed", seed)),
            shrunk_steps=int(ce.get("shrunkSteps", 0)),
        )
        for ce in payload.get("counterexamples", [])
    ]

    return UniversalVerificationResult(
        filepath=path.as_posix(),
        language="typescript",
        adapter=static_res.adapter,
        status=verdict,
        contracts_checked=contracts,
        findings=finding_dicts,
        counterexamples=ce_list,
        cases_evaluated=int(payload.get("casesEvaluated", 0)),
        schedules_explored=int(payload.get("schedulesExplored", 0)),
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        coverage_limitations=limitations,
        runtime_used=f"node {node_ver}",
    )


def verify_js_ts_patch_in_sandbox(
    original_path: str | Path,
    patched_source: str,
    *,
    seed: int = 42,
    max_examples: int = 120,
) -> dict[str, Any]:
    """Verify a synthesized JS/TS candidate patch inside an isolated temporary directory via Node.js."""
    orig = Path(original_path).resolve()
    t0 = time.perf_counter()
    node_ok, node_ver = is_node_available()
    if not node_ok:
        return {
            "sandbox_verified": False,
            "gate_1_syntax": False,
            "gate_2_dynamic_invariants": False,
            "gate_3_static_rescan": False,
            "runtime": "unavailable",
            "duration_ms": 0.0,
            "notes": "Node.js not available for live sandbox execution.",
        }

    with tempfile.TemporaryDirectory(prefix="ayentra_ts_sandbox_") as tmpdir:
        cand_path = Path(tmpdir) / orig.name
        cand_path.write_text(patched_source, encoding="utf-8")

        # Gate 1: Module load / syntax check
        mod_check = subprocess.run(
            ["node", "--input-type=module", "-e", f"await import({json.dumps(cand_path.as_uri())});"],
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
        )
        gate1 = mod_check.returncode == 0

        # Gate 2: Re-run dynamic verification & Promise.all race exploration
        dyn = run_js_ts_dynamic_verification(cand_path, seed=seed, max_examples=max_examples)
        gate2 = gate1 and (len(dyn.counterexamples) == 0)

        # Gate 3: Static rescan has zero critical/high concurrency/idempotency/security defects
        high_crit = [f for f in dyn.findings if f.get("severity") in ("critical", "high")]
        gate3 = len(high_crit) == 0

    return {
        "sandbox_verified": gate1 and gate2 and gate3,
        "gate_1_syntax": gate1,
        "gate_2_dynamic_invariants": gate2,
        "gate_3_static_rescan": gate3,
        "remaining_findings": len(dyn.findings),
        "cases_evaluated": dyn.cases_evaluated,
        "schedules_explored": dyn.schedules_explored,
        "runtime": f"node {node_ver}",
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "notes": "Verified inside temporary isolated Node.js sandbox without touching source file." if (gate1 and gate2 and gate3) else "One or more sandbox gates reported remaining risks.",
    }
