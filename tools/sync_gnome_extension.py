#!/usr/bin/env python3
"""Copy the SHARED blocks of the GNOME 45+ extension into the legacy (GNOME 40-44) one.

Both ``extension.js`` files differ only by their imports and their extension class; the
drawing code and the panel indicator live between ``// ---- BEGIN SHARED ...`` and
``// ---- END SHARED ...`` markers. Edit them in ``systrail@systrail.local/extension.js`` and
run ``python3 tools/sync_gnome_extension.py`` (``--check`` exits 1 when the files differ;
``tests/test_ui_applets.py`` performs the same check).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "systrail" / "applets" / "gnome"
MODERN = ROOT / "systrail@systrail.local" / "extension.js"
LEGACY = ROOT / "legacy" / "systrail@systrail.local" / "extension.js"
BLOCK = re.compile(r"// ---- BEGIN SHARED (?P<name>[A-Z]+).*?// ---- END SHARED (?P=name) ----\n",
                   re.S)


def blocks(text: str) -> dict:
    """Shared blocks of ``text`` by name (``DRAWING``, ``INDICATOR``)."""
    return {m.group("name"): m.group(0) for m in BLOCK.finditer(text)}


def main(argv: list) -> int:
    modern = MODERN.read_text(encoding="utf-8")
    legacy = LEGACY.read_text(encoding="utf-8")
    source = blocks(modern)
    target = blocks(legacy)
    if set(source) != set(target) or not source:
        print(f"shared block names differ: {sorted(source)} vs {sorted(target)}", file=sys.stderr)
        return 1
    if "--check" in argv:
        differ = [name for name in source if source[name] != target[name]]
        for name in differ:
            print(f"{LEGACY}: shared block {name} differs", file=sys.stderr)
        return 1 if differ else 0
    updated = BLOCK.sub(lambda m: source[m.group("name")], legacy)
    if updated != legacy:
        LEGACY.write_text(updated, encoding="utf-8")
        print(f"updated {LEGACY}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
