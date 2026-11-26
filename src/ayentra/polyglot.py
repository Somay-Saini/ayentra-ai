"""Static invariant and concurrency-risk preview adapters for Go and TypeScript/Node."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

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
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".hypothesis",
    ".tox",
}

_GO_EXTENSIONS = {".go"}
_TS_EXTENSIONS = {".ts", ".tsx", ".js", ".mjs", ".cjs"}
POLYGLOT_EXTENSIONS = _GO_EXTENSIONS | _TS_EXTENSIONS

_GO_INVARIANT_RE = re.compile(r"//\s*ayentra:invariant\((.+)\)\s*$")
_GO_CONCURRENCY_RE = re.compile(r"//\s*ayentra:concurrency\b")
_TS_INVARIANT_LINE_RE = re.compile(r"//\s*ayentra:invariant\((.+)\)\s*$")
_TS_INVARIANT_BLOCK_RE = re.compile(r"/\*\s*ayentra:invariant\((.+?)\)\s*\*/")

_GO_MONEY_RE = re.compile(r"\b(balance|amount|price|fee|total|usd|revenue|cost)\b[^\n]*\bfloat(?:32|64)\b|\bfloat(?:32|64)\b[^\n]*\b(balance|amount|price|fee|total|usd|revenue|cost)\b", re.IGNORECASE)
_GO_DIV_RE = re.compile(r"(?<![/\*])/\s*([A-Za-z_][A-Za-z0-9_.]*)(?!\*)")
_GO_FUNC_RE = re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(")

_TS_THIS_READ_RE = re.compile(r"\bthis\.([A-Za-z_][A-Za-z0-9_]*)")
_TS_THIS_WRITE_RE = re.compile(r"\bthis\.([A-Za-z_][A-Za-z0-9_]*)\s*(?:\+=|-=|\*=|/=|=[^=])")
_TS_MASS_ASSIGN_RE = re.compile(r"Object\.assign\([^,]+,\s*(?:req\.body|payload|input|updates)\b|\.\.\.(?:req\.body|payload|input|updates)\b")
_TS_PARSEFLOAT_RE = re.compile(r"\b(?:parseFloat|Number)\s*\(")
_TS_JSON_PARSE_RE = re.compile(r"\bJSON\.parse\s*\(")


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


def is_polyglot_file(path: Path) -> bool:
    return path.suffix.lower() in POLYGLOT_EXTENSIONS


def _adapter_for_suffix(suffix: str) -> tuple[str, str]:
    ext = suffix.lower()
    if ext in _GO_EXTENSIONS:
        return "go", "Go Static Preview"
    return "typescript", "TypeScript Static Preview"


def _scan_go(path: Path, text: str) -> PolyglotScanResult:
    lines = text.splitlines()
    result = PolyglotScanResult(filepath=path.as_posix(), language="go", adapter="Go Static Preview")
    has_sync_primitive = any(tok in text for tok in ("sync.Mutex", "sync.RWMutex", "sync/atomic", "atomic."))

    pending_concurrency = False
    current_func = path.stem
    lock_lines: list[tuple[str, int, str]] = []
    func_has_unlock: dict[int, bool] = {}
    func_start = 0

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        m_inv = _GO_INVARIANT_RE.search(stripped)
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
        if _GO_CONCURRENCY_RE.search(stripped):
            pending_concurrency = True
            continue

        m_fn = _GO_FUNC_RE.match(line)
        if m_fn:
            current_func = m_fn.group(1)
            func_start = idx
            func_has_unlock[func_start] = False

        if stripped.startswith("//"):
            continue

        if ".Lock()" in line:
            lock_lines.append((current_func, idx, line.strip()))
        if ".Unlock()" in line:
            func_has_unlock[func_start] = True

        if "go func(" in line and not has_sync_primitive:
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

        if _GO_MONEY_RE.search(line):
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

        m_div = _GO_DIV_RE.search(line)
        if m_div and "://" not in line:
            denom = m_div.group(1)
            window = "\n".join(lines[max(0, idx - 5):idx])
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

    for fn_name, lock_line, _raw in lock_lines:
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
    lines = text.splitlines()
    result = PolyglotScanResult(
        filepath=path.as_posix(),
        language="typescript",
        adapter="TypeScript Static Preview",
    )

    in_async_fn = False
    async_name = path.stem
    async_brace_depth = 0
    saw_await = False
    read_fields_before_await: set[str] = set()
    has_try_depth = 0
    fn_re = re.compile(r"\basync\s+(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(")

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()

        m_inv = _TS_INVARIANT_LINE_RE.search(stripped) or _TS_INVARIANT_BLOCK_RE.search(stripped)
        if m_inv:
            result.contracts.append(
                PolyglotContract(
                    filepath=path.as_posix(),
                    language="typescript",
                    adapter="TypeScript Static Preview",
                    expression=m_inv.group(1).strip(),
                    lineno=idx,
                    check_concurrency="async" in stripped or "concurrency" in stripped,
                )
            )
            continue

        if stripped.startswith("//"):
            continue

        if re.search(r"\btry\s*\{", line):
            has_try_depth += 1

        m_async = fn_re.search(line)
        if m_async:
            in_async_fn = True
            async_name = m_async.group(1)
            async_brace_depth = line.count("{") - line.count("}")
            saw_await = False
            read_fields_before_await = set()
        elif in_async_fn:
            async_brace_depth += line.count("{") - line.count("}")
            if async_brace_depth <= 0:
                in_async_fn = False
                saw_await = False
                read_fields_before_await = set()

        if in_async_fn:
            if not saw_await:
                for rm in _TS_THIS_READ_RE.finditer(line):
                    read_fields_before_await.add(rm.group(1))
                if re.search(r"\bawait\b", line):
                    saw_await = True
            else:
                for wm in _TS_THIS_WRITE_RE.finditer(line):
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
                                suggested_fix=f"Wrap check-and-update of 'this.{fld}' in an async mutex or atomic DB transaction.",
                            )
                        )
                        read_fields_before_await.discard(fld)

        if _TS_MASS_ASSIGN_RE.search(line):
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

        if _TS_PARSEFLOAT_RE.search(line):
            window = "\n".join(lines[idx - 1:min(len(lines), idx + 4)])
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

        if _TS_JSON_PARSE_RE.search(line) and has_try_depth == 0:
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

        if has_try_depth > 0 and "}" in line and "catch" in "\n".join(lines[idx - 1:min(len(lines), idx + 2)]):
            has_try_depth = max(0, has_try_depth - 1)

    return result


def scan_polyglot_file(filepath: str | Path) -> PolyglotScanResult:
    path = Path(filepath).resolve()
    text = path.read_text(encoding="utf-8", errors="replace")
    lang, _ = _adapter_for_suffix(path.suffix)
    if lang == "go":
        return _scan_go(path, text)
    return _scan_typescript(path, text)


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
