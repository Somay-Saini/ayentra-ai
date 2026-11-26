from __future__ import annotations

import asyncio
from decimal import Decimal
import enum
import inspect
import random
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal, Optional, Union, get_args, get_origin

from ayentra.contracts import InvariantSpec, TransitionSpec


@dataclass
class InterleavingViolation:
    invariant: InvariantSpec | TransitionSpec
    method_name: str
    thread_calls: list[dict[str, Any]]
    trace_steps: list[str]
    state_before: dict[str, Any]
    state_after: dict[str, Any]
    seed: int
    schedules_evaluated: int


CandidatePair = tuple[str, Callable[..., Any], tuple[Any, ...], str, Callable[..., Any], tuple[Any, ...]]


def _snapshot_state(instance: Any) -> dict[str, Any]:
    snap: dict[str, Any] = {}
    for k, v in vars(instance).items():
        if k.startswith("_"):
            continue
        if isinstance(v, enum.Enum):
            snap[k] = v.value
        elif isinstance(v, Decimal):
            snap[k] = str(v)
        elif isinstance(v, (int, float, str, bool)):
            snap[k] = v
        elif isinstance(v, (list, tuple, set)):
            snap[k] = list(v)
        elif isinstance(v, dict):
            snap[k] = dict(v)
    return snap


def _eval_invariant(expr: str, instance: Any) -> bool:
    from ayentra.engine import StateSnapshot, _eval_expr
    snap = _snapshot_state(instance)
    return _eval_expr(expr, {"self": instance, "old": StateSnapshot(snap), "applied_fields": list(snap.keys())})


def _probe_capacity(cls: type) -> int:
    probe_instance = _instantiate_default(cls)
    for attr in ("capacity", "available", "initial_total", "limit", "balance", "stock"):
        if hasattr(probe_instance, attr):
            val = getattr(probe_instance, attr)
            if isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
                return max(2, int(val))
    return 10


def explore_interleavings(
    cls: type,
    invariants: list[InvariantSpec | TransitionSpec],
    *,
    seed_val: int = 42,
    max_schedules: int = 40,
) -> tuple[InterleavingViolation | None, int]:
    """
    Explore concurrent thread schedules using barrier-synchronized worker threads
    and sys.settrace line-level preemption to expose unprotected TOCTOU race conditions,
    deadlocks, 3-worker contention races, and intermediate dirty reads.
    """
    rng = random.Random(seed_val)
    public_methods = [
        (name, fn)
        for name, fn in inspect.getmembers(cls, predicate=inspect.isfunction)
        if not name.startswith("_") and not inspect.iscoroutinefunction(fn)
    ]
    if not public_methods:
        return None, 0

    target_file = inspect.getsourcefile(cls) or ""
    schedules_run = 0

    candidate_pairs = _build_candidate_pairs(cls, public_methods, rng, max_schedules)

    for m1, fn1, args1, m2, fn2, args2 in candidate_pairs:
        schedules_run += 1
        violation = _run_single_interleaving(
            cls, m1, fn1, args1, m2, fn2, args2, invariants, target_file, seed_val, schedules_run
        )
        if violation is not None:
            if "[DEADLOCK]" in violation.method_name or "[DIRTY_READ]" in violation.method_name:
                return violation, schedules_run
            shrunk = _shrink_interleaving(
                cls, m1, fn1, args1, m2, fn2, args2, invariants, target_file, seed_val, schedules_run
            )
            return shrunk or violation, schedules_run

    # Pass 2: 3-worker contention pass for 3-way oversubscription races
    cap = _probe_capacity(cls)
    third_plus_one = max(1, (cap // 3) + 1)
    callable_methods = [
        (name, fn)
        for name, fn in public_methods
        if len([p for p in inspect.signature(fn).parameters.values() if p.name != "self"]) >= 1
    ]
    for m_name, fn in callable_methods[:4]:
        schedules_run += 1
        args_3 = _build_args_for_fn(fn, third_plus_one)
        v3 = _run_three_thread_interleaving(
            cls, m_name, fn, args_3, invariants, target_file, seed_val, schedules_run
        )
        if v3 is not None:
            return v3, schedules_run

    return None, schedules_run


def _is_numeric_param(param: inspect.Parameter) -> bool:
    ann = param.annotation
    if ann in (int, "int", float, "float", Decimal, "Decimal", "decimal.Decimal", inspect.Parameter.empty):
        return True
    if isinstance(ann, str):
        low = ann.lower()
        if any(t in low for t in ("str", "bool", "dict", "list", "set", "tuple")):
            return False
        return "int" in low or "float" in low or "decimal" in low
    return False


def _default_arg_for_param(param: inspect.Parameter, is_primary: bool, primary_val: int) -> Any:
    if param.default is not inspect.Parameter.empty and not is_primary:
        return param.default
    ann = param.annotation
    p_name = param.name.lower()
    if ann in (str, "str") or (isinstance(ann, str) and "str" in ann.lower()):
        return "k"
    if ann in (bool, "bool") or (isinstance(ann, str) and "bool" in ann.lower()):
        return True
    if ann in (Decimal, "Decimal", "decimal.Decimal") or (isinstance(ann, str) and "decimal" in ann.lower()):
        return Decimal(str(primary_val)) if is_primary else Decimal("1.00")
    if ann in (float, "float") or (isinstance(ann, str) and "float" in ann.lower()):
        return float(primary_val) if is_primary else 1.0
    if ann in (list, "list") or (isinstance(ann, str) and "list" in ann.lower()):
        return [primary_val]
    if (
        ann in (dict, "dict")
        or (isinstance(ann, str) and "dict" in ann.lower())
        or p_name in ("payload", "updates", "data", "body")
    ):
        return {"status": "VERIFIED", "reward_usd": primary_val * 10, "k": primary_val}
    return primary_val if is_primary else 1


def _build_args_for_fn(fn: Callable[..., Any], primary_val: int) -> tuple[Any, ...]:
    sig = inspect.signature(fn)
    params = [p for p in sig.parameters.values() if p.name != "self"]
    primary_idx = 0
    for idx, p in enumerate(params):
        if _is_numeric_param(p):
            primary_idx = idx
            break
    return tuple(_default_arg_for_param(p, idx == primary_idx, primary_val) for idx, p in enumerate(params))


def _build_candidate_pairs(
    cls: type,
    public_methods: list[tuple[str, Callable[..., Any]]],
    rng: random.Random,
    max_schedules: int,
) -> list[CandidatePair]:
    cap = _probe_capacity(cls)

    pairs: list[CandidatePair] = []
    half_plus_one = (cap // 2) + 1
    callable_methods: list[tuple[str, Callable[..., Any]]] = []
    reader_methods: list[tuple[str, Callable[..., Any]]] = []

    for name, fn in public_methods:
        sig = inspect.signature(fn)
        params = [p for p in sig.parameters.values() if p.name != "self"]
        if len(params) >= 1:
            callable_methods.append((name, fn))
            pairs.append((name, fn, _build_args_for_fn(fn, half_plus_one), name, fn, _build_args_for_fn(fn, half_plus_one)))
            pairs.append((name, fn, _build_args_for_fn(fn, cap), name, fn, _build_args_for_fn(fn, 1)))
            pairs.append((name, fn, _build_args_for_fn(fn, max(1, cap - 1)), name, fn, _build_args_for_fn(fn, 2)))
        else:
            reader_methods.append((name, fn))

    if reader_methods and callable_methods:
        for m_mut, fn_mut in callable_methods:
            for m_read, fn_read in reader_methods:
                pairs.append((m_mut, fn_mut, _build_args_for_fn(fn_mut, half_plus_one), m_read, fn_read, ()))
                pairs.append((m_mut, fn_mut, _build_args_for_fn(fn_mut, cap), m_read, fn_read, ()))

    if len(callable_methods) >= 2:
        for i, (m_a, fn_a) in enumerate(callable_methods):
            for j, (m_b, fn_b) in enumerate(callable_methods):
                if i == j:
                    continue
                pairs.append((m_a, fn_a, _build_args_for_fn(fn_a, half_plus_one), m_b, fn_b, _build_args_for_fn(fn_b, half_plus_one)))
                pairs.append((m_a, fn_a, _build_args_for_fn(fn_a, cap), m_b, fn_b, _build_args_for_fn(fn_b, half_plus_one)))

    while len(pairs) < max_schedules and callable_methods:
        m_a, fn_a = rng.choice(callable_methods)
        m_b, fn_b = rng.choice(callable_methods)
        a1 = rng.randint(1, max(2, cap))
        a2 = rng.randint(1, max(2, cap))
        pairs.append((m_a, fn_a, _build_args_for_fn(fn_a, a1), m_b, fn_b, _build_args_for_fn(fn_b, a2)))

    return pairs[:max_schedules]


def _instantiate_default(cls: type) -> Any:
    sig = inspect.signature(cls.__init__)
    cls_ns = getattr(sys.modules.get(cls.__module__), "__dict__", None)
    kwargs: dict[str, Any] = {}
    for name, param in sig.parameters.items():
        if name == "self":
            continue
        if param.default is not inspect.Parameter.empty:
            kwargs[name] = param.default
        elif param.annotation in (int, "int"):
            kwargs[name] = 10
        elif param.annotation in (float, "float"):
            kwargs[name] = 10.0
        elif param.annotation in (Decimal, "Decimal", "decimal.Decimal"):
            kwargs[name] = Decimal("10.00")
        elif param.annotation in (str, "str"):
            kwargs[name] = "k"
        elif param.annotation in (bool, "bool"):
            kwargs[name] = True
        elif param.annotation in (list, "list"):
            kwargs[name] = []
        elif param.annotation in (dict, "dict"):
            kwargs[name] = {}
        elif param.annotation in (set, "set"):
            kwargs[name] = set()
        else:
            origin = get_origin(param.annotation)
            args = get_args(param.annotation)
            if origin is Literal and args:
                kwargs[name] = args[0]
            elif origin in (Union, type(int | str)) and type(None) in args:
                kwargs[name] = None
            elif isinstance(param.annotation, type) and issubclass(param.annotation, enum.Enum):
                members = list(param.annotation)
                kwargs[name] = members[0] if members else 10
            elif param.annotation is inspect.Parameter.empty:
                kwargs[name] = 10
            else:
                from ayentra.engine import _default_value_for_annotation

                kwargs[name] = _default_value_for_annotation(param.annotation, name, ns=cls_ns)
    return cls(**kwargs)


def _format_call(method_name: str, fn: Callable[..., Any], args: tuple[Any, ...]) -> str:
    sig = inspect.signature(fn)
    param_names = [p.name for p in sig.parameters.values() if p.name != "self"]
    parts = [
        f"{param_names[i]}={val!r}" if i < len(param_names) else repr(val)
        for i, val in enumerate(args)
    ]
    return f"{method_name}({', '.join(parts)})"


def _run_single_interleaving(
    cls: type,
    method_a: str,
    fn_a: Callable[..., Any],
    args_a: Any,
    method_b: Any = None,
    fn_b: Any = None,
    args_b: Any = None,
    invariants: list[InvariantSpec | TransitionSpec] | None = None,
    target_file: str = "",
    seed_val: int = 42,
    schedules_run: int = 1,
) -> InterleavingViolation | None:
    if invariants is None and isinstance(method_b, list):
        orig_arg1 = args_a
        orig_arg2 = method_b
        invariants = fn_b
        target_file = str(args_b or "")
        method_b = method_a
        fn_b = fn_a
        args_a = (orig_arg1,) if not isinstance(orig_arg1, tuple) else orig_arg1
        args_b = (orig_arg2,) if not isinstance(orig_arg2, tuple) else orig_arg2

    tup_a = (args_a,) if not isinstance(args_a, tuple) else args_a
    tup_b = (args_b,) if not isinstance(args_b, tuple) else args_b
    invs = invariants or []

    instance = _instantiate_default(cls)
    state_before = _snapshot_state(instance)
    barrier = threading.Barrier(2)
    trace_log: list[tuple[float, str]] = []
    trace_lock = threading.Lock()
    dirty_read_hit: dict[str, Any] = {}
    is_reader_b = method_b != method_a and len(tup_b) == 0

    def make_tracer(thread_label: str, m_name: str) -> Any:
        def tracer(frame: Any, event: str, _arg: Any) -> Any:
            if event == "line" and frame.f_code.co_filename == target_file:
                lineno = frame.f_lineno
                with trace_lock:
                    trace_log.append((time.perf_counter(), f"{thread_label} -> {m_name}() line {lineno}"))
                time.sleep(0.0015)
            return tracer

        return tracer

    def worker(thread_label: str, m_name: str, call_args: tuple[Any, ...], check_dirty: bool = False) -> None:
        try:
            barrier.wait(timeout=2.0)
        except threading.BrokenBarrierError:
            return
        sys.settrace(make_tracer(thread_label, m_name))
        try:
            getattr(instance, m_name)(*call_args)
            if check_dirty:
                for inv in invs:
                    try:
                        if not _eval_invariant(inv.expression, instance):
                            dirty_read_hit["inv"] = inv
                            dirty_read_hit["snap"] = _snapshot_state(instance)
                            break
                    except Exception:
                        pass
        except (ValueError, PermissionError):
            pass
        finally:
            sys.settrace(None)

    t1 = threading.Thread(target=worker, args=("Thread-1", method_a, tup_a, False), daemon=True)
    t2 = threading.Thread(target=worker, args=("Thread-2", method_b, tup_b, is_reader_b), daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=3.0)
    t2.join(timeout=3.0)

    state_after = _snapshot_state(instance)
    label_method = method_a if method_a == method_b else f"{method_a}+{method_b}"
    ordered_steps = [msg for _, msg in sorted(trace_log, key=lambda x: x[0])]

    if t1.is_alive() or t2.is_alive():
        deadlock_steps = ordered_steps[:10] + [
            f"DEADLOCK: Thread-1 alive={t1.is_alive()}, Thread-2 alive={t2.is_alive()} after 3.0s timeout"
        ]
        return InterleavingViolation(
            invariant=invs[0],
            method_name=f"{label_method} [DEADLOCK]",
            thread_calls=[
                {"thread": "Thread-1", "call": _format_call(method_a, fn_a, tup_a)},
                {"thread": "Thread-2", "call": _format_call(method_b, fn_b, tup_b)},
            ],
            trace_steps=deadlock_steps,
            state_before=state_before,
            state_after=state_after,
            seed=seed_val,
            schedules_evaluated=schedules_run,
        )

    for inv in invs:
        try:
            ok = _eval_invariant(inv.expression, instance)
        except Exception:
            ok = False
        if not ok:
            return InterleavingViolation(
                invariant=inv,
                method_name=label_method,
                thread_calls=[
                    {"thread": "Thread-1", "call": _format_call(method_a, fn_a, tup_a)},
                    {"thread": "Thread-2", "call": _format_call(method_b, fn_b, tup_b)},
                ],
                trace_steps=ordered_steps[:12],
                state_before=state_before,
                state_after=state_after,
                seed=seed_val,
                schedules_evaluated=schedules_run,
            )

    if dirty_read_hit:
        return InterleavingViolation(
            invariant=dirty_read_hit["inv"],
            method_name=f"{label_method} [DIRTY_READ]",
            thread_calls=[
                {"thread": "Thread-1", "call": _format_call(method_a, fn_a, tup_a)},
                {"thread": "Thread-2", "call": _format_call(method_b, fn_b, tup_b)},
            ],
            trace_steps=(ordered_steps[:10] + ["DIRTY_READ: mid-flight reader observed violated invariant"]),
            state_before=state_before,
            state_after=dirty_read_hit.get("snap", state_after),
            seed=seed_val,
            schedules_evaluated=schedules_run,
        )
    return None


def _run_three_thread_interleaving(
    cls: type,
    method_name: str,
    fn: Callable[..., Any],
    args: tuple[Any, ...],
    invariants: list[InvariantSpec | TransitionSpec],
    target_file: str,
    seed_val: int,
    schedules_run: int,
) -> InterleavingViolation | None:
    instance = _instantiate_default(cls)
    state_before = _snapshot_state(instance)
    barrier = threading.Barrier(3)
    trace_log: list[tuple[float, str]] = []
    trace_lock = threading.Lock()

    def make_tracer(thread_label: str) -> Any:
        def tracer(frame: Any, event: str, _arg: Any) -> Any:
            if event == "line" and frame.f_code.co_filename == target_file:
                lineno = frame.f_lineno
                with trace_lock:
                    trace_log.append((time.perf_counter(), f"{thread_label} -> {method_name}() line {lineno}"))
                time.sleep(0.001)
            return tracer

        return tracer

    def worker(thread_label: str) -> None:
        try:
            barrier.wait(timeout=2.0)
        except threading.BrokenBarrierError:
            return
        sys.settrace(make_tracer(thread_label))
        try:
            getattr(instance, method_name)(*args)
        except (ValueError, PermissionError):
            pass
        finally:
            sys.settrace(None)

    threads = [threading.Thread(target=worker, args=(f"Thread-{idx}",), daemon=True) for idx in (1, 2, 3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.0)

    state_after = _snapshot_state(instance)
    ordered_steps = [msg for _, msg in sorted(trace_log, key=lambda x: x[0])]
    if any(t.is_alive() for t in threads):
        return InterleavingViolation(
            invariant=invariants[0],
            method_name=f"{method_name} [DEADLOCK]",
            thread_calls=[
                {"thread": f"Thread-{idx}", "call": _format_call(method_name, fn, args)} for idx in (1, 2, 3)
            ],
            trace_steps=ordered_steps[:10] + ["DEADLOCK: 3-worker contention timed out after 3.0s"],
            state_before=state_before,
            state_after=state_after,
            seed=seed_val,
            schedules_evaluated=schedules_run,
        )

    for inv in invariants:
        try:
            ok = _eval_invariant(inv.expression, instance)
        except Exception:
            ok = False
        if not ok:
            return InterleavingViolation(
                invariant=inv,
                method_name=method_name,
                thread_calls=[
                    {"thread": f"Thread-{idx}", "call": _format_call(method_name, fn, args)} for idx in (1, 2, 3)
                ],
                trace_steps=ordered_steps[:12],
                state_before=state_before,
                state_after=state_after,
                seed=seed_val,
                schedules_evaluated=schedules_run,
            )
    return None


def _shrink_interleaving(
    cls: type,
    method_a: str,
    fn_a: Callable[..., Any],
    args_a: tuple[Any, ...],
    method_b: str,
    fn_b: Callable[..., Any],
    args_b: tuple[Any, ...],
    invariants: list[InvariantSpec | TransitionSpec],
    target_file: str,
    seed_val: int,
    schedules_run: int,
) -> InterleavingViolation | None:
    idx_a = next((i for i, v in enumerate(args_a) if isinstance(v, (int, Decimal)) and not isinstance(v, bool)), None)
    idx_b = next((i for i, v in enumerate(args_b) if isinstance(v, (int, Decimal)) and not isinstance(v, bool)), None)
    if idx_a is None or idx_b is None:
        return None
    val_a, val_b = args_a[idx_a], args_b[idx_b]
    use_dec = isinstance(val_a, Decimal) or isinstance(val_b, Decimal)
    arg1, arg2 = max(1, int(val_a)), max(1, int(val_b))
    for total in range(2, min(arg1 + arg2 + 1, 64)):
        for cand1 in range(1, total):
            cand2 = total - cand1
            list_a = list(args_a)
            list_b = list(args_b)
            list_a[idx_a] = Decimal(str(cand1)) if isinstance(val_a, Decimal) else cand1
            list_b[idx_b] = Decimal(str(cand2)) if isinstance(val_b, Decimal) else cand2
            if use_dec and not isinstance(list_a[idx_a], Decimal) and isinstance(val_a, Decimal):
                list_a[idx_a] = Decimal(str(cand1))
            res = _run_single_interleaving(
                cls, method_a, fn_a, tuple(list_a), method_b, fn_b, tuple(list_b), invariants, target_file, seed_val, schedules_run
            )
            if res is not None:
                return res
    return None


def _run_async_interleaving(
    cls: type,
    method_a: str,
    fn_a: Callable[..., Any],
    args_a: tuple[Any, ...],
    method_b: str,
    fn_b: Callable[..., Any],
    args_b: tuple[Any, ...],
    invariants: list[InvariantSpec | TransitionSpec],
    seed_val: int,
    schedules_run: int,
) -> InterleavingViolation | None:
    instance = _instantiate_default(cls)
    state_before = _snapshot_state(instance)
    trace_steps: list[str] = []

    async def _runner() -> None:
        gate = asyncio.Event()

        async def task_worker(label: str, m_name: str, fn: Callable[..., Any], call_args: tuple[Any, ...]) -> None:
            await gate.wait()
            trace_steps.append(f"{label} -> {m_name}{call_args!r} start")
            try:
                m_bound = getattr(instance, m_name)
                if inspect.iscoroutinefunction(fn):
                    await m_bound(*call_args)
                else:
                    m_bound(*call_args)
            except (ValueError, PermissionError):
                pass
            trace_steps.append(f"{label} -> {m_name}() done")

        t1 = asyncio.create_task(task_worker("Task-1", method_a, fn_a, args_a))
        t2 = asyncio.create_task(task_worker("Task-2", method_b, fn_b, args_b))
        await asyncio.sleep(0)
        gate.set()
        await asyncio.wait_for(asyncio.gather(t1, t2), timeout=3.0)

    try:
        asyncio.run(_runner())
    except asyncio.TimeoutError:
        label_method = method_a if method_a == method_b else f"{method_a}+{method_b}"
        return InterleavingViolation(
            invariant=invariants[0],
            method_name=f"{label_method} [DEADLOCK]",
            thread_calls=[
                {"task": "Task-1", "call": _format_call(method_a, fn_a, args_a)},
                {"task": "Task-2", "call": _format_call(method_b, fn_b, args_b)},
            ],
            trace_steps=trace_steps[:10] + ["DEADLOCK: asyncio tasks timed out after 3.0s"],
            state_before=state_before,
            state_after=_snapshot_state(instance),
            seed=seed_val,
            schedules_evaluated=schedules_run,
        )

    state_after = _snapshot_state(instance)
    label_method = method_a if method_a == method_b else f"{method_a}+{method_b}"
    for inv in invariants:
        try:
            ok = _eval_invariant(inv.expression, instance)
        except Exception:
            ok = False
        if not ok:
            return InterleavingViolation(
                invariant=inv,
                method_name=label_method,
                thread_calls=[
                    {"task": "Task-1", "call": _format_call(method_a, fn_a, args_a)},
                    {"task": "Task-2", "call": _format_call(method_b, fn_b, args_b)},
                ],
                trace_steps=trace_steps[:12],
                state_before=state_before,
                state_after=state_after,
                seed=seed_val,
                schedules_evaluated=schedules_run,
            )
    return None


def _run_three_async_interleaving(
    cls: type,
    method_name: str,
    fn: Callable[..., Any],
    args: tuple[Any, ...],
    invariants: list[InvariantSpec | TransitionSpec],
    seed_val: int,
    schedules_run: int,
) -> InterleavingViolation | None:
    instance = _instantiate_default(cls)
    state_before = _snapshot_state(instance)
    trace_steps: list[str] = []

    async def _runner() -> None:
        gate = asyncio.Event()

        async def task_worker(label: str) -> None:
            await gate.wait()
            trace_steps.append(f"{label} -> {method_name}{args!r} start")
            try:
                m_bound = getattr(instance, method_name)
                if inspect.iscoroutinefunction(fn):
                    await m_bound(*args)
                else:
                    m_bound(*args)
            except (ValueError, PermissionError):
                pass
            trace_steps.append(f"{label} -> {method_name}() done")

        tasks = [asyncio.create_task(task_worker(f"Task-{idx}")) for idx in (1, 2, 3)]
        await asyncio.sleep(0)
        gate.set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=3.0)

    try:
        asyncio.run(_runner())
    except asyncio.TimeoutError:
        return InterleavingViolation(
            invariant=invariants[0],
            method_name=f"{method_name} [DEADLOCK]",
            thread_calls=[{"task": f"Task-{idx}", "call": _format_call(method_name, fn, args)} for idx in (1, 2, 3)],
            trace_steps=trace_steps[:10] + ["DEADLOCK: 3-task asyncio contention timed out"],
            state_before=state_before,
            state_after=_snapshot_state(instance),
            seed=seed_val,
            schedules_evaluated=schedules_run,
        )

    state_after = _snapshot_state(instance)
    for inv in invariants:
        try:
            ok = _eval_invariant(inv.expression, instance)
        except Exception:
            ok = False
        if not ok:
            return InterleavingViolation(
                invariant=inv,
                method_name=method_name,
                thread_calls=[{"task": f"Task-{idx}", "call": _format_call(method_name, fn, args)} for idx in (1, 2, 3)],
                trace_steps=trace_steps[:12],
                state_before=state_before,
                state_after=state_after,
                seed=seed_val,
                schedules_evaluated=schedules_run,
            )
    return None


def _shrink_async_interleaving(
    cls: type,
    method_a: str,
    fn_a: Callable[..., Any],
    args_a: tuple[Any, ...],
    method_b: str,
    fn_b: Callable[..., Any],
    args_b: tuple[Any, ...],
    invariants: list[InvariantSpec | TransitionSpec],
    seed_val: int,
    schedules_run: int,
) -> InterleavingViolation | None:
    idx_a = next((i for i, v in enumerate(args_a) if isinstance(v, (int, Decimal)) and not isinstance(v, bool)), None)
    idx_b = next((i for i, v in enumerate(args_b) if isinstance(v, (int, Decimal)) and not isinstance(v, bool)), None)
    if idx_a is None or idx_b is None:
        return None
    val_a, val_b = args_a[idx_a], args_b[idx_b]
    arg1, arg2 = max(1, int(val_a)), max(1, int(val_b))
    for total in range(2, min(arg1 + arg2 + 1, 64)):
        for cand1 in range(1, total):
            cand2 = total - cand1
            list_a = list(args_a)
            list_b = list(args_b)
            list_a[idx_a] = Decimal(str(cand1)) if isinstance(val_a, Decimal) else cand1
            list_b[idx_b] = Decimal(str(cand2)) if isinstance(val_b, Decimal) else cand2
            res = _run_async_interleaving(
                cls, method_a, fn_a, tuple(list_a), method_b, fn_b, tuple(list_b), invariants, seed_val, schedules_run
            )
            if res is not None:
                return res
    return None


def explore_async_interleavings(
    cls: type,
    invariants: list[InvariantSpec | TransitionSpec],
    *,
    seed_val: int = 42,
    max_schedules: int = 40,
) -> tuple[InterleavingViolation | None, int]:
    """
    Explore concurrent asyncio coroutine task schedules across `await` suspension points
    to expose unprotected async TOCTOU race conditions and task contention bugs.
    """
    rng = random.Random(seed_val)
    public_methods = [
        (name, fn)
        for name, fn in inspect.getmembers(cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    ]
    async_methods = [(name, fn) for name, fn in public_methods if inspect.iscoroutinefunction(fn)]
    if not async_methods:
        return None, 0

    schedules_run = 0
    candidate_pairs = _build_candidate_pairs(cls, async_methods, rng, max_schedules)

    for m1, fn1, args1, m2, fn2, args2 in candidate_pairs:
        schedules_run += 1
        violation = _run_async_interleaving(
            cls, m1, fn1, args1, m2, fn2, args2, invariants, seed_val, schedules_run
        )
        if violation is not None:
            if "[DEADLOCK]" in violation.method_name:
                return violation, schedules_run
            shrunk = _shrink_async_interleaving(
                cls, m1, fn1, args1, m2, fn2, args2, invariants, seed_val, schedules_run
            )
            return shrunk or violation, schedules_run

    cap = _probe_capacity(cls)
    third_plus_one = max(1, (cap // 3) + 1)
    callable_async = [
        (name, fn)
        for name, fn in async_methods
        if len([p for p in inspect.signature(fn).parameters.values() if p.name != "self"]) >= 1
    ]
    for m_name, fn in callable_async[:4]:
        schedules_run += 1
        args_3 = _build_args_for_fn(fn, third_plus_one)
        v3 = _run_three_async_interleaving(cls, m_name, fn, args_3, invariants, seed_val, schedules_run)
        if v3 is not None:
            return v3, schedules_run

    return None, schedules_run
