"""Project configuration discovery and domain DSL helpers for Ayentra."""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from ayentra.contracts import invariant


@dataclass(frozen=True)
class AyentraConfig:
    target: str | None = None
    seed: int = 42
    max_examples: int = 120
    baseline: str | None = None
    junit: str | None = None
    sarif_output: str | None = None
    exclude: list[str] = field(default_factory=list)
    check_concurrency: bool = False
    sandbox_timeout: int = 30
    fail_on_violation: bool = True
    deterministic_receipt: bool = True
    config_path: str | None = None


@invariant(
    "result is None or (len(result) == 2 and result[0] <= result[1])",
    description="Parsed numeric range bounds must satisfy low <= high when present",
    check_determinism=True,
)
def parse_numeric_range_dsl(spec: str) -> tuple[float, float] | None:
    """Parse 'int:low..high' or 'float:low..high' into (low, high) floats."""
    if not isinstance(spec, str) or ":" not in spec or ".." not in spec:
        return None
    kind, rest = spec.split(":", 1)
    kind_clean = kind.strip().lower()
    if kind_clean not in {"int", "float", "decimal"}:
        return None
    parts = rest.split("..", 1)
    if len(parts) != 2:
        return None
    try:
        low = float(parts[0].strip())
        high = float(parts[1].strip())
    except ValueError:
        return None
    if not (math.isfinite(low) and math.isfinite(high)) or low > high:
        return None
    return (low, high)


def parse_domain_spec(spec: Any) -> dict[str, Any]:
    """Normalize a @domain or TOML domain entry into a structured descriptor."""
    if isinstance(spec, str):
        stripped = spec.strip()
        if stripped == "telemetry_kv":
            return {"kind": "telemetry_kv"}
        if ":" in stripped and ".." in stripped:
            kind, rest = stripped.split(":", 1)
            kind_l = kind.strip().lower()
            lo_s, hi_s = rest.split("..", 1)
            lo_s, hi_s = lo_s.strip(), hi_s.strip()
            if kind_l == "int":
                try:
                    lo_i, hi_i = int(lo_s), int(hi_s)
                except ValueError:
                    return {"kind": "raw", "value": spec}
                if lo_i <= hi_i:
                    return {"kind": "int_range", "min": lo_i, "max": hi_i}
            elif kind_l == "float":
                try:
                    lo_f, hi_f = float(lo_s), float(hi_s)
                except ValueError:
                    return {"kind": "raw", "value": spec}
                if math.isfinite(lo_f) and math.isfinite(hi_f) and lo_f <= hi_f:
                    return {"kind": "float_range", "min": lo_f, "max": hi_f}
            elif kind_l == "decimal":
                try:
                    lo_d, hi_d = Decimal(lo_s), Decimal(hi_s)
                except Exception:
                    return {"kind": "raw", "value": spec}
                if lo_d.is_finite() and hi_d.is_finite() and lo_d <= hi_d:
                    return {"kind": "decimal_range", "min": lo_d, "max": hi_d}
            elif kind_l == "str":
                try:
                    lo_n, hi_n = max(0, int(lo_s)), max(0, int(hi_s))
                except ValueError:
                    return {"kind": "raw", "value": spec}
                if lo_n <= hi_n:
                    return {"kind": "str_length", "min": lo_n, "max": hi_n}
        return {"kind": "raw", "value": spec}

    if isinstance(spec, dict):
        if "values" in spec and isinstance(spec["values"], (list, tuple, set)):
            return {"kind": "choices", "values": list(spec["values"])}
        if "min" in spec and "max" in spec:
            lo, hi = spec["min"], spec["max"]
            if isinstance(lo, Decimal) or isinstance(hi, Decimal):
                lo_d, hi_d = Decimal(str(lo)), Decimal(str(hi))
                if lo_d <= hi_d:
                    return {"kind": "decimal_range", "min": lo_d, "max": hi_d}
            elif isinstance(lo, int) and isinstance(hi, int) and not isinstance(lo, bool) and not isinstance(hi, bool):
                if lo <= hi:
                    return {"kind": "int_range", "min": lo, "max": hi}
            elif isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                lo_f, hi_f = float(lo), float(hi)
                if math.isfinite(lo_f) and math.isfinite(hi_f) and lo_f <= hi_f:
                    return {"kind": "float_range", "min": lo_f, "max": hi_f}

    if isinstance(spec, (tuple, list, set)):
        seq = list(spec)
        if len(seq) == 2 and all(
            isinstance(x, (int, float, Decimal)) and not isinstance(x, bool) for x in seq
        ):
            lo, hi = seq[0], seq[1]
            if isinstance(lo, Decimal) or isinstance(hi, Decimal):
                lo_d, hi_d = Decimal(str(lo)), Decimal(str(hi))
                if lo_d <= hi_d:
                    return {"kind": "decimal_range", "min": lo_d, "max": hi_d}
            elif isinstance(lo, int) and isinstance(hi, int):
                if lo <= hi:
                    return {"kind": "int_range", "min": lo, "max": hi}
            else:
                lo_f, hi_f = float(lo), float(hi)
                if math.isfinite(lo_f) and math.isfinite(hi_f) and lo_f <= hi_f:
                    return {"kind": "float_range", "min": lo_f, "max": hi_f}
        if seq:
            return {"kind": "choices", "values": seq}

    return {"kind": "raw", "value": spec}


def _extract_toml_section(path: Path) -> dict[str, Any]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    if path.name == "pyproject.toml":
        tool_sec = data.get("tool", {})
        if isinstance(tool_sec, dict) and isinstance(tool_sec.get("ayentra"), dict):
            return dict(tool_sec["ayentra"])
        return {}
    merged: dict[str, Any] = {}
    proj_sec = data.get("project", {})
    if isinstance(proj_sec, dict):
        merged.update(proj_sec)
    gate_sec = data.get("gate", {})
    if isinstance(gate_sec, dict):
        merged.update(gate_sec)
    for k in (
        "target",
        "seed",
        "max_examples",
        "baseline",
        "junit",
        "sarif_output",
        "exclude",
        "check_concurrency",
        "sandbox_timeout",
        "fail_on_violation",
        "deterministic_receipt",
    ):
        if k in data:
            merged[k] = data[k]
    return merged


def load_project_config(start_path: str | Path | None = None) -> AyentraConfig:
    """Load Ayentra configuration from ayentra.toml and pyproject.toml [tool.ayentra]."""
    base = Path(start_path).resolve() if start_path is not None else Path.cwd().resolve()
    if base.is_file():
        base = base.parent

    pyproject_file: Path | None = None
    ayentra_file: Path | None = None
    for parent in [base, *base.parents]:
        if ayentra_file is None and (parent / "ayentra.toml").is_file():
            ayentra_file = parent / "ayentra.toml"
        if pyproject_file is None and (parent / "pyproject.toml").is_file():
            pyproject_file = parent / "pyproject.toml"
        if ayentra_file is not None and pyproject_file is not None:
            break

    merged: dict[str, Any] = {}
    chosen_path: str | None = None
    if pyproject_file is not None:
        sec = _extract_toml_section(pyproject_file)
        if sec:
            merged.update(sec)
            chosen_path = pyproject_file.as_posix()
    if ayentra_file is not None:
        sec = _extract_toml_section(ayentra_file)
        if sec:
            merged.update(sec)
            chosen_path = ayentra_file.as_posix()

    if not merged:
        return AyentraConfig()

    raw_exclude = merged.get("exclude", [])
    exclude_list = [str(item) for item in raw_exclude] if isinstance(raw_exclude, (list, tuple)) else []

    def _opt_str(val: Any) -> str | None:
        if isinstance(val, str) and val.strip():
            return val.strip()
        return None

    def _int_val(val: Any, default: int) -> int:
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    return AyentraConfig(
        target=_opt_str(merged.get("target")),
        seed=_int_val(merged.get("seed"), 42),
        max_examples=max(1, _int_val(merged.get("max_examples"), 120)),
        baseline=_opt_str(merged.get("baseline")),
        junit=_opt_str(merged.get("junit")),
        sarif_output=_opt_str(merged.get("sarif_output")),
        exclude=exclude_list,
        check_concurrency=bool(merged.get("check_concurrency", False)),
        sandbox_timeout=max(1, _int_val(merged.get("sandbox_timeout"), 30)),
        fail_on_violation=bool(merged.get("fail_on_violation", True)),
        deterministic_receipt=bool(merged.get("deterministic_receipt", True)),
        config_path=chosen_path,
    )
