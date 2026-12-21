#!/usr/bin/env python3
"""Extract the translatable strings of SysTrail and synchronize the locale catalogs.

Translatable strings are:

* string literals passed as first argument to ``tr()`` or ``N_()`` anywhere in ``systrail/``;
* ``label`` and ``description`` of every metric in the catalog (:mod:`systrail.core.catalog`);
* the literals passed to the shell function ``t`` in ``install.sh``, ``uninstall.sh``, ``load-and-start-systrail.sh`` and
  ``scripts/lib/*.sh`` (``t "Install Kokoro TTS (~{size} download)?" size="..."``): the
  installer loads the same catalogs. A shell key must be one double-quoted literal without
  expansion (``\"``, ``\$``, ``\\`` and ``\``` escapes are allowed and decoded); dynamic parts use
  ``{name}`` placeholders, like the Python keys. Comment lines are ignored;
* literal strings marked in the applets are not included (applets read already translated text
  from the state file).

Usage::

    python3 tools/extract_strings.py            # print statistics, list missing translations
    python3 tools/extract_strings.py --sync     # add missing keys (empty value) to every catalog,
                                                # drop obsolete ones, sort keys
    python3 tools/extract_strings.py --check    # exit 1 when a catalog is incomplete (CI)
    python3 tools/extract_strings.py --pot out.json   # write the list of source strings

Exit codes: 0 success, 1 incomplete catalogs with --check, 2 usage error or a shell key
with an expansion.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "systrail"
LOCALES = PACKAGE / "i18n" / "locales"
MARKERS = {"tr", "N_"}
SHELL_SCRIPTS = [ROOT / "install.sh", ROOT / "uninstall.sh", ROOT / "load-and-start-systrail.sh"]
SHELL_LIB = ROOT / "scripts" / "lib"
#: ``t "..."`` as a command word: preceded by start of line, a space, ``(`` or ``;``.
_SHELL_CALL = re.compile(r'(?:^|(?<=[\s(;|&]))t "((?:[^"\\]|\\.)*)"')
_SHELL_ESCAPE = re.compile(r'\\([\\"$`])')


def shell_files() -> List[Path]:
    """Shell sources scanned for ``t "..."`` literals."""
    return [p for p in SHELL_SCRIPTS if p.exists()] + sorted(SHELL_LIB.glob("*.sh"))


def _shell_literals(path: Path) -> Iterable[Tuple[int, str]]:
    """``(line number, raw literal)`` of every ``t "..."`` call outside comments."""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        for match in _SHELL_CALL.finditer(line):
            yield number, match.group(1)


def _has_expansion(raw: str) -> bool:
    """True when an unescaped ``$`` or backquote would make the key dynamic."""
    return bool(re.search(r'(?<!\\)(?:\\\\)*[$`]', raw))


def shell_strings() -> List[str]:
    """Message keys used by the shell scripts, decoded as bash would (sorted, unique)."""
    found: Set[str] = set()
    for path in shell_files():
        for _number, raw in _shell_literals(path):
            if raw.strip() and not _has_expansion(raw):
                found.add(_SHELL_ESCAPE.sub(r"\1", raw))
    return sorted(found)


def shell_problems() -> List[str]:
    """``file:line: literal`` for every ``t`` key containing a shell expansion (not allowed)."""
    problems = []
    for path in shell_files():
        for number, raw in _shell_literals(path):
            if _has_expansion(raw):
                problems.append(f"{path.relative_to(ROOT)}:{number}: {raw}")
    return problems


def _literal_calls(tree: ast.AST) -> Iterable[str]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if name in MARKERS:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.strip():
                yield first.value


def source_strings() -> List[str]:
    """Every translatable source string, sorted, without duplicates."""
    found: Set[str] = set()
    for path in sorted(PACKAGE.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        except SyntaxError as exc:  # pragma: no cover - the test suite would fail first
            raise SystemExit(f"{path}: {exc}")
        found.update(_literal_calls(tree))
    sys.path.insert(0, str(ROOT))
    from systrail.core.catalog import CATALOG  # noqa: E402
    for spec in CATALOG:
        found.add(spec.label)
        found.add(spec.description)
    found.update(shell_strings())
    return sorted(found)


def load_catalog(path: Path) -> Dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def save_catalog(path: Path, data: Dict[str, object]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sync", action="store_true", help="add missing keys, drop obsolete ones")
    parser.add_argument("--check", action="store_true", help="fail when a catalog is incomplete")
    parser.add_argument("--pot", type=Path, help="write the source strings as a JSON list")
    args = parser.parse_args(argv)

    problems = shell_problems()
    for problem in problems:
        print(f"error: shell message key with an expansion: {problem}", file=sys.stderr)
    if problems:
        return 2
    strings = source_strings()
    if args.pot:
        args.pot.write_text(json.dumps(strings, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(f"{len(strings)} translatable strings")
    incomplete = False
    for path in sorted(LOCALES.glob("*.json")):
        data = load_catalog(path)
        messages: Dict[str, str] = dict(data.get("messages", {}))
        missing = [s for s in strings if not messages.get(s)]
        obsolete = [k for k in messages if k not in strings]
        print(f"  {path.stem:8} {len(strings) - len(missing):4}/{len(strings)} translated, "
              f"{len(obsolete)} obsolete")
        if missing:
            incomplete = True
        if args.sync:
            data["messages"] = {s: messages.get(s, "") for s in strings}
            save_catalog(path, data)
    return 1 if (args.check and incomplete) else 0


if __name__ == "__main__":
    sys.exit(main())
