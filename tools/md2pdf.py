#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
md2pdf.py — assembles the SysTrail architecture documents (docs/NN-*.md) into one PDF.

Processing pipeline
-------------------

    docs/NN-*.md  ──► preprocessing ──► pandoc (standalone HTML5, TOC, MathML)
                        │                       │
                        │ mermaid → SVG (mmdc)  ▼
                        │ cross-chapter links    PDF engine:
                        │ rewritten as anchors    1. headless Chrome/Chromium (native MathML)
                        ▼                         2. WeasyPrint (fallback)
                  build/architecture.md     ──► docs/SysTrail-Architecture.pdf

- ```mermaid diagrams are rendered to SVG by mermaid-cli (mmdc) and cached in
  docs/assets/mermaid/<sha1>.svg (under version control), so building the PDF
  does NOT require Node.js as long as the SVG files are up to date.
- Links such as "[text](03-class-diagrams.md#anchor)" become internal anchors.
- Heading identifiers follow the GitHub algorithm (pandoc extension
  gfm_auto_identifiers), so anchors are identical on GitHub and in the PDF.
- $...$ / $$...$$ formulas are converted to MathML (rendered natively by Chrome).

Dependencies: Python >= 3.9 (standard library only), pandoc >= 2.9,
and Google Chrome / Chromium, or WeasyPrint. Optional: mmdc
(npm i -g @mermaid-js/mermaid-cli) to (re)generate the diagrams.

Examples
--------

    python3 tools/md2pdf.py                         # full PDF
    python3 tools/md2pdf.py --engine weasyprint
    python3 tools/md2pdf.py --render-diagrams-only  # update the SVG files only
    python3 tools/md2pdf.py -o /tmp/architecture.pdf --keep-html

Exit codes: 0 success · 1 invalid input · 2 missing dependency ·
3 conversion failure · 130 interrupted.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
BUILD = DOCS / "build"
MERMAID_DIR = DOCS / "assets" / "mermaid"
CSS = Path(__file__).resolve().parent / "pdf.css"
DEFAULT_OUTPUT = DOCS / "SysTrail-Architecture.pdf"
DEFAULT_HEADER = "SysTrail — Architecture"        # must match @top-right in pdf.css

CHAPTER_RE = re.compile(r"^(\d{2})-[\w-]+\.md$")
MERMAID_RE = re.compile(r"^```mermaid[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
LINK_RE = re.compile(r"\]\((?!https?://|mailto:|#)([\w./-]+\.md)(#[^)\s]*)?\)")
IMAGE_RE = re.compile(r"(!\[[^\]]*\]\()(?!https?://|data:|/)([^)\s]+)(\))")
H1_RE = re.compile(r"^# (.+?)\s*$", re.M)

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

CHROME_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")


class Fail(Exception):
    def __init__(self, message: str, code: int = 3):
        super().__init__(message)
        self.code = code


def log(msg: str) -> None:
    print(f"[md2pdf] {msg}", file=sys.stderr)


# --------------------------------------------------------------------------- #
#  Mermaid diagrams                                                            #
# --------------------------------------------------------------------------- #

def find_mmdc(explicit: str | None) -> list[str] | None:
    if explicit:
        return [explicit]
    if shutil.which("mmdc"):
        return ["mmdc"]
    local = ROOT / "node_modules" / ".bin" / "mmdc"
    return [str(local)] if local.exists() else None


def find_chrome(explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    for name in CHROME_CANDIDATES:
        path = shutil.which(name)
        if path:
            return path
    return None


def diagram_path(code: str) -> Path:
    digest = hashlib.sha1(code.strip().encode("utf-8")).hexdigest()[:16]
    return MERMAID_DIR / f"{digest}.svg"


def render_mermaid(code: str, mmdc: list[str] | None, chrome: str | None) -> Path | None:
    """Render a diagram (cached); return the SVG path or None."""
    target = diagram_path(code)
    if target.exists():
        return target
    if not mmdc:
        return None
    MERMAID_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "d.mmd"
        src.write_text(code, "utf-8")
        cmd = [*mmdc, "-i", str(src), "-o", str(target), "-b", "white", "-q"]
        cfg = {"args": ["--no-sandbox"]}
        if chrome:
            cfg["executablePath"] = chrome
        pp = Path(tmp) / "puppeteer.json"
        pp.write_text(json.dumps(cfg))
        cmd += ["-p", str(pp)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode != 0 or not target.exists():
            log(f"mermaid rendering failed: {result.stderr.strip()[:300]}")
            return None
    return target


# --------------------------------------------------------------------------- #
#  Preprocessing                                                               #
# --------------------------------------------------------------------------- #

def chapters(include_readme: bool = False) -> list[Path]:
    files = sorted(p for p in DOCS.glob("*.md") if CHAPTER_RE.match(p.name))
    if not files:
        raise Fail(f"no NN-*.md chapter in {DOCS}", 1)
    return ([DOCS / "README.md"] if include_readme and (DOCS / "README.md").exists() else []) + files


def chapter_id(path: Path) -> str:
    m = CHAPTER_RE.match(path.name)
    return f"chap-{m.group(1)}" if m else "chap-" + path.stem.lower()


def preprocess(path: Path, mmdc, chrome, stats: dict, names: set[str] | None = None) -> str:
    """Prepare one file for assembly. ``names``: names of the assembled files
    (a link to a file that is not part of the document becomes plain text)."""
    text = path.read_text("utf-8")
    base = path.resolve().parent

    # 0. Relative images (Markdown and <img>) → absolute URIs: the assembled HTML may be
    #    written anywhere, and the files may come from different directories.
    def abs_uri(rel: str) -> str:
        target = (base / unquote(rel)).resolve()
        return target.as_uri() if target.exists() else rel

    text = IMAGE_RE.sub(lambda m: m.group(1) + abs_uri(m.group(2)) + m.group(3), text)
    text = re.sub(r'(<img\s[^>]*src=")(?!https?://|data:|file:|/)([^"]+)"',
                  lambda m: m.group(1) + abs_uri(m.group(2)) + '"', text)

    # 1. Level-1 heading: explicit identifier + page break (.chapter class)
    text = H1_RE.sub(lambda m: f"# {m.group(1)} {{#{chapter_id(path)} .chapter}}", text, count=1)

    # 1b. Chapter "Contents" / "Summary" heading: bold paragraph, kept out of the PDF TOC
    #     (the French words are still accepted for older sources).
    text = re.sub(r"^#{2,3} +(?:[\d.]+ +)?(Contents|Summary|Table of contents"
                  r"|Sommaire|Résumé|Table des matières)\s*$",
                  r"**\1**", text, flags=re.M)

    # 2. Mermaid diagrams → SVG image (or a code block if rendering is not possible)
    def repl_mermaid(m: re.Match) -> str:
        code = m.group(1)
        svg = render_mermaid(code, mmdc, chrome)
        stats["diagrams"] += 1
        if svg is None:
            stats["missing"] += 1
            return "```text\n[mermaid diagram not rendered]\n" + code + "```"
        return f'<figure class="diagram"><img src="{svg.resolve().as_uri()}" alt="diagram"></figure>'

    text = MERMAID_RE.sub(repl_mermaid, text)

    # 3. Links to other chapters → internal anchors of the assembled document
    def repl_link(m: re.Match) -> str:
        target, anchor = m.group(1), m.group(2)
        name = Path(target).name
        if anchor:
            return f"]({anchor})"
        if CHAPTER_RE.match(name):
            return f"](#{chapter_id(Path(name))})"
        return m.group(0)

    if names is not None:
        # Link to a file that is not part of this document: italic text, no broken link
        text = re.sub(r"\[([^\]]+)\]\((?!https?://|mailto:|#)([\w./-]+\.md)(#[^)\s]*)?\)",
                      lambda m: m.group(0) if Path(m.group(2)).name in names else f"*{m.group(1)}*",
                      text)
    text = LINK_RE.sub(repl_link, text)
    return text


# --------------------------------------------------------------------------- #
#  Conversion                                                                  #
# --------------------------------------------------------------------------- #

def pandoc_html(markdown: Path, html: Path, title: str, mathml: bool) -> None:
    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise Fail("pandoc not found (sudo apt install pandoc)", 2)
    cmd = [
        pandoc, str(markdown), "-o", str(html),
        "-f", "markdown+gfm_auto_identifiers+pipe_tables+tex_math_dollars+raw_html-implicit_figures",
        "-t", "html5", "--standalone", "--toc", "--toc-depth=2",
        "--metadata", f"title={title}",
        "--metadata", "lang=en-US",
        "--metadata", f"date={dt.date.today().isoformat()}",
        "--css", CSS.as_uri(),
        "--highlight-style=tango",
        "--resource-path", str(DOCS),
    ]
    if mathml:
        cmd.append("--mathml")
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=DOCS)
    if result.returncode != 0:
        raise Fail(f"pandoc failed:\n{result.stderr}")
    if result.stderr.strip():
        for line in result.stderr.strip().splitlines()[:20]:
            log(f"pandoc: {line}")


def english_date(day: dt.date) -> str:
    """Format a date as "December 19, 2026" without depending on the system locale."""
    return f"{MONTHS[day.month - 1]} {day.day}, {day.year}"


def inject_cover(html: Path, subtitle: str, title: str = "SysTrail",
                 kicker: str = "Architecture and design",
                 meta: str = "SysTrail — Linux system tray monitor") -> None:
    """Replace the pandoc title block with a cover page and make the TOC paginable."""
    from html import escape as esc
    content = html.read_text("utf-8")
    cover = (
        '<section class="cover">'
        f'<div class="cover-kicker">{esc(kicker)}</div>'
        f'<h1 class="cover-title">{esc(title)}</h1>'
        f'<div class="cover-subtitle">{esc(subtitle)}</div>'
        f'<div class="cover-meta">{esc(meta)}<br>'
        f'Edition of {english_date(dt.date.today())} · MIT License</div>'
        '</section>'
    )
    content = re.sub(r'<header id="title-block-header">.*?</header>', cover, content, count=1, flags=re.S)
    content = content.replace('<nav id="TOC"', '<h1 class="toc-title">Table of contents</h1>\n<nav id="TOC"', 1)
    html.write_text(content, "utf-8")


def chrome_pdf(chrome: str, html: Path, pdf: Path) -> None:
    with tempfile.TemporaryDirectory() as profile:
        cmd = [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={profile}",
               "--no-pdf-header-footer", "--print-to-pdf-no-header", "--virtual-time-budget=20000",
               "--generate-pdf-document-outline",            # PDF bookmarks from the headings
               "--run-all-compositor-stages-before-draw", f"--print-to-pdf={pdf}", html.as_uri()]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0 or not pdf.exists():
        raise Fail(f"Chrome did not produce the PDF:\n{result.stderr[-2000:]}")


def pdf_destinations(pdf: Path) -> dict[str, int]:
    """Read the named destinations of a Chrome-generated PDF: {anchor: page number}.

    Chrome (Skia) writes an uncompressed /Dests dictionary whose entries look like
    "/anchor [N 0 R /XYZ x y 0]"; the page order comes from the /Pages tree.
    The parsing is deliberately minimal (standard library only): if the structure is
    unexpected, {} is returned and the table of contents stays without page numbers.
    """
    data = pdf.read_bytes()
    objs = {int(m.group(1)): m.start() for m in re.finditer(rb"(?m)^(\d+) 0 obj\b", data)}

    def body(num: int) -> bytes:
        start = objs[num]
        return data[start:data.find(b"endobj", start)]

    try:
        root = int(re.search(rb"/Root (\d+) 0 R", data).group(1))
        order: list[int] = []

        def walk(num: int) -> None:
            text = body(num)
            kids = re.search(rb"/Kids \[([^\]]*)\]", text)
            if kids and b"/Type /Pages" in text:
                for kid in re.findall(rb"(\d+) 0 R", kids.group(1)):
                    walk(int(kid))
            else:
                order.append(num)

        walk(int(re.search(rb"/Pages (\d+) 0 R", body(root)).group(1)))
        page_no = {num: i + 1 for i, num in enumerate(order)}
        dests = body(int(re.search(rb"/Dests (\d+) 0 R", body(root)).group(1)))
    except (AttributeError, KeyError, RecursionError):
        return {}
    result = {}
    for name, ref in re.findall(rb"/([^\s/\[\]<>()]+) \[(\d+) 0 R /XYZ", dests):
        raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), name)
        if int(ref) in page_no:
            result[unquote(raw.decode("utf-8", "replace"))] = page_no[int(ref)]
    return result


def number_toc(html: Path, pages: dict[str, int]) -> int:
    """Add the page number to each table of contents entry (Chrome engine, which does
    not support target-counter()). Return the number of numbered entries."""
    content = html.read_text("utf-8")
    nav = re.search(r'<nav id="TOC".*?</nav>', content, re.S)
    if not nav:
        return 0
    count = 0

    def repl(m: re.Match) -> str:
        nonlocal count
        href, attrs, label = m.group(1), m.group(2), m.group(3)
        label = re.sub(r'<span class="toc-(?:fill|page)">.*?</span>', "", label)
        label = re.sub(r'^<span class="toc-label">(.*)</span>$', r"\1", label, flags=re.S)
        page = pages.get(href)
        if page is None:
            return f'<a href="#{href}"{attrs}>{label}</a>'
        count += 1
        return (f'<a href="#{href}"{attrs}><span class="toc-label">{label}</span>'
                f'<span class="toc-fill"></span><span class="toc-page">{page}</span></a>')

    new_nav = re.sub(r'<a href="#([^"]+)"([^>]*)>(.*?)</a>', repl, nav.group(0), flags=re.S)
    html.write_text(content[:nav.start()] + new_nav + content[nav.end():], "utf-8")
    return count


def weasy_pdf(html: Path, pdf: Path) -> None:
    exe = shutil.which("weasyprint")
    if exe:
        result = subprocess.run([exe, str(html), str(pdf)], capture_output=True, text=True)
        if result.returncode != 0:
            raise Fail(f"WeasyPrint failed:\n{result.stderr[-2000:]}")
        return
    try:
        from weasyprint import HTML  # type: ignore
    except ImportError as exc:
        raise Fail("neither Chrome nor WeasyPrint is available", 2) from exc
    HTML(filename=str(html)).write_pdf(str(pdf))


# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Assemble docs/NN-*.md into the SysTrail architecture PDF.")
    ap.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT, help="output PDF file")
    ap.add_argument("--engine", choices=("auto", "chrome", "weasyprint"), default="auto")
    ap.add_argument("--chrome", help="path to Chrome/Chromium")
    ap.add_argument("--mmdc", help="path to mermaid-cli (mmdc)")
    ap.add_argument("--title", default="SysTrail — Architecture and Design")
    ap.add_argument("--subtitle", default="Layers, components, class and sequence diagrams, "
                                          "design patterns, metrics, alerting and integration")
    ap.add_argument("--render-diagrams-only", action="store_true", help="only render the mermaid SVG files")
    ap.add_argument("--keep-html", action="store_true", help="keep build/architecture.html")
    ap.add_argument("--cover-title", default="SysTrail")
    ap.add_argument("--cover-kicker", default="Architecture and design")
    ap.add_argument("--cover-meta", default="Linux system tray monitor — version 1.0.0")
    ap.add_argument("--header", default=DEFAULT_HEADER,
                    help="page header text")
    ap.add_argument("--build-dir", type=Path, default=BUILD, help="directory for intermediate files")
    ap.add_argument("inputs", nargs="*", type=Path,
                    help="Markdown files to assemble, in order (default: docs/NN-*.md)")
    args = ap.parse_args(argv)

    try:
        chrome = find_chrome(args.chrome)
        mmdc = find_mmdc(args.mmdc)
        if not mmdc:
            log("mmdc not found: only diagrams already in the cache will be rendered")
        stats = {"diagrams": 0, "missing": 0}
        if args.inputs:
            missing = [str(p) for p in args.inputs if not p.is_file()]
            if missing:
                raise Fail("file(s) not found: " + ", ".join(missing), 1)
            sources = list(args.inputs)
            names = {p.name for p in sources}
        else:
            sources, names = chapters(), None
        parts = [preprocess(p, mmdc, chrome, stats, names) for p in sources]
        log(f"{len(parts)} chapters, {stats['diagrams']} diagrams "
            f"({stats['missing']} not rendered)")
        if args.render_diagrams_only:
            return 0 if not stats["missing"] else 3

        engine = args.engine
        if engine == "auto":
            engine = "chrome" if chrome else "weasyprint"
        if engine == "chrome" and not chrome:
            raise Fail("Chrome/Chromium not found (--chrome PATH or --engine weasyprint)", 2)

        build = args.build_dir
        build.mkdir(parents=True, exist_ok=True)
        md = build / "architecture.md"
        md.write_text("\n\n".join(parts), "utf-8")
        html = build / "architecture.html"
        pandoc_html(md, html, args.title, mathml=(engine == "chrome"))
        inject_cover(html, args.subtitle, args.cover_title, args.cover_kicker, args.cover_meta)
        if args.header != DEFAULT_HEADER:                       # custom page header
            css_extra = ('<style>@page { @top-right { content: "%s"; } } '
                         '@page :first { @top-right { content: none; } }</style>'
                         % args.header.replace('"', "'"))
            content = html.read_text("utf-8").replace("</head>", css_extra + "\n</head>", 1)
            html.write_text(content, "utf-8")
        # The HTML lives in build/: relative paths (assets/...) must go up one level.
        content = html.read_text("utf-8")
        content = re.sub(r'(src|href)="(assets/[^"]+)"', r'\1="../\2"', content)
        html.write_text(content, "utf-8")

        args.output.parent.mkdir(parents=True, exist_ok=True)
        log(f"PDF engine: {engine}")
        if engine == "chrome":
            chrome_pdf(chrome, html, args.output)
            # Table of contents page numbers: repeated passes until stable
            # (adding the numbers normally does not change the pagination: 2 passes).
            previous: dict[str, int] = {}
            for _ in range(3):
                pages = pdf_destinations(args.output)
                if not pages:
                    log("unreadable PDF destinations: table of contents left without page numbers")
                    break
                if pages == previous:
                    break
                numbered = number_toc(html, pages)
                chrome_pdf(chrome, html, args.output)
                previous = pages
            else:
                log("warning: unstable pagination, check the table of contents page numbers")
            if previous:
                log(f"table of contents: {numbered} entries numbered")
        else:
            weasy_pdf(html, args.output)
        if not args.keep_html:
            md.unlink(missing_ok=True)
        size = args.output.stat().st_size / 1024 / 1024
        log(f"PDF written: {args.output} ({size:.1f} MB)")
        return 0
    except Fail as exc:
        log(f"error: {exc}")
        return exc.code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
