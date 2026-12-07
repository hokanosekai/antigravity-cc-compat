#!/usr/bin/env python3
"""Zero-install CLI entrypoint for antigravity-cc-compat hooks."""

from __future__ import annotations

import sys
from pathlib import Path


def _main() -> int:
    src_dir = str(Path(__file__).resolve().parent.parent / "src")
    if not sys.path or sys.path[0] != src_dir:
        if src_dir in sys.path:
            sys.path.remove(src_dir)
        sys.path.insert(0, src_dir)
    from claude_compat.hooks import main

    return main()


if __name__ == "__main__":
    sys.exit(_main())
