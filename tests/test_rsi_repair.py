from __future__ import annotations

import ast
import textwrap
from pathlib import Path

from ayentra.engine import run_verification_engine
from ayentra.repair import generate_and_verify_patch, generate_and_verify_patches


def test_async_concurrency_lock_repair_passes_3_gate_sandbox(tmp_path: Path) -> None:
    target = tmp_path / "async_pool.py"
    target.write_text(
        textwrap.dedent(
            """
            import asyncio
            from ayentra import domain, invariant

            @invariant("0 <= self.allocated <= self.capacity", check_concurrency=True)
            class AsyncPool:
                def __init__(self, capacity: int = 10) -> None:
                    self.capacity = capacity
                    self.allocated = 0

                @domain(amount=(1, 10))
                async def acquire(self, amount: int) -> bool:
                    if self.allocated + amount <= self.capacity:
                        await asyncio.sleep(0)
                        self.allocated += amount
                        return True
                    return False
            """
        ),
        encoding="utf-8",
    )
    engine_res = run_verification_engine(target, seed_val=42, max_examples=30)
    assert len(engine_res.violations) == 1
    patch_res = generate_and_verify_patch(target, engine_res.violations[0], max_examples=30)
    assert patch_res.is_verified, patch_res.unified_diff
    assert "asyncio.Lock()" in patch_res.patched_source
    assert "async with self._async_lock" in patch_res.patched_source
    assert "threading.Lock()" not in patch_res.patched_source
    assert patch_res.lines_added > 0


def test_function_guard_import_hygiene_and_nested_return_wrap(tmp_path: Path) -> None:
    target = tmp_path / "pricing.py"
    target.write_text(
        textwrap.dedent(
            '''
            """Pricing helpers."""
            from __future__ import annotations

            from ayentra import invariant

            @invariant("result >= 0")
            def safe_discount(price: int, flag: bool) -> int:
                if flag:
                    return price - 10
                return price
            '''
        ),
        encoding="utf-8",
    )
    engine_res = run_verification_engine(target, seed_val=42, max_examples=40)
    assert len(engine_res.violations) == 1
    patch_res = generate_and_verify_patch(target, engine_res.violations[0], max_examples=40)
    assert patch_res.is_verified
    assert "import uuid" not in patch_res.patched_source
    tree = ast.parse(patch_res.patched_source)
    # Module docstring must remain statement 0, and __future__ import must stay ahead of math import
    assert isinstance(tree.body[0], ast.Expr)
    assert isinstance(tree.body[1], ast.ImportFrom) and tree.body[1].module == "__future__"


def test_atomic_rollback_repair_on_split_commit(tmp_path: Path) -> None:
    target = tmp_path / "refund.py"
    target.write_text(
        textwrap.dedent(
            """
            from ayentra import TransactionPolicy, domain, transition_invariant

            @transition_invariant("self.refunded >= 0 and self.balance >= 0", policy=TransactionPolicy.STRICT_ATOMIC)
            class RefundLedger:
                def __init__(self, balance: int = 100) -> None:
                    self.balance = balance
                    self.refunded = 0

                @domain(amount=(1, 200))
                def refund(self, amount: int) -> None:
                    self.refunded += amount
                    if amount > self.balance:
                        raise ValueError("insufficient balance")
                    self.balance -= amount
            """
        ),
        encoding="utf-8",
    )
    engine_res = run_verification_engine(target, seed_val=42, max_examples=40)
    assert len(engine_res.violations) == 1
    patch_res = generate_and_verify_patch(target, engine_res.violations[0], max_examples=40)
    assert patch_res.is_verified
    assert "Atomic Snapshot & Rollback" in patch_res.repair_strategy
    assert "copy.deepcopy" in patch_res.patched_source


def test_decimal_zero_division_and_multi_patch_iterative(tmp_path: Path) -> None:
    target = tmp_path / "ratios.py"
    target.write_text(
        textwrap.dedent(
            """
            from decimal import Decimal
            from ayentra import domain, invariant

            @invariant("result >= Decimal('0')")
            @domain(total="decimal:0.00..100.00", count="decimal:0.00..10.00")
            def unit_cost(total: Decimal, count: Decimal) -> Decimal:
                return total / count

            @invariant("result >= 0")
            @domain(a=(0, 100), b=(0, 10))
            def int_ratio(a: int, b: int) -> int:
                return a // b
            """
        ),
        encoding="utf-8",
    )
    engine_res = run_verification_engine(target, seed_val=42, max_examples=40)
    assert len(engine_res.violations) == 2
    patches = generate_and_verify_patches(target, engine_res.violations, max_examples=40)
    assert len(patches) == 2
    assert all(p.is_verified for p in patches)
