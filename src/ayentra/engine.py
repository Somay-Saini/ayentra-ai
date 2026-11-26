from __future__ import annotations

import ast
import asyncio
from collections.abc import Iterable, Mapping, MutableMapping, MutableSequence, MutableSet, Sequence, Set as AbstractSet
import copy
import dataclasses
import decimal
import enum
from datetime import date, datetime, timedelta
from decimal import Decimal
import importlib.util
import inspect
import math
import sys
import time
import types
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Callable, Final, Literal, Optional, Union, get_args, get_origin, is_typeddict

from hypothesis import HealthCheck, Phase, assume, given, seed, settings, strategies as st
from hypothesis.errors import Unsatisfiable

from ayentra.ast_analyzer import ASTAnalysisResult, analyze_source
from ayentra.concurrency import InterleavingViolation, explore_async_interleavings, explore_interleavings
from ayentra.config import parse_domain_spec
from ayentra.contracts import (
    InvariantSpec,
    SecurityPrincipal,
    StateSnapshot,
    TransactionPolicy,
    TransitionSpec,
    load_toml_invariants,
    load_toml_transitions,
)


@dataclass
class InvariantViolation:
    invariant: InvariantSpec | TransitionSpec
    verification_method: str
    failing_target: str
    counterexample: dict[str, Any]
    trace_steps: list[str]
    expected_state_desc: str
    actual_state: dict[str, Any]
    seed: int
    cases_evaluated: int
    domain_bounds: dict[str, str]


@dataclass
class EngineCheckResult:
    filepath: str
    invariants_checked: list[InvariantSpec]
    violations: list[InvariantViolation]
    ast_analysis: ASTAnalysisResult
    total_cases_evaluated: int
    seed: int
    duration_ms: float
    domain_summary: dict[str, dict[str, str]] = field(default_factory=dict)
    transitions_checked: list[TransitionSpec] = field(default_factory=list)


def _implies(p: Any, q: Any) -> bool:
    return (not bool(p)) or bool(q)


def _is_sorted(seq: Any) -> bool:
    items = list(seq)
    return all(a <= b for a, b in zip(items, items[1:]))


def _no_duplicates(seq: Any) -> bool:
    items = list(seq)
    try:
        return len(set(items)) == len(items)
    except TypeError:
        seen: list[Any] = []
        for item in items:
            if item in seen:
                return False
            seen.append(item)
        return True


def _is_finite(val: Any) -> bool:
    if isinstance(val, bool):
        return True
    if isinstance(val, int):
        return True
    if isinstance(val, float):
        return math.isfinite(val)
    if isinstance(val, Decimal):
        return val.is_finite()
    return False


_SAFE_BUILTINS = {
    "len": len,
    "all": all,
    "any": any,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "round": round,
    "enumerate": enumerate,
    "zip": zip,
    "reversed": reversed,
    "range": range,
    "isinstance": isinstance,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "set": set,
    "frozenset": frozenset,
    "list": list,
    "dict": dict,
    "tuple": tuple,
    "sorted": sorted,
    "ord": ord,
    "chr": chr,
    "Decimal": Decimal,
    "date": date,
    "datetime": datetime,
    "timedelta": timedelta,
    "implies": _implies,
    "is_sorted": _is_sorted,
    "no_duplicates": _no_duplicates,
    "is_finite": _is_finite,
}


_SAFE_CALL_MODULES = {"math", "decimal", "Decimal", "date", "datetime", "timedelta"}
_SAFE_METHOD_NAMES = {
    "strip", "lstrip", "rstrip", "lower", "upper", "keys", "values", "items",
    "get", "startswith", "endswith", "split", "count", "replace", "join",
    "find", "rfind", "index", "isalnum", "isalpha", "isdigit", "isnumeric",
    "isdecimal", "isspace", "isoformat", "total_seconds", "timestamp",
    "is_finite", "is_nan", "is_infinite", "quantize", "normalize",
    "issubset", "issuperset", "isdisjoint", "union", "intersection", "difference",
}


def _eval_expr(expr: str, context: dict[str, Any]) -> bool:
    parsed = ast.parse(expr, mode="eval")
    node_count = 0
    for node in ast.walk(parsed):
        node_count += 1
        if node_count > 256:
            raise ValueError("Invariant expression exceeds maximum AST complexity (256 nodes)")
        if isinstance(node, ast.Lambda):
            raise ValueError("Lambda expressions are not allowed in invariant expressions")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError("Unsafe dunder access in invariant expression")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("Unsafe dunder access in invariant expression")
    for node in ast.walk(parsed):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in _SAFE_BUILTINS:
                    raise ValueError(f"Unsafe function call in invariant expression: {node.func.id}")
            elif isinstance(node.func, ast.Attribute):
                if node.func.attr.startswith("__"):
                    raise ValueError("Unsafe dunder access in invariant expression")
                is_module_call = isinstance(node.func.value, ast.Name) and node.func.value.id in _SAFE_CALL_MODULES
                is_method_call = node.func.attr in _SAFE_METHOD_NAMES
                if not (is_module_call or is_method_call):
                    raise ValueError(f"Unsafe attribute call in invariant expression: {node.func.attr}")
            else:
                raise ValueError("Unsafe call target in invariant expression")
    ns = {
        "__builtins__": _SAFE_BUILTINS,
        "math": math,
        "Decimal": Decimal,
        "date": date,
        "datetime": datetime,
        "timedelta": timedelta,
        "decimal": decimal,
        **context,
    }
    return bool(eval(expr, ns))


def load_module_from_path(filepath: str | Path) -> Any:
    path = Path(filepath).resolve()
    mod_name = f"_ayentra_target_{path.stem}_{uuid.uuid4().hex[:8]}"
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load Python module from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    parent_dir = str(path.parent)
    added_path = False
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
        added_path = True
    try:
        spec.loader.exec_module(module)
    finally:
        if added_path and parent_dir in sys.path:
            sys.path.remove(parent_dir)
    return module


def run_verification_engine(
    filepath: str | Path,
    *,
    seed_val: int = 42,
    max_examples: int = 120,
) -> EngineCheckResult:
    from ayentra.cloud import is_gating_enforced, resolve_credentials

    effective_max_examples = max_examples
    if is_gating_enforced() and not resolve_credentials():
        if effective_max_examples > 120:
            effective_max_examples = 120

    t0 = time.perf_counter()
    path = Path(filepath).resolve()
    ast_res = analyze_source(path)
    module = load_module_from_path(path)

    toml_invariants = load_toml_invariants(path.parent / "ayentra.toml", str(path))
    toml_transitions = load_toml_transitions(path.parent / "ayentra.toml", str(path))
    invariants_checked: list[InvariantSpec] = []
    transitions_checked: list[TransitionSpec] = []
    violations: list[InvariantViolation] = []
    total_cases = 0
    domain_summary: dict[str, dict[str, str]] = {}

    try:
        for _, obj in inspect.getmembers(module):
            if getattr(obj, "__module__", None) != module.__name__:
                continue
            raw_specs: list[InvariantSpec] = list(getattr(obj, "__ayentra_invariants__", []))
            for t_spec in toml_invariants:
                if t_spec.target_name == obj.__qualname__:
                    raw_specs.append(t_spec)

            raw_transitions: list[TransitionSpec] = list(getattr(obj, "__ayentra_transitions__", []))
            for tr_spec in toml_transitions:
                if tr_spec.target_name == obj.__qualname__ or tr_spec.target_name.startswith(f"{obj.__qualname__}."):
                    raw_transitions.append(tr_spec)

            if not raw_specs and not raw_transitions:
                continue

            resolved_specs: list[InvariantSpec] = []
            for s in raw_specs:
                exact_line = ast_res.explicit_decorator_lines.get((s.target_name, s.expression), s.lineno)
                resolved_specs.append(
                    InvariantSpec(
                        expression=s.expression,
                        target_name=s.target_name,
                        kind=s.kind,
                        lineno=exact_line,
                        filepath=str(path),
                        description=s.description,
                        check_concurrency=s.check_concurrency,
                        domain_bounds=s.domain_bounds,
                        requires=s.requires,
                        check_idempotency=s.check_idempotency,
                        check_determinism=s.check_determinism,
                    )
                )
            invariants_checked.extend(resolved_specs)

            resolved_transitions: list[TransitionSpec] = []
            for tr in raw_transitions:
                exact_line = ast_res.explicit_decorator_lines.get((tr.target_name, tr.expression), tr.lineno)
                resolved_transitions.append(
                    TransitionSpec(
                        expression=tr.expression,
                        target_name=tr.target_name,
                        kind=tr.kind,
                        lineno=exact_line,
                        filepath=str(path),
                        policy=tr.policy,
                        allowed_fields=tr.allowed_fields,
                        description=tr.description,
                        domain_bounds=tr.domain_bounds,
                        requires=tr.requires,
                    )
                )
            transitions_checked.extend(resolved_transitions)

            if inspect.isclass(obj):
                conc_specs = [s for s in resolved_specs if s.check_concurrency]
                if conc_specs:
                    if is_gating_enforced() and not resolve_credentials():
                        raise PermissionError(
                            "Multi-Worker Concurrency Race Scheduler requires an active Ayentra Scale ($999/mo) or Enterprise license key. "
                            "Upgrade at https://ayentra-ai.vercel.app/#pricing"
                        )
                    has_async_methods = any(
                        inspect.iscoroutinefunction(m_fn)
                        for m_name, m_fn in inspect.getmembers(obj, predicate=inspect.isfunction)
                        if not m_name.startswith("_")
                    )
                    if has_async_methods:
                        ac_viol, ac_count = explore_async_interleavings(obj, conc_specs, seed_val=seed_val)
                        total_cases += ac_count
                        if ac_viol is not None:
                            violations.append(
                                _convert_interleaving_violation(
                                    ac_viol,
                                    method_label="Deterministic Asyncio Coroutine Interleaving Check",
                                    worker_desc="concurrent asyncio coroutine tasks across await boundaries",
                                )
                            )
                            continue
                    c_viol, c_count = explore_interleavings(obj, conc_specs, seed_val=seed_val)
                    total_cases += c_count
                    if c_viol is not None:
                        violations.append(_convert_interleaving_violation(c_viol))
                        continue

                c_viol_prop, cases, bounds_desc = _check_class_properties(
                    obj, resolved_specs, resolved_transitions, seed_val=seed_val, max_examples=effective_max_examples
                )
                total_cases += cases
                domain_summary[obj.__qualname__] = bounds_desc
                if c_viol_prop is not None:
                    violations.append(c_viol_prop)

            elif inspect.isfunction(obj) or inspect.iscoroutinefunction(obj):
                f_viol, cases, bounds_desc = _check_function_properties(
                    obj, resolved_specs, resolved_transitions, seed_val=seed_val, max_examples=effective_max_examples
                )
                total_cases += cases
                domain_summary[obj.__qualname__] = bounds_desc
                if f_viol is not None:
                    violations.append(f_viol)
    finally:
        sys.modules.pop(module.__name__, None)

    duration_ms = (time.perf_counter() - t0) * 1000.0
    return EngineCheckResult(
        filepath=str(path),
        invariants_checked=invariants_checked,
        violations=violations,
        ast_analysis=ast_res,
        total_cases_evaluated=total_cases,
        seed=seed_val,
        duration_ms=duration_ms,
        domain_summary=domain_summary,
        transitions_checked=transitions_checked,
    )


def _convert_interleaving_violation(
    cv: InterleavingViolation,
    *,
    method_label: str = "Deterministic Thread Interleaving Check",
    worker_desc: str = "barrier-synchronized workers with line-level preemption",
) -> InvariantViolation:
    return InvariantViolation(
        invariant=cv.invariant,
        verification_method=method_label,
        failing_target=f"{cv.invariant.target_name}.{cv.method_name}",
        counterexample={"concurrent_threads": cv.thread_calls},
        trace_steps=cv.trace_steps,
        expected_state_desc=f"Invariant `{cv.invariant.expression}` must hold across concurrent schedules",
        actual_state={"before": cv.state_before, "after": cv.state_after},
        seed=cv.seed,
        cases_evaluated=cv.schedules_evaluated,
        domain_bounds={"threads": worker_desc},
    )


def _resolve_annotation(ann: Any, ns: dict[str, Any] | None = None) -> Any:
    if not isinstance(ann, str):
        return ann
    s_ann = ann.strip()
    if ns and s_ann in ns:
        return ns[s_ann]
    eval_ns = {
        "int": int,
        "float": float,
        "str": str,
        "bool": bool,
        "list": list,
        "dict": dict,
        "tuple": tuple,
        "set": set,
        "frozenset": frozenset,
        "Decimal": Decimal,
        "decimal": decimal,
        "date": date,
        "datetime": datetime,
        "timedelta": timedelta,
        "UUID": uuid.UUID,
        "uuid": uuid,
        "bytes": bytes,
        "bytearray": bytearray,
        "Literal": Literal,
        "Optional": Optional,
        "Union": Union,
        "Annotated": Annotated,
        "Final": Final,
        "Sequence": Sequence,
        "MutableSequence": MutableSequence,
        "Mapping": Mapping,
        "MutableMapping": MutableMapping,
        "AbstractSet": AbstractSet,
        "MutableSet": MutableSet,
        "Iterable": Iterable,
        "Any": Any,
        "None": None,
        **(ns or {}),
    }
    try:
        return eval(s_ann, {"__builtins__": {}}, eval_ns)
    except Exception:
        return ann


def _apply_annotated_metadata(
    base_ann: Any,
    metadata: tuple[Any, ...],
    ns: dict[str, Any] | None = None,
) -> tuple[st.SearchStrategy[Any], str] | None:
    lo_val: float | int | None = None
    hi_val: float | int | None = None
    lo_inc = True
    hi_inc = True
    for item in metadata:
        if hasattr(item, "ge") and getattr(item, "ge") is not None:
            lo_val = getattr(item, "ge")
            lo_inc = True
        elif hasattr(item, "gt") and getattr(item, "gt") is not None:
            lo_val = getattr(item, "gt")
            lo_inc = False
        if hasattr(item, "le") and getattr(item, "le") is not None:
            hi_val = getattr(item, "le")
            hi_inc = True
        elif hasattr(item, "lt") and getattr(item, "lt") is not None:
            hi_val = getattr(item, "lt")
            hi_inc = False
    if lo_val is None and hi_val is None:
        return None
    resolved = _resolve_annotation(base_ann, ns=ns)
    if resolved in (int, "int"):
        min_v = int(lo_val) + (0 if lo_inc else 1) if lo_val is not None else -200
        max_v = int(hi_val) - (0 if hi_inc else 1) if hi_val is not None else 200
        if min_v <= max_v:
            return st.integers(min_value=min_v, max_value=max_v), f"int in [{min_v}, {max_v}]"
    if resolved in (float, "float"):
        min_v_f = float(lo_val) if lo_val is not None else -1000.0
        max_v_f = float(hi_val) if hi_val is not None else 1000.0
        if min_v_f <= max_v_f:
            return (
                st.floats(
                    min_value=min_v_f,
                    max_value=max_v_f,
                    exclude_min=not lo_inc and lo_val is not None,
                    exclude_max=not hi_inc and hi_val is not None,
                    allow_nan=False,
                    allow_infinity=False,
                ),
                f"float in [{min_v_f}, {max_v_f}]",
            )
    if resolved in (Decimal, "Decimal", "decimal.Decimal"):
        min_d = Decimal(str(lo_val)) if lo_val is not None else Decimal("-1000.00")
        max_d = Decimal(str(hi_val)) if hi_val is not None else Decimal("1000.00")
        if min_d <= max_d:
            return (
                st.decimals(min_value=min_d, max_value=max_d, places=2, allow_nan=False, allow_infinity=False),
                f"Decimal in [{min_d}, {max_d}]",
            )
    return None


def _strategy_for_annotation(
    ann: Any,
    ns: dict[str, Any] | None = None,
) -> tuple[st.SearchStrategy[Any], str]:
    ann = _resolve_annotation(ann, ns=ns)

    if ann is None or ann is type(None) or ann == "None":
        return st.none(), "None"
    if ann in (int, "int"):
        return st.integers(min_value=-200, max_value=200), "int in [-200, 200]"
    if ann in (float, "float"):
        return (
            st.one_of(st.floats(min_value=-1000.0, max_value=1000.0, allow_nan=False, allow_infinity=False), st.sampled_from([float("nan"), float("inf"), float("-inf")])),
            "float in [-1000.0, 1000.0] + {NaN, Inf}",
        )
    if ann in (str, "str"):
        strat = st.one_of(
            st.sampled_from(["a=nan", "a=inf", "=1.0", "cpu=50.0,mem=nan", "k=1.0"]),
            st.text(alphabet="abck=0123456789.,-naif", min_size=0, max_size=20),
        )
        return strat, "str (len 0..20 + numeric/KV edge tokens)"
    if ann in (bool, "bool"):
        return st.booleans(), "bool"
    if ann in (Decimal, "Decimal", "decimal.Decimal"):
        return (
            st.decimals(
                min_value=Decimal("-1000.00"),
                max_value=Decimal("1000.00"),
                places=2,
                allow_nan=False,
                allow_infinity=False,
            ),
            "Decimal in [-1000.00, 1000.00] (2 places)",
        )
    if ann in (datetime, "datetime", "datetime.datetime"):
        return (
            st.datetimes(min_value=datetime(2020, 1, 1), max_value=datetime(2030, 12, 31)),
            "datetime in [2020-01-01, 2030-12-31]",
        )
    if ann in (date, "date", "datetime.date"):
        return (
            st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 12, 31)),
            "date in [2020-01-01, 2030-12-31]",
        )
    if ann in (timedelta, "timedelta", "datetime.timedelta"):
        return (
            st.timedeltas(min_value=timedelta(days=-365), max_value=timedelta(days=365)),
            "timedelta in [-365d, 365d]",
        )
    if ann in (uuid.UUID, "UUID", "uuid.UUID"):
        return st.one_of(st.just(uuid.UUID(int=0)), st.uuids()), "UUID"
    if ann in (bytes, "bytes"):
        return st.binary(min_size=0, max_size=32), "bytes (len 0..32)"
    if ann in (bytearray, "bytearray"):
        return st.binary(min_size=0, max_size=32).map(bytearray), "bytearray (len 0..32)"

    if hasattr(ann, "__supertype__"):
        return _strategy_for_annotation(getattr(ann, "__supertype__"), ns=ns)

    origin = get_origin(ann)
    args = get_args(ann)

    if origin is Annotated and args:
        bounded = _apply_annotated_metadata(args[0], args[1:], ns=ns)
        if bounded is not None:
            return bounded
        return _strategy_for_annotation(args[0], ns=ns)

    if origin is Final and args:
        return _strategy_for_annotation(args[0], ns=ns)

    if origin in (Union, types.UnionType):
        member_pairs = [
            (st.none(), "None") if a is type(None) else _strategy_for_annotation(a, ns=ns)
            for a in args
        ]
        return st.one_of(*(s for s, _ in member_pairs)), " | ".join(d for _, d in member_pairs)

    if is_typeddict(ann) or (isinstance(ann, type) and hasattr(ann, "__required_keys__") and hasattr(ann, "__annotations__")):
        td_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        td_anns = getattr(ann, "__annotations__", {})
        req_keys = set(getattr(ann, "__required_keys__", set(td_anns.keys())))
        req_strats: dict[str, st.SearchStrategy[Any]] = {}
        opt_strats: dict[str, st.SearchStrategy[Any]] = {}
        descs: list[str] = []
        for k_name, f_ann in td_anns.items():
            f_strat, f_desc = _strategy_for_annotation(f_ann, ns=td_ns)
            descs.append(f"{k_name}: {f_desc}")
            if k_name in req_keys:
                req_strats[k_name] = f_strat
            else:
                opt_strats[k_name] = f_strat
        return st.fixed_dictionaries(req_strats, optional=opt_strats), f"{ann.__name__}({', '.join(descs)})"

    if isinstance(ann, type) and issubclass(ann, tuple) and hasattr(ann, "_fields"):
        nt_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        nt_anns = getattr(ann, "__annotations__", {})
        field_strats_nt: dict[str, st.SearchStrategy[Any]] = {}
        descs_nt: list[str] = []
        for f_name in ann._fields:
            f_strat, f_desc = _strategy_for_annotation(nt_anns.get(f_name, int), ns=nt_ns)
            field_strats_nt[f_name] = f_strat
            descs_nt.append(f"{f_name}: {f_desc}")
        return st.builds(ann, **field_strats_nt), f"{ann.__name__}({', '.join(descs_nt)})"

    if ann in (tuple, "tuple") or origin is tuple:
        if not args or (len(args) == 2 and args[1] is Ellipsis):
            elem_ann = args[0] if args else int
            elem_strat, elem_desc = _strategy_for_annotation(elem_ann, ns=ns)
            return st.lists(elem_strat, min_size=0, max_size=8).map(tuple), f"tuple[{elem_desc}, ...] (len 0..8)"
        member_pairs = [_strategy_for_annotation(a, ns=ns) for a in args]
        return st.tuples(*(s for s, _ in member_pairs)), f"tuple[{', '.join(d for _, d in member_pairs)}]"

    if ann in (list, "list") or origin in (list, Sequence, MutableSequence, Iterable):
        elem_ann = args[0] if args else int
        elem_strat, elem_desc = _strategy_for_annotation(elem_ann, ns=ns)
        return st.lists(elem_strat, min_size=0, max_size=8), f"list[{elem_desc}] (len 0..8)"

    if ann in (dict, "dict") or origin in (dict, Mapping, MutableMapping):
        key_ann = args[0] if len(args) >= 2 else str
        val_ann = args[1] if len(args) >= 2 else int
        val_strat, val_desc = _strategy_for_annotation(val_ann, ns=ns)
        if _resolve_annotation(key_ann, ns=ns) in (str, "str"):
            key_strat = st.sampled_from(["a", "b", "total", ""])
            key_desc = "str"
        else:
            key_strat, key_desc = _strategy_for_annotation(key_ann, ns=ns)
        return st.dictionaries(key_strat, val_strat, min_size=0, max_size=5), f"dict[{key_desc}, {val_desc}] (len 0..5)"

    if ann in (set, "set") or origin in (set, MutableSet):
        elem_ann = args[0] if args else int
        if _resolve_annotation(elem_ann, ns=ns) in (float, "float"):
            elem_strat = st.floats(min_value=-1000.0, max_value=1000.0, allow_nan=False, allow_infinity=False)
            elem_desc = "float in [-1000.0, 1000.0]"
        else:
            elem_strat, elem_desc = _strategy_for_annotation(elem_ann, ns=ns)
        return st.sets(elem_strat, min_size=0, max_size=8), f"set[{elem_desc}] (len 0..8)"

    if ann in (frozenset, "frozenset") or origin in (frozenset, AbstractSet):
        elem_ann = args[0] if args else int
        if _resolve_annotation(elem_ann, ns=ns) in (float, "float"):
            elem_strat = st.floats(min_value=-1000.0, max_value=1000.0, allow_nan=False, allow_infinity=False)
            elem_desc = "float in [-1000.0, 1000.0]"
        else:
            elem_strat, elem_desc = _strategy_for_annotation(elem_ann, ns=ns)
        return st.frozensets(elem_strat, min_size=0, max_size=8), f"frozenset[{elem_desc}] (len 0..8)"

    if origin is Literal and args:
        return st.sampled_from(list(args)), f"Literal{list(args)}"

    if isinstance(ann, type) and issubclass(ann, enum.Enum):
        return st.sampled_from(list(ann)), f"Enum({ann.__name__})"

    if inspect.isclass(ann) and dataclasses.is_dataclass(ann):
        dc_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        field_strats: dict[str, st.SearchStrategy[Any]] = {}
        field_descs: list[str] = []
        for f in dataclasses.fields(ann):
            f_strat, f_desc = _strategy_for_annotation(f.type, ns=dc_ns)
            field_strats[f.name] = f_strat
            field_descs.append(f"{f.name}: {f_desc}")
        return st.builds(ann, **field_strats), f"{ann.__name__}({', '.join(field_descs)})"

    return st.integers(min_value=-100, max_value=100), "int in [-100, 100]"


def _value_strategy_for_field(field_name: str) -> st.SearchStrategy[Any]:
    fn_lower = field_name.lower()
    if any(k in fn_lower for k in ("status", "state", "phase")):
        return st.sampled_from(["PENDING", "IN_PROGRESS", "VERIFIED", "REJECTED", "APPROVED"])
    if any(k in fn_lower for k in ("reward", "usd", "amount", "points", "balance", "price", "count")):
        return st.sampled_from([0, 50, 1000, 25000, 1333337, -10, 10**18])
    if any(k in fn_lower for k in ("notes", "desc", "comment", "message", "title", "text")):
        return st.sampled_from(["", "Passed benchmarks", "Approved by team", "Needs review"])
    if any(k in fn_lower for k in ("id", "account", "address", "eval", "user")):
        return st.sampled_from(["eval-42", "acc-01", "agent-01", "0x1234", ""])
    if any(k in fn_lower for k in ("flag", "is_", "has_", "enabled", "committed")):
        return st.booleans()
    return st.one_of(
        st.integers(min_value=-100, max_value=100),
        st.text(alphabet="abcdef1234567890", min_size=1, max_size=10),
    )


def _compound_payload_strategy(
    known_fields_by_role: dict[str, list[str]],
) -> tuple[st.SearchStrategy[dict[str, Any]], str]:
    all_fields: set[str] = set()
    for fields in known_fields_by_role.values():
        all_fields.update(fields)
    if not all_fields:
        all_fields = {"status", "reviewer_notes", "reward_usd", "payout_account", "evaluation_id"}

    sorted_fields = sorted(all_fields)
    field_strats = {f: _value_strategy_for_field(f) for f in sorted_fields}

    subsets_strat = st.sets(st.sampled_from(sorted_fields), min_size=1, max_size=len(sorted_fields))
    payload_strat = subsets_strat.flatmap(
        lambda chosen: st.fixed_dictionaries({k: field_strats[k] for k in chosen})
    )

    adversarial_strat = st.fixed_dictionaries({
        "status": st.sampled_from(["VERIFIED", "REJECTED"]),
        "reward_usd": st.sampled_from([25000, 1333337]),
        "injected_privileged_key": st.just("escalated"),
    })

    combined = st.one_of(payload_strat, adversarial_strat)
    return combined, f"Compound mutation payloads with fields {sorted_fields}"


def _strategy_for_param(
    param: inspect.Parameter,
    domain_bounds: dict[str, Any],
    ns: dict[str, Any] | None = None,
) -> tuple[st.SearchStrategy[Any], str]:
    name = param.name
    if name in domain_bounds:
        parsed = parse_domain_spec(domain_bounds[name])
        kind = parsed.get("kind")
        if kind == "int_range":
            lo_i, hi_i = parsed["min"], parsed["max"]
            return st.integers(min_value=lo_i, max_value=hi_i), f"int in [{lo_i}, {hi_i}]"
        if kind == "float_range":
            lo_f, hi_f = parsed["min"], parsed["max"]
            return (
                st.floats(min_value=lo_f, max_value=hi_f, allow_nan=False, allow_infinity=False),
                f"float in [{lo_f}, {hi_f}]",
            )
        if kind == "decimal_range":
            lo_d, hi_d = parsed["min"], parsed["max"]
            return (
                st.decimals(min_value=lo_d, max_value=hi_d, places=2, allow_nan=False, allow_infinity=False),
                f"Decimal in [{lo_d}, {hi_d}]",
            )
        if kind == "str_length":
            lo_n, hi_n = parsed["min"], parsed["max"]
            return (
                st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=lo_n, max_size=hi_n),
                f"str (len {lo_n}..{hi_n})",
            )
        if kind == "choices":
            vals = parsed["values"]
            return st.sampled_from(vals), f"choices {vals!r}"
        if kind == "telemetry_kv":
            strat = st.lists(
                st.tuples(
                    st.sampled_from(["cpu", "mem", "latency", "a", ""]),
                    st.sampled_from(["0.0", "1.5", "42.0", "-5.0", "nan", "inf", "-inf"]),
                ),
                min_size=1,
                max_size=3,
            ).map(lambda pairs: ",".join(f"{k}={v}" for k, v in pairs))
            return strat, "telemetry key=value strings (including NaN/Inf/empty-key edge cases)"

    if name in ("principal", "actor", "caller", "user") or param.annotation in (SecurityPrincipal, "SecurityPrincipal"):
        roles = domain_bounds.get("__roles__", ["reviewer", "admin", "auditor", "user"])
        strat = st.sampled_from(roles).map(lambda r: SecurityPrincipal(principal_id=f"agent-{r}-01", role=r))
        return strat, f"SecurityPrincipal across roles {roles}"

    if name in ("payload", "data", "updates", "changes") or (param.annotation in (dict, "dict") or get_origin(param.annotation) is dict):
        if "__known_fields__" in domain_bounds:
            return _compound_payload_strategy(domain_bounds["__known_fields__"])

    return _strategy_for_annotation(param.annotation, ns=ns)


def _serialize_val(v: Any) -> Any:
    if isinstance(v, enum.Enum):
        return _serialize_val(v.value)
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, timedelta):
        return v.total_seconds()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return _serialize_val(dataclasses.asdict(v))
    if isinstance(v, tuple) and hasattr(v, "_fields"):
        return {f: _serialize_val(getattr(v, f)) for f in v._fields}
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if isinstance(v, (set, frozenset)):
        items = [_serialize_val(x) for x in v]
        try:
            return sorted(items, key=repr)
        except Exception:
            return items
    if isinstance(v, (list, tuple)):
        return [_serialize_val(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _serialize_val(val) for k, val in v.items()}
    return repr(v)


_to_json_safe = _serialize_val


def _snapshot_obj(instance: Any) -> dict[str, Any]:
    if dataclasses.is_dataclass(instance) and not isinstance(instance, type):
        return {k: _serialize_val(v) for k, v in dataclasses.asdict(instance).items() if not k.startswith("_")}
    snap: dict[str, Any] = {}
    for k, v in vars(instance).items():
        if k.startswith("_"):
            continue
        if isinstance(v, enum.Enum):
            snap[k] = _serialize_val(v.value)
        elif isinstance(v, Decimal):
            snap[k] = str(v)
        elif isinstance(v, (datetime, date)):
            snap[k] = v.isoformat()
        elif isinstance(v, timedelta):
            snap[k] = v.total_seconds()
        elif dataclasses.is_dataclass(v) and not isinstance(v, type):
            snap[k] = _serialize_val(dataclasses.asdict(v))
        elif isinstance(v, tuple) and hasattr(v, "_fields"):
            snap[k] = _serialize_val(v)
        elif isinstance(v, (int, float, str, bool)):
            snap[k] = v
        elif isinstance(v, (list, tuple, set, frozenset)):
            snap[k] = _serialize_val(v)
        elif isinstance(v, dict):
            snap[k] = {str(dk): _serialize_val(dv) for dk, dv in v.items()}
    return snap


def _business_state_equal(snap1: dict[str, Any], snap2: dict[str, Any]) -> tuple[bool, list[str]]:
    audit_keys = {"audit_sink", "audit_log", "audit_records", "logs", "events", "_audit_sink"}
    diff_keys = [
        k for k in set(snap1) | set(snap2)
        if k not in audit_keys and snap1.get(k) != snap2.get(k)
    ]
    return len(diff_keys) == 0, diff_keys


def _default_value_for_annotation(ann: Any, name: str, ns: dict[str, Any] | None = None) -> Any:
    ann = _resolve_annotation(ann, ns=ns)
    if ann is None or ann is type(None) or ann == "None":
        return None
    if ann in (int, "int"):
        return 100
    if ann in (float, "float"):
        return 100.0
    if ann in (Decimal, "Decimal", "decimal.Decimal"):
        return Decimal("100.00")
    if ann in (datetime, "datetime", "datetime.datetime"):
        return datetime(2025, 1, 1)
    if ann in (date, "date", "datetime.date"):
        return date(2025, 1, 1)
    if ann in (timedelta, "timedelta", "datetime.timedelta"):
        return timedelta(seconds=60)
    if ann in (uuid.UUID, "UUID", "uuid.UUID"):
        return uuid.UUID("00000000-0000-0000-0000-000000000000")
    if ann in (bytes, "bytes"):
        return b""
    if ann in (bytearray, "bytearray"):
        return bytearray()
    if ann in (str, "str"):
        return f"test_{name}"
    if ann in (bool, "bool"):
        return True
    if hasattr(ann, "__supertype__"):
        return _default_value_for_annotation(getattr(ann, "__supertype__"), name, ns=ns)

    origin = get_origin(ann)
    args = get_args(ann)

    if origin in (Annotated, Final) and args:
        return _default_value_for_annotation(args[0], name, ns=ns)
    if origin in (Union, types.UnionType) and args:
        if any(a is type(None) for a in args):
            return None
        return _default_value_for_annotation(args[0], name, ns=ns)
    if origin is Literal and args:
        return args[0]
    if isinstance(ann, type) and issubclass(ann, enum.Enum):
        members = list(ann)
        return members[0] if members else None
    if is_typeddict(ann) or (isinstance(ann, type) and hasattr(ann, "__required_keys__") and hasattr(ann, "__annotations__")):
        td_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        req_keys = set(getattr(ann, "__required_keys__", set(getattr(ann, "__annotations__", {}).keys())))
        return {
            k: _default_value_for_annotation(v, k, ns=td_ns)
            for k, v in getattr(ann, "__annotations__", {}).items()
            if k in req_keys
        }
    if isinstance(ann, type) and issubclass(ann, tuple) and hasattr(ann, "_fields"):
        nt_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        nt_anns = getattr(ann, "__annotations__", {})
        return ann(**{f: _default_value_for_annotation(nt_anns.get(f, int), f, ns=nt_ns) for f in ann._fields})
    if ann in (list, "list") or origin in (list, Sequence, MutableSequence, Iterable):
        return []
    if ann in (dict, "dict") or origin in (dict, Mapping, MutableMapping):
        return {}
    if ann in (set, "set") or origin in (set, MutableSet):
        return set()
    if ann in (frozenset, "frozenset") or origin in (frozenset, AbstractSet):
        return frozenset()
    if ann in (tuple, "tuple") or origin is tuple:
        if args and not (len(args) == 2 and args[1] is Ellipsis):
            return tuple(_default_value_for_annotation(a, f"{name}_{i}", ns=ns) for i, a in enumerate(args))
        return ()
    if inspect.isclass(ann) and dataclasses.is_dataclass(ann):
        return _instantiate_class(ann)
    return 100


def _instantiate_class(cls: type) -> Any:
    sig = inspect.signature(cls.__init__)
    cls_ns = getattr(sys.modules.get(cls.__module__), "__dict__", None)
    kwargs: dict[str, Any] = {}
    for name, param in sig.parameters.items():
        if name == "self":
            continue
        if param.default is not inspect.Parameter.empty:
            kwargs[name] = param.default
        else:
            kwargs[name] = _default_value_for_annotation(param.annotation, name, ns=cls_ns)
    return cls(**kwargs)


def _can_eval_precondition(expr: str, ctx: dict[str, Any]) -> bool:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return False
    loaded_names = {
        n.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }
    allowed_names = set(ctx.keys()) | set(_SAFE_BUILTINS.keys()) | _SAFE_CALL_MODULES | {"decimal"}
    return loaded_names.issubset(allowed_names)


def _check_class_properties(
    cls: type,
    invariants: list[InvariantSpec],
    transitions: list[TransitionSpec] | None = None,
    *,
    seed_val: int,
    max_examples: int,
) -> tuple[InvariantViolation | None, int, dict[str, str]]:
    transitions = transitions or []
    public_methods = [
        (name, fn)
        for name, fn in inspect.getmembers(cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    ]
    if not public_methods:
        return None, 0, {}

    merged_bounds: dict[str, Any] = {}
    for inv in invariants:
        merged_bounds.update(inv.domain_bounds)
    for tr in transitions:
        merged_bounds.update(tr.domain_bounds)

    known_fields_by_role: dict[str, list[str]] = {}
    for tr in transitions:
        for r_name, r_fields in tr.allowed_fields.items():
            if r_name not in known_fields_by_role:
                known_fields_by_role[r_name] = []
            for f in r_fields:
                if f not in known_fields_by_role[r_name]:
                    known_fields_by_role[r_name].append(f)

    method_strats: list[st.SearchStrategy[tuple[str, dict[str, Any]]]] = []
    bounds_desc: dict[str, str] = {}
    cls_ns = getattr(sys.modules.get(cls.__module__), "__dict__", None)
    method_map = dict(public_methods)

    for m_name, fn in public_methods:
        m_bounds = dict(merged_bounds)
        m_bounds.update(getattr(fn, "__ayentra_domain__", {}))
        if known_fields_by_role:
            m_bounds.setdefault("__known_fields__", known_fields_by_role)
            m_bounds.setdefault("__roles__", list(known_fields_by_role.keys()))

        sig = inspect.signature(fn)
        kw_strats: dict[str, st.SearchStrategy[Any]] = {}
        for p_name, param in sig.parameters.items():
            if p_name == "self":
                continue
            s, desc = _strategy_for_param(param, m_bounds, ns=cls_ns)
            kw_strats[p_name] = s
            bounds_desc[f"{m_name}.{p_name}"] = desc
        method_strats.append(st.tuples(st.just(m_name), st.fixed_dictionaries(kw_strats)))

    class_preconditions: list[str] = list(getattr(cls, "__ayentra_preconditions__", []))
    for inv in invariants:
        if inv.requires and inv.requires not in class_preconditions:
            class_preconditions.append(inv.requires)
    for tr in transitions:
        if tr.requires and tr.requires not in class_preconditions:
            class_preconditions.append(tr.requires)
    idempotent_specs = [inv for inv in invariants if inv.check_idempotency]

    call_seq_strategy = st.lists(st.one_of(*method_strats), min_size=1, max_size=4)
    cases_run = 0
    last_failure: dict[str, Any] = {}

    @seed(seed_val)
    @settings(
        max_examples=max_examples,
        database=None,
        deadline=None,
        phases=[Phase.explicit, Phase.reuse, Phase.generate, Phase.shrink],
        suppress_health_check=list(HealthCheck),
    )
    @given(call_seq=call_seq_strategy)
    def prop_runner(call_seq: list[tuple[str, dict[str, Any]]]) -> None:
        nonlocal cases_run
        cases_run += 1
        instance = _instantiate_class(cls)
        initial_snap = _snapshot_obj(instance)
        steps_executed: list[str] = []

        for m_name, kwargs in call_seq:
            m_fn_obj = method_map.get(m_name)
            m_preconditions = list(getattr(m_fn_obj, "__ayentra_preconditions__", [])) if m_fn_obj is not None else []
            pre_ctx = {"self": instance, **kwargs}
            for req in m_preconditions:
                assume(_eval_expr(req, pre_ctx))
            for req in class_preconditions:
                if _can_eval_precondition(req, pre_ctx):
                    assume(_eval_expr(req, pre_ctx))

            arg_str = ", ".join(f"{k}={v!r}" for k, v in kwargs.items())
            steps_executed.append(f"{cls.__name__}.{m_name}({arg_str})")

            pre_call_snap = _snapshot_obj(instance)
            old_snap = StateSnapshot(pre_call_snap)

            principal = kwargs.get("principal")
            payload = kwargs.get("payload", kwargs.get("data", kwargs.get("updates", kwargs)))
            role = getattr(principal, "role", "default") if principal else "default"

            call_failed = False
            exc_raised: Exception | None = None
            res = None
            try:
                m_fn = getattr(instance, m_name)
                if inspect.iscoroutinefunction(m_fn):
                    res = asyncio.run(m_fn(**kwargs))
                else:
                    res = m_fn(**kwargs)
            except (ValueError, PermissionError) as exc:
                call_failed = True
                exc_raised = exc
            except Exception as exc:
                call_failed = True
                exc_raised = exc

            post_call_snap = _snapshot_obj(instance)

            applied_fields: list[str] = []
            if isinstance(res, dict) and "applied" in res and isinstance(res["applied"], list):
                applied_fields = [str(x) for x in res["applied"]]
            elif isinstance(payload, dict):
                applied_fields = [k for k in payload.keys() if k in post_call_snap and post_call_snap.get(k) == payload.get(k)]
            else:
                applied_fields = [k for k in post_call_snap.keys() if post_call_snap.get(k) != pre_call_snap.get(k)]

            # Check transition invariants and transaction policies
            for tr in transitions:
                if tr.target_name not in (cls.__qualname__, f"{cls.__qualname__}.{m_name}"):
                    continue

                allowed_for_role = set(tr.allowed_fields.get(role, [])) if tr.allowed_fields else None

                if tr.policy == TransactionPolicy.STRICT_ATOMIC:
                    if allowed_for_role is not None and isinstance(payload, dict):
                        attempted = set(payload.keys())
                        unauthorized = attempted - allowed_for_role
                        if unauthorized:
                            if not call_failed:
                                last_failure.clear()
                                last_failure.update({
                                    "invariant": tr,
                                    "method": m_name,
                                    "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                                    "steps": list(steps_executed),
                                    "before": pre_call_snap,
                                    "after": post_call_snap,
                                    "policy": "strict_atomic",
                                    "rationale": f"STRICT_ATOMIC policy violated: Method accepted unauthorized fields {sorted(unauthorized)} for role '{role}' without raising an authorization error.",
                                })
                                raise AssertionError(f"STRICT_ATOMIC policy violated: Method accepted unauthorized fields {sorted(unauthorized)} for role '{role}'")
                            else:
                                is_equal, leaked = _business_state_equal(pre_call_snap, post_call_snap)
                                if not is_equal:
                                    last_failure.clear()
                                    last_failure.update({
                                        "invariant": tr,
                                        "method": m_name,
                                        "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                                        "steps": list(steps_executed),
                                        "before": pre_call_snap,
                                        "after": post_call_snap,
                                        "policy": "strict_atomic",
                                        "rationale": f"Partial Write Invariant Breach (Missing Rollback): Method failed with {type(exc_raised).__name__} on unauthorized fields {sorted(unauthorized)}, but leaked partial state changes to {leaked}.",
                                    })
                                    raise AssertionError(f"Partial Write Invariant Breach (Missing Rollback): Leaked fields {leaked}")
                    else:
                        if call_failed:
                            is_equal, leaked = _business_state_equal(pre_call_snap, post_call_snap)
                            if not is_equal:
                                last_failure.clear()
                                last_failure.update({
                                    "invariant": tr,
                                    "method": m_name,
                                    "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                                    "steps": list(steps_executed),
                                    "before": pre_call_snap,
                                    "after": post_call_snap,
                                    "policy": "strict_atomic",
                                    "rationale": f"Partial Write Invariant Breach: Failed with {type(exc_raised).__name__} but leaked partial changes to {leaked}.",
                                })
                                raise AssertionError(f"Partial Write Invariant Breach: Leaked fields {leaked}")

                elif tr.policy == TransactionPolicy.SELECTIVE_DROP:
                    if allowed_for_role is not None and isinstance(payload, dict):
                        attempted = set(payload.keys())
                        unauthorized = attempted - allowed_for_role
                        unauth_mutated = [f for f in unauthorized if f in post_call_snap and post_call_snap.get(f) != pre_call_snap.get(f)]
                        if unauth_mutated:
                            last_failure.clear()
                            last_failure.update({
                                "invariant": tr,
                                "method": m_name,
                                "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                                "steps": list(steps_executed),
                                "before": pre_call_snap,
                                "after": post_call_snap,
                                "policy": "selective_drop",
                                "rationale": f"SELECTIVE_DROP policy violated: Unauthorized fields {unauth_mutated} were persisted to state for role '{role}'.",
                            })
                            raise AssertionError(f"SELECTIVE_DROP policy violated: Unauthorized fields {unauth_mutated} were persisted")

                if not call_failed:
                    ctx = {
                        "self": instance,
                        "old": old_snap,
                        "principal": principal,
                        "applied_fields": applied_fields,
                        "payload": payload,
                        "result": res,
                    }
                    ok = _eval_expr(tr.expression, ctx)
                    if not ok:
                        last_failure.clear()
                        last_failure.update({
                            "invariant": tr,
                            "method": m_name,
                            "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                            "steps": list(steps_executed),
                            "before": pre_call_snap,
                            "after": post_call_snap,
                            "rationale": f"Transition invariant `{tr.expression}` evaluated to False",
                        })
                        raise AssertionError(f"Transition invariant violated: {tr.expression}")

            # Standard invariants evaluation
            for inv in invariants:
                ok = _eval_expr(inv.expression, {"self": instance, "old": old_snap})
                if not ok:
                    last_failure.clear()
                    last_failure.update({
                        "invariant": inv,
                        "method": m_name,
                        "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                        "steps": list(steps_executed),
                        "before": initial_snap,
                        "after": post_call_snap,
                    })
                    raise AssertionError(f"Invariant violated: {inv.expression}")

            if idempotent_specs and not call_failed:
                try:
                    m_fn2 = getattr(instance, m_name)
                    repeat_kwargs = copy.deepcopy(kwargs)
                    if inspect.iscoroutinefunction(m_fn2):
                        asyncio.run(m_fn2(**repeat_kwargs))
                    else:
                        m_fn2(**repeat_kwargs)
                    repeat_snap = _snapshot_obj(instance)
                    same_state, changed_keys = _business_state_equal(post_call_snap, repeat_snap)
                    if not same_state:
                        inv_idem = idempotent_specs[0]
                        last_failure.clear()
                        last_failure.update({
                            "invariant": inv_idem,
                            "method": m_name,
                            "call_seq": [{"method": m, "args": _serialize_val(a)} for m, a in call_seq[:len(steps_executed)]],
                            "steps": list(steps_executed) + [f"{cls.__name__}.{m_name}({arg_str}) [repeat]"],
                            "before": post_call_snap,
                            "after": repeat_snap,
                            "rationale": f"Idempotency violated on {cls.__qualname__}.{m_name}: second call changed {changed_keys}",
                        })
                        raise AssertionError(f"Idempotency violated: second call mutated {changed_keys}")
                except (ValueError, PermissionError):
                    pass

    try:
        prop_runner()
    except Unsatisfiable:
        return None, cases_run, bounds_desc
    except (AssertionError, BaseExceptionGroup) as exc:
        if isinstance(exc, BaseExceptionGroup) and not last_failure:
            if all(isinstance(sub_e, Unsatisfiable) for sub_e in exc.exceptions):
                return None, cases_run, bounds_desc
        if last_failure:
            inv = last_failure["invariant"]
            expected_desc = last_failure.get(
                "rationale",
                f"Invariant `{inv.expression}` must evaluate to True after every state transition",
            )
            return (
                InvariantViolation(
                    invariant=inv,
                    verification_method="Property-Based Shrinking via Hypothesis",
                    failing_target=f"{cls.__qualname__}.{last_failure['method']}",
                    counterexample={"call_sequence": last_failure["call_seq"]},
                    trace_steps=last_failure["steps"],
                    expected_state_desc=expected_desc,
                    actual_state={"before": last_failure["before"], "after": last_failure["after"]},
                    seed=seed_val,
                    cases_evaluated=cases_run,
                    domain_bounds=bounds_desc,
                ),
                cases_run,
                bounds_desc,
            )

    return None, cases_run, bounds_desc


def _invoke_idempotent_second(fn: Callable[..., Any], call_kwargs: dict[str, Any], first_result: Any) -> Any:
    sig = inspect.signature(fn)
    param_names = list(sig.parameters.keys())
    if not param_names:
        return asyncio.run(fn()) if inspect.iscoroutinefunction(fn) else fn()
    second_kwargs = copy.deepcopy(call_kwargs)
    second_kwargs[param_names[0]] = copy.deepcopy(first_result)
    return asyncio.run(fn(**second_kwargs)) if inspect.iscoroutinefunction(fn) else fn(**second_kwargs)


def _check_function_properties(
    fn: Callable[..., Any],
    invariants: list[InvariantSpec],
    transitions: list[TransitionSpec] | None = None,
    *,
    seed_val: int,
    max_examples: int,
) -> tuple[InvariantViolation | None, int, dict[str, str]]:
    transitions = transitions or []
    merged_bounds: dict[str, Any] = {}
    for inv in invariants:
        merged_bounds.update(inv.domain_bounds)
    for tr in transitions:
        merged_bounds.update(tr.domain_bounds)
    merged_bounds.update(getattr(fn, "__ayentra_domain__", {}))

    preconditions: list[str] = list(getattr(fn, "__ayentra_preconditions__", []))
    for inv in invariants:
        if inv.requires and inv.requires not in preconditions:
            preconditions.append(inv.requires)
    for tr in transitions:
        if tr.requires and tr.requires not in preconditions:
            preconditions.append(tr.requires)

    sig = inspect.signature(fn)
    fn_ns = getattr(fn, "__globals__", None)
    kw_strats: dict[str, st.SearchStrategy[Any]] = {}
    bounds_desc: dict[str, str] = {}
    for p_name, param in sig.parameters.items():
        s, desc = _strategy_for_param(param, merged_bounds, ns=fn_ns)
        kw_strats[p_name] = s
        bounds_desc[p_name] = desc

    args_strategy = st.fixed_dictionaries(kw_strats)
    cases_run = 0
    last_failure: dict[str, Any] = {}

    @seed(seed_val)
    @settings(
        max_examples=max_examples,
        database=None,
        deadline=None,
        phases=[Phase.explicit, Phase.reuse, Phase.generate, Phase.shrink],
        suppress_health_check=list(HealthCheck),
    )
    @given(call_kwargs=args_strategy)
    def prop_runner(call_kwargs: dict[str, Any]) -> None:
        nonlocal cases_run
        for req in preconditions:
            assume(_eval_expr(req, call_kwargs))

        cases_run += 1
        arg_str = ", ".join(f"{k}={v!r}" for k, v in call_kwargs.items())
        call_copy = copy.deepcopy(call_kwargs)
        try:
            res = asyncio.run(fn(**call_copy)) if inspect.iscoroutinefunction(fn) else fn(**call_copy)
        except ValueError:
            return
        except Exception as exc:
            inv = (invariants or transitions)[0]
            last_failure.clear()
            last_failure.update(
                {
                    "invariant": inv,
                    "kwargs": dict(call_kwargs),
                    "steps": [f"{fn.__qualname__}({arg_str}) raised {type(exc).__name__}: {exc}"],
                    "result": f"Unhandled {type(exc).__name__}: {exc}",
                }
            )
            raise AssertionError(f"Unhandled exception: {exc}") from exc

        for inv in invariants:
            ok = _eval_expr(inv.expression, {"result": res, **call_kwargs})
            if not ok:
                last_failure.clear()
                last_failure.update(
                    {
                        "invariant": inv,
                        "kwargs": dict(call_kwargs),
                        "steps": [f"{fn.__qualname__}({arg_str}) -> {res!r}"],
                        "result": res,
                    }
                )
                raise AssertionError(f"Invariant violated: {inv.expression}")

            if inv.check_determinism:
                det_copy = copy.deepcopy(call_kwargs)
                try:
                    res2 = asyncio.run(fn(**det_copy)) if inspect.iscoroutinefunction(fn) else fn(**det_copy)
                except ValueError:
                    res2 = res
                if res2 != res:
                    last_failure.clear()
                    last_failure.update(
                        {
                            "invariant": inv,
                            "kwargs": dict(call_kwargs),
                            "steps": [
                                f"{fn.__qualname__}({arg_str}) -> {res!r}",
                                f"{fn.__qualname__}({arg_str}) [repeat] -> {res2!r}",
                            ],
                            "result": res2,
                            "rationale": f"Determinism violated: repeated identical call returned {res2!r} instead of {res!r}",
                        }
                    )
                    raise AssertionError("Determinism violated")

            if inv.check_idempotency:
                try:
                    res_idem = _invoke_idempotent_second(fn, call_kwargs, res)
                    if res_idem != res:
                        last_failure.clear()
                        last_failure.update(
                            {
                                "invariant": inv,
                                "kwargs": dict(call_kwargs),
                                "steps": [
                                    f"{fn.__qualname__}({arg_str}) -> {res!r}",
                                    f"{fn.__qualname__}(result={res!r}) -> {res_idem!r}",
                                ],
                                "result": res_idem,
                                "rationale": f"Idempotency violated: f(f(x)) returned {res_idem!r} instead of {res!r}",
                            }
                        )
                        raise AssertionError("Idempotency violated")
                except (ValueError, TypeError):
                    pass

        for tr in transitions:
            eval_ctx = {
                "result": res,
                "principal": call_kwargs.get("principal"),
                "applied_fields": list(call_kwargs.keys()),
                **call_kwargs,
            }
            ok = _eval_expr(tr.expression, eval_ctx)
            if not ok:
                last_failure.clear()
                last_failure.update(
                    {
                        "invariant": tr,
                        "kwargs": dict(call_kwargs),
                        "steps": [f"{fn.__qualname__}({arg_str}) -> {res!r}"],
                        "result": res,
                    }
                )
                raise AssertionError(f"Transition invariant violated: {tr.expression}")

    try:
        prop_runner()
    except Unsatisfiable:
        return None, cases_run, bounds_desc
    except (AssertionError, BaseExceptionGroup) as exc:
        if isinstance(exc, BaseExceptionGroup) and not last_failure:
            if all(isinstance(sub_e, Unsatisfiable) for sub_e in exc.exceptions):
                return None, cases_run, bounds_desc
        if last_failure:
            inv = last_failure["invariant"]
            ser_kwargs = _serialize_val(last_failure["kwargs"])
            ser_result = _serialize_val(last_failure["result"])
            expected_desc = last_failure.get(
                "rationale",
                f"Postcondition invariant `{inv.expression}` must hold on return value `result`",
            )
            return (
                InvariantViolation(
                    invariant=inv,
                    verification_method="Property-Based Shrinking via Hypothesis",
                    failing_target=fn.__qualname__,
                    counterexample={"arguments": ser_kwargs},
                    trace_steps=last_failure["steps"],
                    expected_state_desc=expected_desc,
                    actual_state={"arguments": ser_kwargs, "result": ser_result},
                    seed=seed_val,
                    cases_evaluated=cases_run,
                    domain_bounds=bounds_desc,
                ),
                cases_run,
                bounds_desc,
            )

    return None, cases_run, bounds_desc


def _rehydrate_value(v: Any, ann: Any, ns: dict[str, Any] | None = None) -> Any:
    ann = _resolve_annotation(ann, ns=ns)
    if v is None:
        return None
    if hasattr(ann, "__supertype__"):
        return _rehydrate_value(v, getattr(ann, "__supertype__"), ns=ns)
    origin = get_origin(ann)
    args = get_args(ann)

    if origin in (Annotated, Final) and args:
        return _rehydrate_value(v, args[0], ns=ns)

    if origin in (Union, types.UnionType) and args:
        for member in args:
            if member is type(None):
                continue
            try:
                return _rehydrate_value(v, member, ns=ns)
            except Exception:
                continue
        return v

    if (ann is SecurityPrincipal or ann == "SecurityPrincipal") and isinstance(v, dict):
        return SecurityPrincipal(**v)
    if isinstance(v, SecurityPrincipal):
        return v

    if is_typeddict(ann) or (isinstance(ann, type) and hasattr(ann, "__required_keys__") and hasattr(ann, "__annotations__")):
        if isinstance(v, dict):
            td_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
            td_anns = getattr(ann, "__annotations__", {})
            return {k: _rehydrate_value(val, td_anns.get(k, Any), ns=td_ns) for k, val in v.items()}
        return v

    if isinstance(ann, type) and issubclass(ann, tuple) and hasattr(ann, "_fields"):
        nt_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        nt_anns = getattr(ann, "__annotations__", {})
        if isinstance(v, dict):
            return ann(**{f: _rehydrate_value(v.get(f), nt_anns.get(f, Any), ns=nt_ns) for f in ann._fields})
        if isinstance(v, (list, tuple)):
            return ann(*(_rehydrate_value(val, nt_anns.get(f, Any), ns=nt_ns) for f, val in zip(ann._fields, v)))
        return v

    if isinstance(v, dict) and inspect.isclass(ann) and dataclasses.is_dataclass(ann):
        dc_ns = getattr(sys.modules.get(ann.__module__), "__dict__", ns)
        field_types = {f.name: f.type for f in dataclasses.fields(ann)}
        return ann(**{k: _rehydrate_value(val, field_types.get(k, Any), ns=dc_ns) for k, val in v.items()})

    if isinstance(v, list):
        if ann in (tuple, "tuple") or origin is tuple:
            if args and not (len(args) == 2 and args[1] is Ellipsis):
                return tuple(_rehydrate_value(item, a, ns=ns) for item, a in zip(v, args))
            elem_ann = args[0] if args else Any
            return tuple(_rehydrate_value(item, elem_ann, ns=ns) for item in v)
        if ann in (set, "set") or origin in (set, MutableSet):
            elem_ann = args[0] if args else Any
            return set(_rehydrate_value(item, elem_ann, ns=ns) for item in v)
        if ann in (frozenset, "frozenset") or origin in (frozenset, AbstractSet):
            elem_ann = args[0] if args else Any
            return frozenset(_rehydrate_value(item, elem_ann, ns=ns) for item in v)
        if origin in (list, Sequence, MutableSequence, Iterable) and args:
            return [_rehydrate_value(item, args[0], ns=ns) for item in v]
        return v

    if isinstance(v, dict) and origin in (dict, Mapping, MutableMapping) and len(args) >= 2:
        k_ann, val_ann = args[0], args[1]
        return {_rehydrate_value(dk, k_ann, ns=ns): _rehydrate_value(dv, val_ann, ns=ns) for dk, dv in v.items()}

    if ann in (Decimal, "Decimal", "decimal.Decimal") and not isinstance(v, Decimal):
        return Decimal(str(v))
    if ann in (datetime, "datetime", "datetime.datetime") and isinstance(v, str):
        return datetime.fromisoformat(v)
    if ann in (date, "date", "datetime.date") and isinstance(v, str):
        return date.fromisoformat(v)
    if ann in (timedelta, "timedelta", "datetime.timedelta"):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return timedelta(seconds=float(v))
        return v
    if ann in (uuid.UUID, "UUID", "uuid.UUID"):
        if isinstance(v, str):
            try:
                return uuid.UUID(v)
            except (ValueError, AttributeError, TypeError):
                return v
        return v
    if ann in (bytes, "bytes"):
        if isinstance(v, str):
            try:
                return bytes.fromhex(v)
            except ValueError:
                return v.encode("utf-8")
        if isinstance(v, (bytes, bytearray)):
            return bytes(v)
        try:
            return bytes(v)
        except Exception:
            return v
    if ann in (bytearray, "bytearray"):
        if isinstance(v, str):
            try:
                return bytearray.fromhex(v)
            except ValueError:
                return bytearray(v.encode("utf-8"))
        if isinstance(v, (bytes, bytearray)):
            return bytearray(v)
        try:
            return bytearray(v)
        except Exception:
            return v
    if isinstance(ann, type) and issubclass(ann, enum.Enum) and not isinstance(v, ann):
        for member in ann:
            if member.value == v or member.name == v:
                return member
        return v
    return v


def _rehydrate_args(kwargs: dict[str, Any], fn: Callable[..., Any]) -> dict[str, Any]:
    sig = inspect.signature(fn)
    fn_ns = getattr(fn, "__globals__", {})
    rehydrated: dict[str, Any] = {}
    for k, v in kwargs.items():
        param = sig.parameters.get(k)
        ann = param.annotation if param is not None else Any
        rehydrated[k] = _rehydrate_value(v, ann, ns=fn_ns)
    return rehydrated


def replay_counterexample(filepath: str | Path, violation: InvariantViolation) -> bool:
    """
    Replay the exact minimal counterexample against the target file.
    Returns True if the violation is FIXED (invariant holds), False if it still fails.
    """
    module = load_module_from_path(filepath)
    inv = violation.invariant
    try:
        if violation.verification_method == "Deterministic Thread Interleaving Check":
            cls = getattr(module, inv.target_name, None)
            if cls is None:
                return False
            c_viol, _ = explore_interleavings(cls, [inv], seed_val=violation.seed, max_schedules=10)
            return c_viol is None

        if violation.verification_method == "Deterministic Asyncio Coroutine Interleaving Check":
            cls = getattr(module, inv.target_name, None)
            if cls is None:
                return False
            ac_viol, _ = explore_async_interleavings(cls, [inv], seed_val=violation.seed, max_schedules=10)
            return ac_viol is None

        if inv.kind == "class":
            cls = getattr(module, inv.target_name, None)
            if cls is None:
                return False
            instance = _instantiate_class(cls)
            for step in violation.counterexample.get("call_sequence", []):
                m_fn = getattr(instance, step["method"])
                call_args = _rehydrate_args(step["args"], m_fn)
                pre_call_snap = _snapshot_obj(instance)
                old_snap = StateSnapshot(pre_call_snap)
                principal = call_args.get("principal")
                payload = call_args.get("payload", call_args.get("data", call_args.get("updates", call_args)))
                call_failed = False
                res = None
                try:
                    if inspect.iscoroutinefunction(m_fn):
                        res = asyncio.run(m_fn(**call_args))
                    else:
                        res = m_fn(**call_args)
                except (ValueError, PermissionError):
                    call_failed = True
                except Exception:
                    call_failed = True

                post_call_snap = _snapshot_obj(instance)
                applied_fields = [k for k in post_call_snap if post_call_snap.get(k) != pre_call_snap.get(k)]

                if isinstance(inv, TransitionSpec):
                    role = getattr(principal, "role", "default") if principal else "default"
                    allowed = set(inv.allowed_fields.get(role, [])) if inv.allowed_fields else None
                    if inv.policy == TransactionPolicy.STRICT_ATOMIC:
                        if allowed is not None and isinstance(payload, dict):
                            unauthorized = set(payload.keys()) - allowed
                            if unauthorized and not call_failed:
                                return False
                        if call_failed:
                            is_eq, _ = _business_state_equal(pre_call_snap, post_call_snap)
                            if not is_eq:
                                return False
                    elif inv.policy == TransactionPolicy.SELECTIVE_DROP:
                        if allowed is not None and isinstance(payload, dict):
                            unauthorized = set(payload.keys()) - allowed
                            if any(post_call_snap.get(f) != pre_call_snap.get(f) for f in unauthorized):
                                return False

                    if not call_failed:
                        ctx = {
                            "self": instance,
                            "old": old_snap,
                            "principal": principal,
                            "applied_fields": applied_fields,
                            "payload": payload,
                            "result": res,
                        }
                        if not _eval_expr(inv.expression, ctx):
                            return False
                else:
                    if not _eval_expr(inv.expression, {"self": instance, "old": old_snap}):
                        return False
                    if getattr(inv, "check_idempotency", False) and not call_failed:
                        try:
                            repeat_args = copy.deepcopy(call_args)
                            if inspect.iscoroutinefunction(m_fn):
                                asyncio.run(m_fn(**repeat_args))
                            else:
                                m_fn(**repeat_args)
                            repeat_snap = _snapshot_obj(instance)
                            same_state, _ = _business_state_equal(post_call_snap, repeat_snap)
                            if not same_state:
                                return False
                        except (ValueError, PermissionError):
                            pass
            return True

        fn = getattr(module, inv.target_name, None)
        if fn is None:
            return False
        kwargs = _rehydrate_args(violation.counterexample.get("arguments", {}), fn)
        try:
            call_copy = copy.deepcopy(kwargs)
            res = asyncio.run(fn(**call_copy)) if inspect.iscoroutinefunction(fn) else fn(**call_copy)
        except ValueError:
            return True
        except Exception:
            return False
        if not _eval_expr(inv.expression, {"result": res, **kwargs}):
            return False
        if getattr(inv, "check_determinism", False):
            try:
                det_copy = copy.deepcopy(kwargs)
                res2 = asyncio.run(fn(**det_copy)) if inspect.iscoroutinefunction(fn) else fn(**det_copy)
                if res2 != res:
                    return False
            except ValueError:
                pass
        if getattr(inv, "check_idempotency", False):
            try:
                res_idem = _invoke_idempotent_second(fn, kwargs, res)
                if res_idem != res:
                    return False
            except (ValueError, TypeError):
                pass
        return True
    finally:
        sys.modules.pop(module.__name__, None)
