from __future__ import annotations

import textwrap
import threading
import time
from pathlib import Path

from ayentra.contracts import InvariantSpec, invariant
from ayentra.concurrency import explore_async_interleavings, explore_interleavings
from ayentra.engine import run_verification_engine


def test_requires_and_domain_dsl_and_discrete_choices(tmp_path: Path) -> None:
    mod = tmp_path / "contracts_demo.py"
    mod.write_text(
        textwrap.dedent(
            """
            from decimal import Decimal
            from ayentra import domain, invariant, requires

            @requires("divisor > 0")
            @domain(divisor="int:0..50", amount="decimal:1.00..250.00")
            @invariant("result >= Decimal('0')")
            def split_amount(amount: Decimal, divisor: int) -> Decimal:
                return amount / Decimal(divisor)

            @domain(channel=("web", "mobile", "api"))
            @invariant("result in ('web', 'mobile', 'api')")
            def normalize_channel(channel: str) -> str:
                return channel
            """
        ),
        encoding="utf-8",
    )
    res = run_verification_engine(mod, seed_val=42, max_examples=50)
    assert res.violations == []
    assert len(res.invariants_checked) == 2


def test_advanced_typing_strategies_and_safe_builtins(tmp_path: Path) -> None:
    mod = tmp_path / "typed_demo.py"
    mod.write_text(
        textwrap.dedent(
            """
            from collections.abc import Mapping, Sequence
            from datetime import timedelta
            from typing import Annotated, NamedTuple, NewType, TypedDict
            from ayentra import invariant

            UserId = NewType("UserId", int)

            class OrderLine(NamedTuple):
                qty: int
                cents: int

            class LedgerEntry(TypedDict):
                account: str
                delta: int

            @invariant("implies(len(items) > 0, no_duplicates(items) or len(items) >= 1) and is_sorted(sorted(items))")
            def summarize_seq(items: Sequence[int], window: timedelta, uid: UserId) -> int:
                return len(items) + int(window.total_seconds() == window.total_seconds()) + int(uid) * 0

            @invariant("result >= 0")
            def process_entry(entry: LedgerEntry, line: OrderLine, tags: Mapping[str, int], age: Annotated[int, object()]) -> int:
                return abs(entry["delta"]) + abs(line.qty) + len(tags) + abs(age)
            """
        ),
        encoding="utf-8",
    )
    res = run_verification_engine(mod, seed_val=7, max_examples=40)
    assert res.violations == []


def test_idempotency_and_determinism_checks(tmp_path: Path) -> None:
    mod = tmp_path / "idem_det.py"
    mod.write_text(
        textwrap.dedent(
            """
            from ayentra import domain, invariant

            _COUNTER = 0

            @domain(text="str:1..10")
            @invariant("isinstance(result, str)", check_idempotency=True, check_determinism=True)
            def clean_tag(text: str) -> str:
                return text.strip().lower()

            @invariant("result >= 0", check_idempotency=True)
            def double_plus_one(x: int) -> int:
                return abs(x) + 1

            @invariant("result >= 0", check_determinism=True)
            def non_deterministic(x: int) -> int:
                global _COUNTER
                _COUNTER += 1
                return abs(x) + _COUNTER
            """
        ),
        encoding="utf-8",
    )
    res = run_verification_engine(mod, seed_val=42, max_examples=30)
    failing_targets = {v.failing_target for v in res.violations}
    assert "clean_tag" not in failing_targets
    assert "double_plus_one" in failing_targets
    assert "non_deterministic" in failing_targets


def test_async_toctou_race_detection_and_shrinking(tmp_path: Path) -> None:
    mod = tmp_path / "async_wallet.py"
    mod.write_text(
        textwrap.dedent(
            """
            import asyncio
            from ayentra import domain, invariant

            @invariant("self.balance >= 0", check_concurrency=True)
            class AsyncWallet:
                def __init__(self, balance: int = 10) -> None:
                    self.balance = balance

                @domain(amount=(1, 10))
                async def withdraw(self, amount: int) -> bool:
                    if amount <= 0:
                        return False
                    if self.balance >= amount:
                        await asyncio.sleep(0)
                        self.balance -= amount
                        return True
                    return False
            """
        ),
        encoding="utf-8",
    )
    res = run_verification_engine(mod, seed_val=42, max_examples=30)
    assert len(res.violations) == 1
    v = res.violations[0]
    assert v.verification_method == "Deterministic Asyncio Coroutine Interleaving Check"
    assert v.actual_state["after"]["balance"] < 0


def test_decimal_and_three_worker_concurrency_and_deadlock(tmp_path: Path) -> None:
    mod = tmp_path / "conc_edge.py"
    mod.write_text(
        textwrap.dedent(
            """
            import threading
            import time
            from decimal import Decimal
            from ayentra import invariant

            @invariant("self.balance >= Decimal('0')", check_concurrency=True)
            class DecimalVault:
                def __init__(self, balance: Decimal = Decimal("10.00")) -> None:
                    self.balance = balance

                def debit(self, amount: Decimal) -> bool:
                    if amount <= Decimal("0"):
                        return False
                    if self.balance >= amount:
                        time.sleep(0.002)
                        self.balance -= amount
                        return True
                    return False

            @invariant("0 <= self.allocated <= self.capacity", check_concurrency=True)
            class ThreeWayQuota:
                def __init__(self, capacity: int = 10) -> None:
                    self.capacity = capacity
                    self.allocated = 0

                def reserve(self, amount: int) -> bool:
                    if amount <= 0 or amount > 4:
                        return False
                    if self.allocated + amount <= self.capacity:
                        time.sleep(0.002)
                        self.allocated += amount
                        return True
                    return False
            """
        ),
        encoding="utf-8",
    )
    res = run_verification_engine(mod, seed_val=42, max_examples=30)
    targets = {v.failing_target.split(".")[0] for v in res.violations}
    assert "DecimalVault" in targets
    assert "ThreeWayQuota" in targets

    class DeadlockGate:
        def __init__(self) -> None:
            self._a = threading.Lock()
            self._b = threading.Lock()
            self.value = 1

        def step(self, n: int) -> None:
            self._a.acquire()
            time.sleep(0.05)
            self._b.acquire()
            self._b.release()
            self._a.release()

        def other(self, n: int) -> None:
            self._b.acquire()
            time.sleep(0.05)
            self._a.acquire()
            self._a.release()
            self._b.release()

    spec = InvariantSpec(
        expression="self.value >= 0",
        target_name="DeadlockGate",
        kind="class",
        lineno=1,
        filepath=__file__,
        check_concurrency=True,
    )
    dv, _ = explore_interleavings(DeadlockGate, [spec], seed_val=1, max_schedules=15)
    assert dv is not None
    assert "[DEADLOCK]" in dv.method_name
