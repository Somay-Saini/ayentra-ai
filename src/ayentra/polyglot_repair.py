"""Deterministic multi-language patch synthesizer with live Node.js sandbox verification for JS/TS."""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
from pathlib import Path
import re
from typing import Any

from ayentra.js_runner import verify_js_ts_patch_in_sandbox
from ayentra.polyglot import PolyglotScanResult, scan_polyglot_file


@dataclass
class PolyglotPatchResult:
    original_filepath: str
    language: str
    patched_source: str
    unified_diff: str
    strategy_name: str
    sandbox_verified: bool
    status_label: str
    verification_details: dict[str, Any] = field(default_factory=dict)


def _find_matching_brace(text: str, open_brace_idx: int) -> int:
    """Return index of closing '}' matching '{' at open_brace_idx, skipping strings and comments."""
    depth = 0
    i = open_brace_idx
    n = len(text)
    in_str: str | None = None
    in_line_cmt = False
    in_block_cmt = False

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_cmt:
            if ch == "\n":
                in_line_cmt = False
            i += 1
            continue
        if in_block_cmt:
            if ch == "*" and nxt == "/":
                in_block_cmt = False
                i += 2
                continue
            i += 1
            continue
        if in_str is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_cmt = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_cmt = True
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _wrap_first_async_method_with_lock(source: str, needs_idempotency: bool = False) -> str:
    """Safely wrap async method body inside a balanced-brace async lock queue and optional eventId guard."""
    updated = source
    if "private _lock" not in updated:
        updated = re.sub(
            r"(export\s+class\s+[A-Za-z_][A-Za-z0-9_]*\s*\{)",
            r"\1\n  private _lock: Promise<void> = Promise.resolve();",
            updated,
            count=1,
        )
    if needs_idempotency and "private processedEventsSet" not in updated:
        updated = re.sub(
            r"(private _lock: Promise<void> = Promise\.resolve\(\);)",
            r"\1\n  private processedEventsSet = new Set<string>();",
            updated,
            count=1,
        )

    m_sig = re.search(
        r"^[ \t]*async\s+[A-Za-z_][A-Za-z0-9_]*\s*\(([^)]*)\)[^{]*\{",
        updated,
        flags=re.MULTILINE,
    )
    if not m_sig:
        return updated

    open_idx = m_sig.end() - 1
    close_idx = _find_matching_brace(updated, open_idx)
    if close_idx <= open_idx:
        return updated

    params_str = m_sig.group(1)
    body = updated[open_idx + 1:close_idx]
    idemp_guard = ""
    if needs_idempotency and "eventId" in params_str:
        idemp_guard = (
            "      if (this.processedEventsSet.has(eventId)) { return; }\n"
            "      this.processedEventsSet.add(eventId);\n"
        )

    reindented_lines = []
    for ln in body.strip("\n").splitlines():
        reindented_lines.append(("    " + ln) if ln.strip() else "")
    inner_body = "\n".join(reindented_lines)

    wrapped_body = (
        "\n"
        "    const prev = this._lock;\n"
        "    let release = () => {};\n"
        "    this._lock = new Promise<void>((resolve) => { release = resolve; });\n"
        "    await prev;\n"
        "    try {\n"
        f"{idemp_guard}"
        f"{inner_body}\n"
        "    } finally {\n"
        "      release();\n"
        "    }\n"
        "  "
    )
    return updated[:open_idx + 1] + wrapped_body + updated[close_idx:]


def _repair_typescript(source: str, scan: PolyglotScanResult) -> tuple[str, str]:
    updated = source
    strategies: list[str] = []
    rule_ids = {f.rule_id for f in scan.findings}

    # 1. Remove unfiltered Object.assign(this, req.body / payload / updates) mass assignment
    if "AYENTRA-TS-002" in rule_ids:
        new_u = re.sub(
            r"^\s*Object\.assign\(\s*this\s*,\s*(?:req\.body|payload|input|updates)\s*\)\s*;?\s*$",
            "    // [ayentra] Filtered unsafe Object.assign mass assignment",
            updated,
            flags=re.MULTILINE,
        )
        if new_u != updated:
            updated = new_u
            strategies.append("Allowlist Mass-Assignment Guard")

    # 2. Wrap unguarded JSON.parse(...) if present without try
    if "AYENTRA-TS-004" in rule_ids:
        new_u = re.sub(
            r"^(\s*)(const|let)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*JSON\.parse\(([^)]+)\)\s*;?",
            r"\1let \3: unknown = null;\n\1try {\n\1  \3 = JSON.parse(\4);\n\1} catch {\n\1  \3 = null;\n\1}",
            updated,
            flags=re.MULTILINE,
        )
        if new_u != updated:
            updated = new_u
            strategies.append("JSON.parse Try/Catch Guard")

    # 3. Guard parseFloat/Number NaN/non-positive inputs AND direct numeric withdraw/debit underflows
    if "AYENTRA-TS-003" in rule_ids or "parseFloat(" in updated:
        new_u = re.sub(
            r"(^[ \t]*const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*parseFloat\([^)]+\);?)",
            r"\1\n    if (!Number.isFinite(\2) || \2 <= 0) {\n      throw new RangeError('\2 must be a positive finite number');\n    }",
            updated,
            flags=re.MULTILINE,
        )
        if new_u != updated:
            updated = new_u
            strategies.append("Finite Positive Amount Guard")

    # 4. Guard numeric balance subtraction if withdraw/debit allows negative amount
    if "this.balance -= amount" in updated and "amount <= 0" not in updated:
        updated = updated.replace(
            "this.balance -= amount",
            "if (!Number.isFinite(amount) || amount <= 0 || amount > this.balance) throw new RangeError('invalid amount');\n    this.balance -= amount",
        )
        strategies.append("Solvent Balance Bounds Guard")

    # 5. Add async critical-section lock & idempotency guard where async race or webhook risk detected
    if ("AYENTRA-TS-001" in rule_ids or "AYENTRA-TS-006" in rule_ids) and "private _lock" not in updated:
        updated = _wrap_first_async_method_with_lock(updated, needs_idempotency=("AYENTRA-TS-006" in rule_ids))
        strategies.append("Async Lock + Idempotency Guard" if "AYENTRA-TS-006" in rule_ids else "Async Lock Serialization")

    return updated, " + ".join(strategies) or "TypeScript Deterministic Guards"


def _repair_go(source: str, scan: PolyglotScanResult) -> tuple[str, str]:
    updated = source
    rule_ids = {f.rule_id for f in scan.findings}
    strategies: list[str] = []

    if "AYENTRA-GO-001" in rule_ids and "defer " not in updated:
        updated = re.sub(
            r"([A-Za-z_][A-Za-z0-9_.]*)\.Lock\(\)",
            r"\1.Lock()\n\tdefer \1.Unlock()",
            updated,
            count=1,
        )
        strategies.append("Go Defer Unlock Guard")

    if "AYENTRA-GO-004" in rule_ids:
        updated = re.sub(
            r"([ \t]*)([A-Za-z_][A-Za-z0-9_]*\s*:?=\s*[^\n/]+/\s*(?:float64\()?([A-Za-z_][A-Za-z0-9_]*)\)?)",
            r'\1if \3 == 0 {\n\1\treturn errors.New("division by zero")\n\1}\n\1\2',
            updated,
            count=1,
        )
        strategies.append("Zero-Divisor Guard")

    return updated, " + ".join(strategies) or "Go Structural Hardening"


def _repair_rust(source: str, scan: PolyglotScanResult) -> tuple[str, str]:
    updated = source
    strategies: list[str] = []
    if any(f.rule_id == "AYENTRA-RS-003" for f in scan.findings):
        new_u = updated.replace(".unwrap()", "?")
        if new_u != updated:
            updated = new_u
            strategies.append("Propagate Result via ? Operator")
    if any(f.rule_id == "AYENTRA-RS-005" for f in scan.findings):
        new_u = re.sub(
            r"\b([A-Za-z_][A-Za-z0-9_.]*balance)\s*-=\s*([A-Za-z_][A-Za-z0-9_]*)\s*;",
            r'\1 = \1.checked_sub(\2).ok_or("insufficient balance")?;',
            updated,
        )
        if new_u != updated:
            updated = new_u
            strategies.append("Checked Integer Subtraction")
    return updated, " + ".join(strategies) or "Rust Safety Refactor"


def synthesize_polyglot_patch(
    filepath: str | Path,
    *,
    seed: int = 42,
    max_examples: int = 120,
) -> PolyglotPatchResult:
    """Synthesize a minimal multi-language candidate patch and verify dynamically where supported."""
    path = Path(filepath).resolve()
    orig = path.read_text(encoding="utf-8", errors="replace")
    scan = scan_polyglot_file(path)

    if scan.language == "typescript":
        patched, strat = _repair_typescript(orig, scan)
        details = verify_js_ts_patch_in_sandbox(path, patched, seed=seed, max_examples=max_examples)
        verified = bool(details.get("sandbox_verified", False))
        label = "VERIFIED CANDIDATE FIX" if verified else "CANDIDATE DIFF ONLY"
    elif scan.language == "go":
        patched, strat = _repair_go(orig, scan)
        verified = False
        label = "STATIC DIFF SYNTHESIZED"
        details = {"notes": "Install Go toolchain (`go test -race`) to run full native sandbox verification."}
    elif scan.language == "rust":
        patched, strat = _repair_rust(orig, scan)
        verified = False
        label = "STATIC DIFF SYNTHESIZED"
        details = {"notes": "Run `cargo test` in CI to verify Rust borrow/async compilation."}
    else:
        patched = orig
        strat = f"{scan.adapter} Advisory"
        verified = False
        label = "ADVISORY SUGGESTIONS"
        details = {"notes": "Inspect structural findings and add native runtime check in CI."}

    diff = "".join(
        difflib.unified_diff(
            orig.splitlines(keepends=True),
            patched.splitlines(keepends=True),
            fromfile=f"a/{path.name}",
            tofile=f"b/{path.name}",
        )
    )

    return PolyglotPatchResult(
        original_filepath=path.as_posix(),
        language=scan.language,
        patched_source=patched,
        unified_diff=diff,
        strategy_name=strat,
        sandbox_verified=verified,
        status_label=label,
        verification_details=details,
    )
