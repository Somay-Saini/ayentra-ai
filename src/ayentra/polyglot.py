"""Universal polyglot invariant extraction and static concurrency/safety adapters across Go, TypeScript/JS, Rust, Java/Kotlin, C/C++, C#, and Ruby/PHP."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "target",
    "bin",
    "obj",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".hypothesis",
    ".tox",
}

_GO_EXTENSIONS = {".go"}
_TS_EXTENSIONS = {".ts", ".tsx", ".js", ".mjs", ".cjs"}
_RUST_EXTENSIONS = {".rs"}
_JVM_EXTENSIONS = {".java", ".kt"}
_CPP_EXTENSIONS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"}
_CS_EXTENSIONS = {".cs"}
_WEB_EXTENSIONS = {".rb", ".php"}

POLYGLOT_EXTENSIONS = (
    _GO_EXTENSIONS
    | _TS_EXTENSIONS
    | _RUST_EXTENSIONS
    | _JVM_EXTENSIONS
    | _CPP_EXTENSIONS
    | _CS_EXTENSIONS
    | _WEB_EXTENSIONS
)

_SLASH_INVARIANT_RE = re.compile(r"//\s*ayentra:invariant\((.+)\)\s*$")
_BLOCK_INVARIANT_RE = re.compile(r"/\*\s*ayentra:invariant\((.+?)\)\s*\*/")
_HASH_INVARIANT_RE = re.compile(r"#\s*ayentra:invariant\((.+)\)\s*$")
_SLASH_CONCURRENCY_RE = re.compile(r"//\s*ayentra:concurrency\b")
_HASH_CONCURRENCY_RE = re.compile(r"#\s*ayentra:concurrency\b")

# Go patterns
_GO_MONEY_RE = re.compile(
    r"\b(balance|amount|price|fee|total|usd|revenue|cost)\b[^\n]*\bfloat(?:32|64)\b"
    r"|\bfloat(?:32|64)\b[^\n]*\b(balance|amount|price|fee|total|usd|revenue|cost)\b",
    re.IGNORECASE,
)
_GO_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")
_GO_FUNC_RE = re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_GO_SQL_CONCAT_RE = re.compile(r"\.(?:Query|QueryRow|Exec)(?:Context)?\s*\([^)]*(?:\+|fmt\.Sprintf)")
_GO_MAP_WRITE_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.]*)\s*\[[^\]]+\]\s*=")

# TypeScript / JS patterns
_TS_THIS_READ_RE = re.compile(r"\bthis\.([A-Za-z_][A-Za-z0-9_]*)")
_TS_THIS_WRITE_RE = re.compile(r"\bthis\.([A-Za-z_][A-Za-z0-9_]*)\s*(?:\+=|-=|\*=|/=|=[^=])")
_TS_MASS_ASSIGN_RE = re.compile(
    r"Object\.assign\([^,]+,\s*(?:req\.body|payload|input|updates)\b|\.\.\.(?:req\.body|payload|input|updates)\b"
)
_TS_PARSEFLOAT_RE = re.compile(r"\b(?:parseFloat|Number)\s*\(")
_TS_JSON_PARSE_RE = re.compile(r"\bJSON\.parse\s*\(")
_TS_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")

# Rust patterns
_RS_FN_RE = re.compile(r"\b(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_RS_MONEY_RE = re.compile(
    r"\b(balance|amount|price|fee|total|usd|cents|escrow)\b\s*:\s*f(?:32|64)\b",
    re.IGNORECASE,
)
_RS_LOCK_RE = re.compile(r"\b(?:let\s+(?:mut\s+)?)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*[^;\n]*\.(?:lock|write|read)\(\)")
_RS_SUB_RE = re.compile(r"\b(balance|available|stock|inventory|credits|remaining)\s*(?:-=|=\s*\1\s*-)")
_RS_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")

# JVM (Java / Kotlin) patterns
_JVM_METHOD_RE = re.compile(
    r"(?:public|private|protected)?\s*(?:static\s+)?(?:synchronized\s+)?[\w<>\[\]]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(|"
    r"\bfun\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("
)
_JVM_MONEY_RE = re.compile(
    r"\b(?:double|float|Double|Float)\s+(balance|amount|price|fee|total|escrow|credits)\b|"
    r"\b(?:val|var)\s+(balance|amount|price|fee|total|escrow|credits)\s*:\s*(?:Double|Float)\b",
    re.IGNORECASE,
)
_JVM_SQL_RE = re.compile(r"\b(?:executeQuery|executeUpdate|createStatement|rawQuery)\s*\([^)]*\+")
_JVM_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")

# C / C++ patterns
_CPP_FN_RE = re.compile(r"^(?!\s*(?:if|for|while|switch|return)\b)[A-Za-z_:<>~*& ]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*\{?")
_CPP_MONEY_RE = re.compile(r"\b(?:float|double)\s+(balance|amount|price|fee|total|escrow|credits)\b", re.IGNORECASE)
_CPP_UNSAFE_MEM_RE = re.compile(r"\b(?:strcpy|strcat|sprintf|gets)\s*\(")
_CPP_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")

# C# patterns
_CS_METHOD_RE = re.compile(r"(?:public|private|protected|internal)?\s*(?:static\s+)?(?:async\s+)?[\w<>\[\]]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_CS_MONEY_RE = re.compile(r"\b(?:float|double)\s+(balance|amount|price|fee|total|escrow|credits)\b", re.IGNORECASE)
_CS_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")

# Ruby / PHP patterns
_WEB_DEF_RE = re.compile(r"^\s*(?:def|function)\s+([A-Za-z_][A-Za-z0-9_!?]*)")
_WEB_SQL_RE = re.compile(r"(?:query|execute|where|find_by_sql)\s*\([^)]*(?:#\{|\.\s*\$|\$\w+)")


@dataclass(frozen=True)
class PolyglotContract:
    filepath: str
    language: str
    adapter: str
    expression: str
    lineno: int
    check_concurrency: bool = False


@dataclass(frozen=True)
class PolyglotFinding:
    filepath: str
    language: str
    adapter: str
    rule_id: str
    severity: str
    category: str
    target: str
    lineno: int
    message: str
    suggested_fix: str


@dataclass
class PolyglotScanResult:
    filepath: str
    language: str
    adapter: str
    contracts: list[PolyglotContract] = field(default_factory=list)
    findings: list[PolyglotFinding] = field(default_factory=list)
    extra_metadata: dict[str, Any] = field(default_factory=dict)


def is_polyglot_file(path: Path) -> bool:
    return path.suffix.lower() in POLYGLOT_EXTENSIONS


def _adapter_for_suffix(suffix: str) -> tuple[str, str]:
    ext = suffix.lower()
    if ext in _GO_EXTENSIONS:
        return "go", "Go Static Preview"
    if ext in _TS_EXTENSIONS:
        return "typescript", "TypeScript Static Preview"
    if ext in _RUST_EXTENSIONS:
        return "rust", "Rust Structural Adapter"
    if ext in _JVM_EXTENSIONS:
        return "jvm", "JVM Structural Adapter"
    if ext in _CPP_EXTENSIONS:
        return "cpp", "C/C++ Structural Adapter"
    if ext in _CS_EXTENSIONS:
        return "csharp", "C#/.NET Structural Adapter"
    return "web", "Ruby/PHP Structural Adapter"


def _strip_comments_cstyle(text: str) -> list[str]:
    """Strip C-style /* ... */ block comments and // line comments while preserving exact line numbers."""
    out_chars: list[str] = []
    i = 0
    n = len(text)
    in_block = False
    in_str: str | None = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_block:
            if ch == "*" and nxt == "/":
                in_block = False
                out_chars.append("  ")
                i += 2
                continue
            out_chars.append("\n" if ch == "\n" else " ")
            i += 1
            continue
        if in_str is not None:
            out_chars.append(ch)
            if ch == "\\" and i + 1 < n:
                out_chars.append(text[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            out_chars.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "*":
            in_block = True
            out_chars.append("  ")
            i += 2
            continue
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out_chars.append(" ")
                i += 1
            continue
        out_chars.append(ch)
        i += 1
    return "".join(out_chars).splitlines()


def _blank_string_literals(line: str) -> str:
    """Replace quoted string contents with spaces to prevent regex/division false positives inside URLs/paths."""
    out: list[str] = []
    i = 0
    n = len(line)
    in_q: str | None = None
    while i < n:
        ch = line[i]
        if in_q is not None:
            if ch == "\\" and i + 1 < n:
                out.append("  ")
                i += 2
                continue
            if ch == in_q:
                in_q = None
                out.append(ch)
            else:
                out.append(" ")
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_q = ch
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _scan_go(path: Path, text: str) -> PolyglotScanResult:
    raw_lines = text.splitlines()
    code_lines = _strip_comments_cstyle(text)
    result = PolyglotScanResult(filepath=path.as_posix(), language="go", adapter="Go Static Preview")
    code_joined = "\n".join(code_lines)
    has_sync_primitive = any(tok in code_joined for tok in ("sync.Mutex", "sync.RWMutex", "sync/atomic", "atomic.", "sync.Map"))

    pending_concurrency = False
    current_func = path.stem
    lock_lines: list[tuple[str, int]] = []
    func_has_unlock: dict[int, bool] = {}
    func_start = 0
    in_goroutine_depth = 0
    in_goroutine = False

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped_raw = raw_line.strip()
        m_inv = _SLASH_INVARIANT_RE.search(stripped_raw) or _BLOCK_INVARIANT_RE.search(stripped_raw)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="go",
                    adapter="Go Static Preview",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency=pending_concurrency,
                )
            )
            pending_concurrency = False
            continue
        if _SLASH_CONCURRENCY_RE.search(stripped_raw):
            pending_concurrency = True
            continue

        line = code_lines[idx - 1] if idx - 1 < len(code_lines) else ""
        if not line.strip():
            continue
        clean_line = _blank_string_literals(line)

        m_fn = _GO_FUNC_RE.match(line)
        if m_fn:
            current_func = m_fn.group(1)
            func_start = idx
            func_has_unlock[func_start] = False

        if ".Lock()" in clean_line:
            lock_lines.append((current_func, idx))
        if ".Unlock()" in clean_line:
            func_has_unlock[func_start] = True

        if "go func(" in clean_line:
            in_goroutine = True
            in_goroutine_depth = clean_line.count("{") - clean_line.count("}")
            if not has_sync_primitive:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="go",
                        adapter="Go Static Preview",
                        rule_id="AYENTRA-GO-002",
                        severity="high",
                        category="concurrency",
                        target=current_func,
                        lineno=idx,
                        message="Goroutine launched in file without sync.Mutex, sync.RWMutex, or atomic synchronization.",
                        suggested_fix="Guard shared state with sync.Mutex or channel ownership.",
                    )
                )
        elif in_goroutine:
            in_goroutine_depth += clean_line.count("{") - clean_line.count("}")
            if ".Add(" in clean_line and ("wg." in clean_line.lower() or "waitgroup" in code_joined.lower()):
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="go",
                        adapter="Go Static Preview",
                        rule_id="AYENTRA-GO-006",
                        severity="high",
                        category="concurrency",
                        target=current_func,
                        lineno=idx,
                        message="WaitGroup.Add() invoked inside goroutine body can race with main goroutine Wait().",
                        suggested_fix="Call wg.Add(1) before launching the go func() statement.",
                    )
                )
            if not has_sync_primitive and _GO_MAP_WRITE_RE.search(clean_line):
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="go",
                        adapter="Go Static Preview",
                        rule_id="AYENTRA-GO-005",
                        severity="critical",
                        category="concurrency",
                        target=current_func,
                        lineno=idx,
                        message="Concurrent map write inside goroutine causes fatal runtime concurrent map writes panic.",
                        suggested_fix="Protect map access with sync.RWMutex or switch to sync.Map.",
                    )
                )
            if in_goroutine_depth <= 0:
                in_goroutine = False

        if _GO_MONEY_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="go",
                    adapter="Go Static Preview",
                    rule_id="AYENTRA-GO-003",
                    severity="high",
                    category="financial-precision",
                    target=current_func,
                    lineno=idx,
                    message="Floating-point type used for financial amount or balance field.",
                    suggested_fix="Use integer minor units (int64 cents) or shopspring/decimal.",
                )
            )

        if _GO_SQL_CONCAT_RE.search(line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="go",
                    adapter="Go Static Preview",
                    rule_id="AYENTRA-GO-007",
                    severity="critical",
                    category="security",
                    target=current_func,
                    lineno=idx,
                    message="Dynamic string concatenation or fmt.Sprintf passed into SQL query execution.",
                    suggested_fix="Use parameterized SQL placeholders ($1, ?) instead of string formatting.",
                )
            )

        m_div = _GO_DIV_RE.search(clean_line)
        if m_div:
            denom = m_div.group(1)
            window = "\n".join(code_lines[max(0, idx - 5):idx])
            if f"{denom} == 0" not in window and f"{denom} != 0" not in window and f"{denom} <= 0" not in window:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="go",
                        adapter="Go Static Preview",
                        rule_id="AYENTRA-GO-004",
                        severity="medium",
                        category="division-safety",
                        target=current_func,
                        lineno=idx,
                        message=f"Division by '{denom}' without nearby non-zero check.",
                        suggested_fix=f"if {denom} == 0 {{ return errors.New(\"division by zero\") }}",
                    )
                )

    for fn_name, lock_line in lock_lines:
        nearest_start = max((s for s in func_has_unlock if s <= lock_line), default=0)
        if not func_has_unlock.get(nearest_start, False):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="go",
                    adapter="Go Static Preview",
                    rule_id="AYENTRA-GO-001",
                    severity="high",
                    category="concurrency",
                    target=fn_name,
                    lineno=lock_line,
                    message="Mutex .Lock() called without defer .Unlock() or matching .Unlock() in function scope.",
                    suggested_fix="Add `defer mu.Unlock()` immediately after acquiring lock.",
                )
            )

    return result


def _scan_typescript(path: Path, text: str) -> PolyglotScanResult:
    raw_lines = text.splitlines()
    code_lines = _strip_comments_cstyle(text)
    result = PolyglotScanResult(
        filepath=path.as_posix(),
        language="typescript",
        adapter="TypeScript Static Preview",
    )

    in_async_fn = False
    async_name = path.stem
    async_brace_depth = 0
    saw_await = False
    has_async_lock = any(tok in text for tok in ("_lock", "Mutex", "withLock", "Semaphore"))
    read_fields_before_await: set[str] = set()
    has_try_depth = 0
    fn_re = re.compile(
        r"\basync\s+(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\("
        r"|^\s*(?:(?:public|private|protected|readonly)\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*async\s*\("
    )

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped_raw = raw_line.strip()
        m_inv = _SLASH_INVARIANT_RE.search(stripped_raw) or _BLOCK_INVARIANT_RE.search(stripped_raw)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="typescript",
                    adapter="TypeScript Static Preview",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency="async" in stripped_raw or "concurrency" in stripped_raw,
                )
            )
            continue

        line = code_lines[idx - 1] if idx - 1 < len(code_lines) else ""
        if not line.strip():
            continue
        clean_line = _blank_string_literals(line)

        if re.search(r"\btry\s*\{", clean_line):
            has_try_depth += 1

        m_async = fn_re.search(clean_line)
        if m_async:
            in_async_fn = True
            async_name = m_async.group(1) or m_async.group(2) or path.stem
            async_brace_depth = clean_line.count("{") - clean_line.count("}")
            saw_await = False
            read_fields_before_await = set()
        elif in_async_fn:
            async_brace_depth += clean_line.count("{") - clean_line.count("}")
            if async_brace_depth <= 0:
                in_async_fn = False
                saw_await = False
                read_fields_before_await = set()

        if in_async_fn and not has_async_lock:
            if not saw_await:
                for rm in _TS_THIS_READ_RE.finditer(clean_line):
                    read_fields_before_await.add(rm.group(1))
                if re.search(r"\bawait\b", clean_line):
                    saw_await = True
            else:
                for wm in _TS_THIS_WRITE_RE.finditer(clean_line):
                    fld = wm.group(1)
                    if fld in read_fields_before_await:
                        result.findings.append(
                            PolyglotFinding(
                                filepath=path.as_posix(),
                                language="typescript",
                                adapter="TypeScript Static Preview",
                                rule_id="AYENTRA-TS-001",
                                severity="critical",
                                category="async-concurrency",
                                target=async_name,
                                lineno=idx,
                                message=f"Async TOCTOU race: 'this.{fld}' read before await and mutated after await without mutex/transaction.",
                                suggested_fix=f"Serialize check-and-update of 'this.{fld}' via an async lock queue or atomic transaction.",
                            )
                        )
                        read_fields_before_await.discard(fld)

        if _TS_MASS_ASSIGN_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="typescript",
                    adapter="TypeScript Static Preview",
                    rule_id="AYENTRA-TS-002",
                    severity="high",
                    category="security",
                    target=async_name if in_async_fn else path.stem,
                    lineno=idx,
                    message="Unfiltered object spread or Object.assign from request payload without explicit field allowlist.",
                    suggested_fix="Pick explicitly allowlisted keys before mutating state.",
                )
            )

        if _TS_PARSEFLOAT_RE.search(clean_line):
            window = "\n".join(code_lines[idx - 1:min(len(code_lines), idx + 4)])
            if "isFinite" not in window and "isNaN" not in window:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="typescript",
                        adapter="TypeScript Static Preview",
                        rule_id="AYENTRA-TS-003",
                        severity="medium",
                        category="input-validation",
                        target=async_name if in_async_fn else path.stem,
                        lineno=idx,
                        message="parseFloat/Number conversion without Number.isFinite() validation against NaN/Infinity.",
                        suggested_fix="Assert Number.isFinite(parsed) before committing numeric state.",
                    )
                )

        if _TS_JSON_PARSE_RE.search(clean_line) and has_try_depth == 0:
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="typescript",
                    adapter="TypeScript Static Preview",
                    rule_id="AYENTRA-TS-004",
                    severity="medium",
                    category="input-validation",
                    target=async_name if in_async_fn else path.stem,
                    lineno=idx,
                    message="JSON.parse() invoked outside a try/catch error handler.",
                    suggested_fix="Wrap JSON.parse() in try/catch and validate schema.",
                )
            )

        if "webhook" in path.stem.lower() or "webhook" in text.lower():
            if re.search(r"\bthis\.(?:balance|credits)\s*(?:\+=|=[^=])", clean_line) and "processedEventsSet" not in text and "idempotency" not in text.lower():
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="typescript",
                        adapter="TypeScript Static Preview",
                        rule_id="AYENTRA-TS-006",
                        severity="critical",
                        category="idempotency",
                        target=async_name if in_async_fn else path.stem,
                        lineno=idx,
                        message="Webhook handler mutates account state without deduplicating event idempotency key.",
                        suggested_fix="Record eventId in a processed idempotency store before crediting state.",
                    )
                )

        m_div = _TS_DIV_RE.search(clean_line)
        if m_div:
            denom = m_div.group(1)
            window = "\n".join(code_lines[max(0, idx - 4):idx])
            if f"{denom} === 0" not in window and f"{denom} == 0" not in window and f"{denom} <= 0" not in window and f"!{denom}" not in window:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="typescript",
                        adapter="TypeScript Static Preview",
                        rule_id="AYENTRA-TS-007",
                        severity="medium",
                        category="division-safety",
                        target=async_name if in_async_fn else path.stem,
                        lineno=idx,
                        message=f"Division by '{denom}' without nearby zero guard produces Infinity/NaN.",
                        suggested_fix=f"Guard `if (!Number.isFinite({denom}) || {denom} <= 0)` before dividing.",
                    )
                )

        if has_try_depth > 0 and "}" in clean_line and "catch" in "\n".join(code_lines[idx - 1:min(len(code_lines), idx + 2)]):
            has_try_depth = max(0, has_try_depth - 1)

    return result


def _scan_rust(path: Path, text: str) -> PolyglotScanResult:
    raw_lines = text.splitlines()
    code_lines = _strip_comments_cstyle(text)
    result = PolyglotScanResult(filepath=path.as_posix(), language="rust", adapter="Rust Structural Adapter")

    in_async = False
    current_fn = path.stem
    brace_depth = 0
    active_lock_var: str | None = None
    active_lock_line = 0

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped_raw = raw_line.strip()
        m_inv = _SLASH_INVARIANT_RE.search(stripped_raw) or _BLOCK_INVARIANT_RE.search(stripped_raw)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="rust",
                    adapter="Rust Structural Adapter",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency="concurrency" in stripped_raw or "async" in text,
                )
            )
            continue

        line = code_lines[idx - 1] if idx - 1 < len(code_lines) else ""
        if not line.strip():
            continue
        clean_line = _blank_string_literals(line)

        m_fn = _RS_FN_RE.search(clean_line)
        if m_fn:
            current_fn = m_fn.group(1)
            in_async = "async fn" in clean_line
            brace_depth = clean_line.count("{") - clean_line.count("}")
            active_lock_var = None
        else:
            brace_depth += clean_line.count("{") - clean_line.count("}")
            if brace_depth <= 0:
                in_async = False
                active_lock_var = None

        m_lock = _RS_LOCK_RE.search(clean_line)
        if m_lock:
            active_lock_var = m_lock.group(1)
            active_lock_line = idx

        if active_lock_var and (f"drop({active_lock_var})" in clean_line or "}" == clean_line.strip()):
            active_lock_var = None

        if in_async and active_lock_var and ".await" in clean_line:
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="rust",
                    adapter="Rust Structural Adapter",
                    rule_id="AYENTRA-RS-001",
                    severity="critical",
                    category="async-concurrency",
                    target=current_fn,
                    lineno=idx,
                    message=f"Synchronous lock guard '{active_lock_var}' acquired at line {active_lock_line} is held across an .await suspension point.",
                    suggested_fix="Drop MutexGuard inside a scoped block before .await or switch to tokio::sync::Mutex.",
                )
            )
            active_lock_var = None

        if re.search(r"\bunsafe\s*\{", clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="rust",
                    adapter="Rust Structural Adapter",
                    rule_id="AYENTRA-RS-002",
                    severity="high",
                    category="memory-safety",
                    target=current_fn,
                    lineno=idx,
                    message="Raw unsafe block bypasses Rust aliasing and lifetime guarantees.",
                    suggested_fix="Replace unsafe pointer manipulation with safe Slice/Atomic primitives.",
                )
            )

        if ".unwrap()" in clean_line and "test" not in current_fn.lower():
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="rust",
                    adapter="Rust Structural Adapter",
                    rule_id="AYENTRA-RS-003",
                    severity="high",
                    category="availability",
                    target=current_fn,
                    lineno=idx,
                    message="Unchecked .unwrap() in service path panics thread and poisons holding locks.",
                    suggested_fix="Propagate error safely with '?' or handle Err/None explicitly.",
                )
            )

        if _RS_MONEY_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="rust",
                    adapter="Rust Structural Adapter",
                    rule_id="AYENTRA-RS-004",
                    severity="high",
                    category="financial-precision",
                    target=current_fn,
                    lineno=idx,
                    message="Floating-point scalar f32/f64 used for financial balance or amount field.",
                    suggested_fix="Use i64/u64 integer minor units or rust_decimal::Decimal.",
                )
            )

        if _RS_SUB_RE.search(clean_line) and "checked_sub" not in clean_line and "saturating_sub" not in clean_line:
            window = "\n".join(code_lines[max(0, idx - 3):idx])
            has_cmp_guard = bool(re.search(r"(?:>=|(?<!-)>(?!=)|<=|<)\s*[A-Za-z0-9_]", window))
            if not has_cmp_guard:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="rust",
                        adapter="Rust Structural Adapter",
                        rule_id="AYENTRA-RS-005",
                        severity="high",
                        category="integer-underflow",
                        target=current_fn,
                        lineno=idx,
                        message="Unchecked balance/inventory subtraction can underflow or panic on negative delta.",
                        suggested_fix="Use `.checked_sub(amount).ok_or(...)?` before committing balance.",
                    )
                )

        if "borrow_mut()" in clean_line:
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="rust",
                    adapter="Rust Structural Adapter",
                    rule_id="AYENTRA-RS-007",
                    severity="medium",
                    category="runtime-borrow",
                    target=current_fn,
                    lineno=idx,
                    message="RefCell::borrow_mut() panics at runtime if reentrantly aliased.",
                    suggested_fix="Use try_borrow_mut() or structural state ownership.",
                )
            )

        m_div = _RS_DIV_RE.search(clean_line)
        if m_div:
            denom = m_div.group(1)
            window = "\n".join(code_lines[max(0, idx - 4):idx])
            if f"{denom} == 0" not in window and f"{denom} != 0" not in window and "checked_div" not in clean_line:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="rust",
                        adapter="Rust Structural Adapter",
                        rule_id="AYENTRA-RS-006",
                        severity="medium",
                        category="division-safety",
                        target=current_fn,
                        lineno=idx,
                        message=f"Unchecked division by '{denom}' without zero guard.",
                        suggested_fix=f"Use `{denom} == 0` guard or `.checked_div({denom})`.",
                    )
                )

    return result


def _scan_jvm(path: Path, text: str) -> PolyglotScanResult:
    raw_lines = text.splitlines()
    code_lines = _strip_comments_cstyle(text)
    result = PolyglotScanResult(filepath=path.as_posix(), language="jvm", adapter="JVM Structural Adapter")
    current_method = path.stem
    has_sync = any(k in text for k in ("synchronized", "ReentrantLock", "AtomicLong", "AtomicInteger", "Mutex"))

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped_raw = raw_line.strip()
        m_inv = _SLASH_INVARIANT_RE.search(stripped_raw) or _BLOCK_INVARIANT_RE.search(stripped_raw)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="jvm",
                    adapter="JVM Structural Adapter",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency="concurrency" in stripped_raw,
                )
            )
            continue

        line = code_lines[idx - 1] if idx - 1 < len(code_lines) else ""
        if not line.strip():
            continue
        clean_line = _blank_string_literals(line)

        m_fn = _JVM_METHOD_RE.search(clean_line)
        if m_fn:
            current_method = m_fn.group(1) or m_fn.group(2) or current_method

        if not has_sync and re.search(r"\b(?:this\.)?(?:balance|available|reserved|stock)\s*(?:\+=|-=|=\s*(?:this\.)?(?:balance|available|stock)\s*[-+])", clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="jvm",
                    adapter="JVM Structural Adapter",
                    rule_id="AYENTRA-JVM-001",
                    severity="critical",
                    category="concurrency",
                    target=current_method,
                    lineno=idx,
                    message="Shared mutable balance/inventory state mutated without synchronized, Lock, or Atomic synchronization.",
                    suggested_fix="Guard critical check-then-act section with synchronized/ReentrantLock or Atomic*.",
                )
            )

        if _JVM_MONEY_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="jvm",
                    adapter="JVM Structural Adapter",
                    rule_id="AYENTRA-JVM-002",
                    severity="high",
                    category="financial-precision",
                    target=current_method,
                    lineno=idx,
                    message="Floating-point double/float used for monetary balance or amount.",
                    suggested_fix="Use java.math.BigDecimal or long minor currency units.",
                )
            )

        if ".lock()" in clean_line and "try" not in "\n".join(code_lines[idx:min(len(code_lines), idx + 4)]):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="jvm",
                    adapter="JVM Structural Adapter",
                    rule_id="AYENTRA-JVM-003",
                    severity="high",
                    category="concurrency",
                    target=current_method,
                    lineno=idx,
                    message="Lock.lock() not immediately paired with try { ... } finally { lock.unlock(); }.",
                    suggested_fix="Acquire lock right before try block and call unlock() in finally.",
                )
            )

        if "containsKey(" in clean_line and ".put(" in "\n".join(code_lines[idx - 1:min(len(code_lines), idx + 4)]):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="jvm",
                    adapter="JVM Structural Adapter",
                    rule_id="AYENTRA-JVM-004",
                    severity="high",
                    category="concurrency",
                    target=current_method,
                    lineno=idx,
                    message="Non-atomic Map containsKey-then-put check-then-act race.",
                    suggested_fix="Replace with atomic putIfAbsent() or computeIfAbsent().",
                )
            )

        if _JVM_SQL_RE.search(line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="jvm",
                    adapter="JVM Structural Adapter",
                    rule_id="AYENTRA-JVM-005",
                    severity="critical",
                    category="security",
                    target=current_method,
                    lineno=idx,
                    message="String concatenation in JDBC SQL query execution exposes SQL injection.",
                    suggested_fix="Switch to PreparedStatement with bind parameters.",
                )
            )

        m_div = _JVM_DIV_RE.search(clean_line)
        if m_div:
            denom = m_div.group(1)
            window = "\n".join(code_lines[max(0, idx - 4):idx])
            if f"{denom} == 0" not in window and f"{denom} != 0" not in window and f"{denom} <= 0" not in window:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="jvm",
                        adapter="JVM Structural Adapter",
                        rule_id="AYENTRA-JVM-006",
                        severity="medium",
                        category="division-safety",
                        target=current_method,
                        lineno=idx,
                        message=f"Division by '{denom}' without nearby zero guard.",
                        suggested_fix=f"if ({denom} <= 0) throw new IllegalArgumentException(\"invalid divisor\");",
                    )
                )

    return result


def _scan_cpp(path: Path, text: str) -> PolyglotScanResult:
    raw_lines = text.splitlines()
    code_lines = _strip_comments_cstyle(text)
    result = PolyglotScanResult(filepath=path.as_posix(), language="cpp", adapter="C/C++ Structural Adapter")
    current_fn = path.stem
    has_raii = any(k in text for k in ("std::lock_guard", "std::unique_lock", "std::scoped_lock", "std::atomic"))

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped_raw = raw_line.strip()
        m_inv = _SLASH_INVARIANT_RE.search(stripped_raw) or _BLOCK_INVARIANT_RE.search(stripped_raw)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="cpp",
                    adapter="C/C++ Structural Adapter",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency="concurrency" in stripped_raw,
                )
            )
            continue

        line = code_lines[idx - 1] if idx - 1 < len(code_lines) else ""
        if not line.strip():
            continue
        clean_line = _blank_string_literals(line)

        m_fn = _CPP_FN_RE.match(clean_line)
        if m_fn:
            current_fn = m_fn.group(1)

        if ".lock()" in clean_line and ".unlock()" not in "\n".join(code_lines[idx - 1:]):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="cpp",
                    adapter="C/C++ Structural Adapter",
                    rule_id="AYENTRA-CPP-001",
                    severity="critical",
                    category="concurrency",
                    target=current_fn,
                    lineno=idx,
                    message="Manual mutex .lock() without .unlock() or RAII std::lock_guard leaks lock on early return or throw.",
                    suggested_fix="Replace manual lock/unlock with std::lock_guard<std::mutex>.",
                )
            )

        if "pthread_mutex_lock" in clean_line and "pthread_mutex_unlock" not in "\n".join(code_lines[idx - 1:]):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="cpp",
                    adapter="C/C++ Structural Adapter",
                    rule_id="AYENTRA-CPP-002",
                    severity="critical",
                    category="concurrency",
                    target=current_fn,
                    lineno=idx,
                    message="pthread_mutex_lock without matching pthread_mutex_unlock risks deadlock.",
                    suggested_fix="Ensure pthread_mutex_unlock executes on every exit path or use RAII wrapper.",
                )
            )

        if _CPP_MONEY_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="cpp",
                    adapter="C/C++ Structural Adapter",
                    rule_id="AYENTRA-CPP-003",
                    severity="high",
                    category="financial-precision",
                    target=current_fn,
                    lineno=idx,
                    message="Floating-point type used for currency/balance variable.",
                    suggested_fix="Represent monetary amounts as int64_t integer cents.",
                )
            )

        if _CPP_UNSAFE_MEM_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="cpp",
                    adapter="C/C++ Structural Adapter",
                    rule_id="AYENTRA-CPP-004",
                    severity="critical",
                    category="memory-safety",
                    target=current_fn,
                    lineno=idx,
                    message="Unbounded C string API (strcpy/strcat/sprintf/gets) creates buffer overflow vulnerability.",
                    suggested_fix="Use bounded snprintf/strlcpy or std::string.",
                )
            )

        if "std::thread" in clean_line and "[&]" in clean_line and not has_raii:
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="cpp",
                    adapter="C/C++ Structural Adapter",
                    rule_id="AYENTRA-CPP-005",
                    severity="critical",
                    category="concurrency",
                    target=current_fn,
                    lineno=idx,
                    message="std::thread captures local state by reference [&] without mutex or std::atomic protection.",
                    suggested_fix="Synchronize shared captured state using std::mutex + std::lock_guard or std::atomic.",
                )
            )

        m_div = _CPP_DIV_RE.search(clean_line)
        if m_div:
            denom = m_div.group(1)
            window = "\n".join(code_lines[max(0, idx - 4):idx])
            if f"{denom} == 0" not in window and f"{denom} != 0" not in window and f"{denom} <= 0" not in window:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="cpp",
                        adapter="C/C++ Structural Adapter",
                        rule_id="AYENTRA-CPP-006",
                        severity="medium",
                        category="division-safety",
                        target=current_fn,
                        lineno=idx,
                        message=f"Unchecked division by '{denom}' can trigger SIGFPE or undefined behavior.",
                        suggested_fix=f"if ({denom} == 0) return false;",
                    )
                )

    return result


def _scan_csharp(path: Path, text: str) -> PolyglotScanResult:
    raw_lines = text.splitlines()
    code_lines = _strip_comments_cstyle(text)
    result = PolyglotScanResult(filepath=path.as_posix(), language="csharp", adapter="C#/.NET Structural Adapter")
    current_fn = path.stem

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped_raw = raw_line.strip()
        m_inv = _SLASH_INVARIANT_RE.search(stripped_raw) or _BLOCK_INVARIANT_RE.search(stripped_raw)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="csharp",
                    adapter="C#/.NET Structural Adapter",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency="concurrency" in stripped_raw,
                )
            )
            continue

        line = code_lines[idx - 1] if idx - 1 < len(code_lines) else ""
        if not line.strip():
            continue
        clean_line = _blank_string_literals(line)

        m_fn = _CS_METHOD_RE.search(clean_line)
        if m_fn:
            current_fn = m_fn.group(1)

        if "async void " in clean_line:
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="csharp",
                    adapter="C#/.NET Structural Adapter",
                    rule_id="AYENTRA-CS-001",
                    severity="high",
                    category="async-concurrency",
                    target=current_fn,
                    lineno=idx,
                    message="async void method cannot be awaited and crashes the process on unhandled exceptions.",
                    suggested_fix="Return async Task instead of async void.",
                )
            )

        if _CS_MONEY_RE.search(clean_line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="csharp",
                    adapter="C#/.NET Structural Adapter",
                    rule_id="AYENTRA-CS-002",
                    severity="high",
                    category="financial-precision",
                    target=current_fn,
                    lineno=idx,
                    message="Floating-point float/double used for monetary field instead of C# decimal.",
                    suggested_fix="Change type to decimal for exact base-10 arithmetic.",
                )
            )

        if ("WaitAsync(" in clean_line or ".Wait(" in clean_line) and "finally" not in "\n".join(code_lines[idx:min(len(code_lines), idx + 15)]):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="csharp",
                    adapter="C#/.NET Structural Adapter",
                    rule_id="AYENTRA-CS-003",
                    severity="high",
                    category="concurrency",
                    target=current_fn,
                    lineno=idx,
                    message="SemaphoreSlim wait called without try { ... } finally { Release(); }.",
                    suggested_fix="Wrap SemaphoreSlim critical section in try/finally calling Release().",
                )
            )

        m_div = _CS_DIV_RE.search(clean_line)
        if m_div:
            denom = m_div.group(1)
            window = "\n".join(code_lines[max(0, idx - 4):idx])
            if f"{denom} == 0" not in window and f"{denom} <= 0" not in window:
                result.findings.append(
                    PolyglotFinding(
                        filepath=path.as_posix(),
                        language="csharp",
                        adapter="C#/.NET Structural Adapter",
                        rule_id="AYENTRA-CS-005",
                        severity="medium",
                        category="division-safety",
                        target=current_fn,
                        lineno=idx,
                        message=f"Division by '{denom}' without nearby zero guard.",
                        suggested_fix=f"if ({denom} <= 0) throw new ArgumentOutOfRangeException(nameof({denom}));",
                    )
                )

    return result


def _scan_web_scripting(path: Path, text: str) -> PolyglotScanResult:
    lines = text.splitlines()
    result = PolyglotScanResult(filepath=path.as_posix(), language="web", adapter="Ruby/PHP Structural Adapter")
    current_fn = path.stem
    has_tx_lock = any(k in text for k in ("transaction", "with_lock", "lock!", "beginTransaction", "FOR UPDATE"))

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        m_inv = _HASH_INVARIANT_RE.search(stripped) or _SLASH_INVARIANT_RE.search(stripped)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="web",
                    adapter="Ruby/PHP Structural Adapter",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency=bool(_HASH_CONCURRENCY_RE.search(stripped) or _SLASH_CONCURRENCY_RE.search(stripped)),
                )
            )
            continue

        if stripped.startswith("#") or stripped.startswith("//"):
            continue

        m_def = _WEB_DEF_RE.match(line)
        if m_def:
            current_fn = m_def.group(1)

        if any(tok in line for tok in (".to_f", "(float)", "floatval(")) and any(k in line.lower() for k in ("balance", "amount", "price", "fee")):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="web",
                    adapter="Ruby/PHP Structural Adapter",
                    rule_id="AYENTRA-WEB-001",
                    severity="high",
                    category="financial-precision",
                    target=current_fn,
                    lineno=idx,
                    message="Float conversion on monetary value introduces rounding drift.",
                    suggested_fix="Use integer cents or BigDecimal/BCMath fixed precision.",
                )
            )

        if any(k in line for k in ("@balance -=", "$balance -=", "uses_count +=", "credits -=")) and not has_tx_lock:
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="web",
                    adapter="Ruby/PHP Structural Adapter",
                    rule_id="AYENTRA-WEB-002",
                    severity="critical",
                    category="concurrency",
                    target=current_fn,
                    lineno=idx,
                    message="Shared balance/coupon counter updated outside an explicit database transaction or pessimistic lock.",
                    suggested_fix="Wrap state mutation in ActiveRecord transaction/with_lock or PDO beginTransaction + FOR UPDATE.",
                )
            )

        if ("JSON.parse(" in line or "json_decode(" in line) and "JSON_THROW_ON_ERROR" not in line and "rescue" not in "\n".join(lines[idx - 1:min(len(lines), idx + 4)]):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="web",
                    adapter="Ruby/PHP Structural Adapter",
                    rule_id="AYENTRA-WEB-003",
                    severity="medium",
                    category="input-validation",
                    target=current_fn,
                    lineno=idx,
                    message="JSON parse without error handling or JSON_THROW_ON_ERROR check.",
                    suggested_fix="Rescue JSON::ParserError or pass JSON_THROW_ON_ERROR.",
                )
            )

        if _WEB_SQL_RE.search(line):
            result.findings.append(
                PolyglotFinding(
                    filepath=path.as_posix(),
                    language="web",
                    adapter="Ruby/PHP Structural Adapter",
                    rule_id="AYENTRA-WEB-004",
                    severity="critical",
                    category="security",
                    target=current_fn,
                    lineno=idx,
                    message="Interpolated variable inside SQL query risks SQL injection.",
                    suggested_fix="Use parameterized SQL placeholders.",
                )
            )

    return result


def scan_polyglot_file(filepath: str | Path) -> PolyglotScanResult:
    path = Path(filepath).resolve()
    text = path.read_text(encoding="utf-8", errors="replace")
    lang, _ = _adapter_for_suffix(path.suffix)
    if lang == "go":
        return _scan_go(path, text)
    if lang == "typescript":
        return _scan_typescript(path, text)
    if lang == "rust":
        return _scan_rust(path, text)
    if lang == "jvm":
        return _scan_jvm(path, text)
    if lang == "cpp":
        return _scan_cpp(path, text)
    if lang == "csharp":
        return _scan_csharp(path, text)
    return _scan_web_scripting(path, text)


def scan_polyglot_path(target: str | Path) -> list[PolyglotScanResult]:
    path = Path(target).resolve()
    if path.is_file():
        return [scan_polyglot_file(path)] if is_polyglot_file(path) else []
    if not path.is_dir():
        return []
    files: list[Path] = []
    for p in sorted(path.rglob("*")):
        if not p.is_file() or not is_polyglot_file(p):
            continue
        if any(part in _SKIP_DIRS for part in p.parts):
            continue
        files.append(p)
    return [scan_polyglot_file(f) for f in files]
