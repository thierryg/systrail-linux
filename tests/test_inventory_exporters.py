"""Tests of systrail.inventory.exporters (JSON, Markdown, HTML, text Visitors)."""

from __future__ import annotations

import json

import pytest

from systrail.collectors.base import FakeRunner
from systrail.errors import InventoryError
from systrail.inventory import (EXTENSIONS, FORMATS, InventoryNode, collect_inventory,
                                export_inventory)
from systrail.inventory.exporters import TextExporter, markdown_escape
from inventory_helpers import fake_statvfs, fake_uname, machine_fs


def tree() -> InventoryNode:
    root = InventoryNode("System")
    cpu = root.section("Processor")
    cpu.add("Model", "Intel <script>alert('x')</script> & co")
    cache = cpu.add("Cache", "cpu0")
    cache.add("L1d", "48 KiB")
    gpu = root.section("Graphics")
    card = gpu.add("GPU", "NVIDIA *RTX* [A500]")
    card.add("Driver", "nvidia")
    deep = card.add("Details")
    deep.add("Deeper", "x")
    return root


def test_formats_list():
    assert FORMATS == ("json", "markdown", "html", "text")
    assert set(EXTENSIONS) == set(FORMATS)


def test_json_round_trip():
    root = tree()
    output = export_inventory(root, "json")
    assert json.loads(output) == root.to_dict()
    assert InventoryNode.from_dict(json.loads(output)) == root


def test_json_keeps_non_ascii():
    root = InventoryNode("System")
    root.add("Temperature", "45.0 °C")
    assert "°C" in export_inventory(root, "json")


def test_text_indentation():
    lines = export_inventory(tree(), "text").splitlines()
    assert lines[0] == "System"
    assert lines[1] == "  Processor"
    assert lines[2].startswith("    Model: Intel <script>")
    assert lines[3] == "    Cache: cpu0"
    assert lines[4] == "      L1d: 48 KiB"
    assert "        Deeper: x" in lines


def test_text_translation_hook():
    output = TextExporter(translate=str.upper).export(tree())
    assert output.startswith("SYSTEM\n") and "MODEL: Intel" in output


def test_markdown_structure():
    output = export_inventory(tree(), "markdown")
    lines = output.splitlines()
    assert lines[0] == "# System"
    assert "## Processor" in lines
    assert "## Graphics" in lines
    assert "- **Cache:** cpu0" in lines
    assert "  - **L1d:** 48 KiB" in lines
    assert any(line.startswith("- **GPU:** NVIDIA") for line in lines)
    assert "    - **Deeper:** x" in lines
    assert not any(line.startswith("###") for line in lines)


def test_markdown_escapes_html_and_emphasis():
    output = export_inventory(tree(), "markdown")
    assert "<script>" not in output
    assert "&lt;script&gt;" in output
    assert r"\*RTX\*" in output and r"\[A500\]" in output
    assert markdown_escape("a|b_c") == r"a\|b\_c"


def test_html_is_escaped_and_self_contained():
    output = export_inventory(tree(), "html")
    assert output.startswith("<!DOCTYPE html>")
    assert "<script>" not in output
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; co" in output
    assert "<style>" in output
    for external in ("http://", "https://", "<link", "src="):
        assert external not in output
    assert output.count("<ul>") == output.count("</ul>")
    assert output.count("<li>") == output.count("</li>")
    assert output.count("<section>") == output.count("</section>") == 2


@pytest.mark.parametrize("alias, fmt", [("md", "markdown"), ("txt", "text"), ("JSON", "json")])
def test_format_aliases(alias, fmt):
    assert export_inventory(tree(), alias) == export_inventory(tree(), fmt)


def test_unknown_format():
    with pytest.raises(InventoryError, match="unknown inventory format"):
        export_inventory(tree(), "pdf")


@pytest.mark.parametrize("fmt", ["json", "markdown", "html", "text"])
def test_exporters_on_fixture_inventory(fmt):
    root = collect_inventory(machine_fs("dell-precision"), FakeRunner({}), {},
                             uname=fake_uname, statvfs=fake_statvfs)
    output = export_inventory(root, fmt)
    assert "Precision 3480" in output and "Kernel" in output
