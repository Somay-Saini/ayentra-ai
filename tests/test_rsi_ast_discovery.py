from __future__ import annotations

import textwrap
from pathlib import Path

from ayentra.ast_analyzer import analyze_source


def test_ast_detectors_high_signal_risks(tmp_path: Path) -> None:
    src = tmp_path / "risky_service.py"
    src.write_text(
        textwrap.dedent(
            """
            import json
            import threading
            import time
            from datetime import datetime
            from decimal import Decimal

            async def stall_loop(x: int) -> int:
                time.sleep(0.1)
                return x

            def accumulate(items: list[int] = []) -> list[int]:
                items.append(1)
                return items

            def charge(amount: float) -> float:
                return amount * 1.1

            def parse_doc(raw: str) -> dict:
                return json.loads(raw)

            def lookup_user(cursor, user_id: str):
                return cursor.execute(f"SELECT * FROM users WHERE id = '{user_id}'")

            def stamped() -> datetime:
                return datetime.now()
            """
        ),
        encoding="utf-8",
    )
    res = analyze_source(src)
    categories = {s.category for s in res.suggestions}
    assert "async-concurrency" in categories
    assert "state-isolation" in categories
    assert "financial-precision" in categories
    assert "input-validation" in categories
    assert "security" in categories
    assert "time-safety" in categories
    sec = [s for s in res.suggestions if s.category == "security"][0]
    assert sec.severity == "critical"


def test_ast_recognizes_asyncio_lock_and_semaphore(tmp_path: Path) -> None:
    src = tmp_path / "safe_async.py"
    src.write_text(
        textwrap.dedent(
            """
            import asyncio

            class SafePool:
                def __init__(self) -> None:
                    self._lock = asyncio.Lock()
                    self.count = 10

                async def dec(self) -> None:
                    async with self._lock:
                        if self.count > 0:
                            self.count -= 1
            """
        ),
        encoding="utf-8",
    )
    res = analyze_source(src)
    assert res.has_lock_synchronization["SafePool"] is True
    assert not any(s.category == "concurrency" for s in res.suggestions)
