"""Inventory exporters (Visitor pattern): JSON, Markdown, HTML and plain text.

Titles are English vocabulary translated at render time with ``tr``; values are data and are
never translated. JSON keeps the English titles so that it stays machine-readable and stable
across languages.
"""

from __future__ import annotations

import html
import json
import re
from typing import Callable, Dict, List, Type

from systrail.errors import InventoryError
from systrail.i18n import tr
from systrail.inventory.node import InventoryNode, NodeVisitor


class Exporter(NodeVisitor):
    """Base exporter: visits the tree and accumulates output lines (Template Method)."""

    def __init__(self, translate: Callable[[str], str] = tr) -> None:
        self.translate = translate
        self.lines: List[str] = []

    def export(self, root: InventoryNode) -> str:
        """Render ``root`` and return the document."""
        self.lines = []
        self.begin(root)
        root.accept(self)
        self.end(root)
        return "\n".join(self.lines) + "\n"

    def begin(self, root: InventoryNode) -> None:
        """Hook called before the visit (document header)."""

    def end(self, root: InventoryNode) -> None:
        """Hook called after the visit (document footer)."""


class JsonExporter(Exporter):
    """Pretty-printed :meth:`InventoryNode.to_dict` (English titles)."""

    def export(self, root: InventoryNode) -> str:
        return json.dumps(root.to_dict(), indent=2, ensure_ascii=False) + "\n"


class TextExporter(Exporter):
    """Indented plain text, two spaces per level: ``Title: value``."""

    indent = "  "

    def enter(self, node: InventoryNode, depth: int) -> None:
        title = self.translate(node.title)
        self.lines.append(f"{self.indent * depth}{title}: {node.value}" if node.value
                          else f"{self.indent * depth}{title}")


_MD_SPECIAL = re.compile(r"([\\`*_\[\]#|])")


def markdown_escape(text: str) -> str:
    """Escape Markdown control characters and neutralize raw HTML."""
    return _MD_SPECIAL.sub(r"\\\1", text).replace("<", "&lt;").replace(">", "&gt;")


class MarkdownExporter(Exporter):
    """Markdown: root ``#``, sections ``##``, everything below as nested bullet lists.

    Only sections become headings: a deeper heading would visually swallow the sibling
    properties that follow it, whereas nested lists keep the tree unambiguous.
    """

    def enter(self, node: InventoryNode, depth: int) -> None:
        title = markdown_escape(self.translate(node.title))
        value = markdown_escape(node.value)
        if depth == 0:
            self.lines += [f"# {title}", ""]
        elif depth == 1:
            if self.lines and self.lines[-1] != "":
                self.lines.append("")
            self.lines += [f"## {title}" + (f" ({value})" if value else ""), ""]
        else:
            text = f"**{title}:** {value}" if value else f"**{title}**"
            self.lines.append(f"{'  ' * (depth - 2)}- {text}")


class HtmlExporter(Exporter):
    """Self-contained HTML5 page (inline CSS, no external resource), fully escaped."""

    STYLE = (
        "body{font-family:system-ui,sans-serif;margin:2em;color:#1f2937;background:#fff}"
        "h1{font-size:1.6em}h2{font-size:1.25em;border-bottom:1px solid #e5e7eb;margin-top:1.5em}"
        "ul{list-style:none;padding-left:1.2em;margin:0.2em 0}li{margin:0.15em 0}"
        ".t{font-weight:600}.v{font-family:ui-monospace,monospace;color:#374151}"
        "@media (prefers-color-scheme:dark){body{background:#111827;color:#e5e7eb}"
        ".v{color:#d1d5db}h2{border-color:#374151}}"
    )

    def begin(self, root: InventoryNode) -> None:
        title = html.escape(self.translate(root.title))
        self.lines += ["<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
                       f"<title>SysTrail - {title}</title>", f"<style>{self.STYLE}</style>",
                       "</head>", "<body>"]

    def end(self, root: InventoryNode) -> None:
        self.lines += ["</body>", "</html>"]

    def _label(self, node: InventoryNode) -> str:
        text = f'<span class="t">{html.escape(self.translate(node.title))}</span>'
        if node.value:
            text += f': <span class="v">{html.escape(node.value)}</span>'
        return text

    def enter(self, node: InventoryNode, depth: int) -> None:
        if depth == 0:
            self.lines.append(f"<h1>{html.escape(self.translate(node.title))}</h1>")
        elif depth == 1:
            value = f" ({html.escape(node.value)})" if node.value else ""
            self.lines.append(f"<section><h2>{html.escape(self.translate(node.title))}"
                              f"{value}</h2>")
        else:
            self.lines.append(f"<li>{self._label(node)}")
        if node.children and depth >= 1:
            self.lines.append("<ul>")

    def leave(self, node: InventoryNode, depth: int) -> None:
        if node.children and depth >= 1:
            self.lines.append("</ul>")
        if depth == 1:
            self.lines.append("</section>")
        elif depth > 1:
            self.lines.append("</li>")


EXPORTERS: Dict[str, Type[Exporter]] = {
    "json": JsonExporter,
    "markdown": MarkdownExporter,
    "html": HtmlExporter,
    "text": TextExporter,
}

FORMATS = tuple(EXPORTERS)

#: File extension per format (used by the CLI ``--output`` default name).
EXTENSIONS: Dict[str, str] = {"json": "json", "markdown": "md", "html": "html", "text": "txt"}


def export_inventory(node: InventoryNode, fmt: str) -> str:
    """Render ``node`` in ``fmt`` (one of :data:`FORMATS`); raise :class:`InventoryError`."""
    key = (fmt or "").strip().lower()
    if key == "md":
        key = "markdown"
    if key == "txt":
        key = "text"
    try:
        exporter = EXPORTERS[key]()
    except KeyError:
        raise InventoryError(f"unknown inventory format {fmt!r} "
                             f"(expected one of: {', '.join(FORMATS)})") from None
    return exporter.export(node)
