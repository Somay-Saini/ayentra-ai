"""Allow `python -m ayentra ...` to behave exactly like the `ayentra` console script."""

from __future__ import annotations

from ayentra.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
