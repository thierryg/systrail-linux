# Contributing to SysTrail

Thank you for considering a contribution. This document describes how to set up a development
environment, the coding rules and the review checklist.

## Development environment

```bash
git clone <repository-url> systrail-linux && cd systrail-linux
make venv          # .venv with access to the system packages (Qt binding from the distribution)
make test          # run the unit tests
make lint          # compileall, pyflakes, bash -n, shellcheck
make dry-run       # see what install.sh would do on this machine, without changing anything
```

Requirements: Python >= 3.9, pytest, optionally a Qt binding (PySide6, PyQt6 or PyQt5) for the UI
tests (skipped otherwise, run with `QT_QPA_PLATFORM=offscreen`) and shellcheck for the scripts.
Never test the installer for real on your workstation from a development branch: use
`./install.sh --dry-run` (the tests do the same with fixture `os-release` files).

## Project layout

| Path | Content |
|---|---|
| `systrail/core` | data model, metric catalog (single source of truth), event bus, engine |
| `systrail/config` | typed configuration schema, JSON store, XDG paths |
| `systrail/collectors` | metric collectors (`/proc`, `/sys`, vendor tools) |
| `systrail/inventory`, `systrail/platform` | hardware/OS map, distribution/desktop detection |
| `systrail/logs`, `systrail/alerting` | log sources and follower, threshold engine and outputs |
| `systrail/ui`, `systrail/applets` | Qt tray, dashboard and dialogs; desktop applets |
| `systrail/wizard.py`, `systrail/cli.py` | setup wizard, command line |
| `install.sh`, `uninstall.sh`, `scripts/lib` | installer, uninstaller, shared shell library and package maps |
| `packaging/` | desktop launcher, autostart entry, systemd user unit, icon, man page |
| `docs/` | architecture documentation (Markdown + Mermaid), built to PDF by `tools/md2pdf.py` |
| `tests/` | pytest suites, one file per module, fixtures in `tests/fixtures/<topic>/` |

The interfaces between packages are fixed in [`docs/dev/CONTRACTS.md`](docs/dev/CONTRACTS.md).

## Coding rules

### Python

- Python >= 3.9 compatible (RHEL 9): `from __future__ import annotations` in every module, no
  `match`, no runtime `X | Y` unions.
- Standard library only outside `systrail/ui`; optional dependencies (Qt, piper, kokoro_onnx,
  numpy) are imported lazily and degrade gracefully.
- US technical English everywhere. Docstrings on every public module, class and function;
  explain *why* when it is not obvious. Name the design pattern in the class docstring when one
  is used (Strategy, Observer, Template Method, Facade, Null Object...).
- User-visible strings go through `tr()` (`N_()` for module-level constants); log messages for
  developers are not translated.
- Raise the specific subclass of `systrail.errors.SysTrailError`; never let `OSError` or
  `subprocess` errors escape a public API unwrapped; no bare `except:`; broad `except Exception`
  only at isolation boundaries, with `log.exception` and a comment.
- Inject I/O (`SysFS`, `CommandRunner`, `Clock`, environment mappings) so that code is testable on
  fixtures.

### Shell

- `bash` with `set -Eeuo pipefail`, an `ERR` trap with a clear message, functions only, and
  `shellcheck -x` clean.
- Every state-changing command goes through `run`, `as_root`, `fs_run` or `install_content`, so
  that `--dry-run` is trustworthy; read-only queries may run directly.
- Data (package names per distribution, voices per language) lives in `scripts/lib/*.sh`
  tables, not in the control flow.
- Anything the installer does must be recorded in the manifest and reverted by `uninstall.sh`.

### Tests

- One test file per module (`tests/test_<package>_<module>.py`), meaningful names, normal cases,
  edge cases and error paths. Tests run without root, network or specific hardware.
- Add a fixture under `tests/fixtures/` when a parser reads a new file format.

## Adding a metric

1. Add a `MetricSpec` to `systrail/core/catalog.py` (key, label, short label, family, unit,
   description, default color, threshold).
2. Produce it in exactly one collector and test it on a fixture tree.
3. Add the English label and description to the translation catalogs.
4. Document it in the metric reference (`docs/`).

## Adding a distribution to the installer

1. Add its identifier to `normalize_distro` and `SUPPORTED_DISTROS` (`scripts/lib/common.sh`).
2. Add its `PKG_MAP` entries (`scripts/lib/packages.sh`) and its install/remove commands if it
   uses a new package manager.
3. Add an `os-release` fixture under `tests/fixtures/install/os-release/` and a case in
   `tests/test_install_scripts.py`.

## Commits and pull requests

- One logical change per commit; imperative subject line (<= 72 characters), body explaining
  the motivation.
- Update `CHANGELOG.md` (section *Unreleased*) and the documentation in the same pull request.
- Before submitting: `make lint test` must pass.

## License

By contributing, you agree that your contributions are licensed under the MIT License.
