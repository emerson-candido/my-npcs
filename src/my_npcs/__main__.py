"""Allow running the package via `python -m my_npcs`."""

from __future__ import annotations

from my_npcs.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
