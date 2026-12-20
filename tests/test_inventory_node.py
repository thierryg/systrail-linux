"""Tests of systrail.inventory.node (Composite API)."""

from __future__ import annotations

import pytest

from systrail.errors import InventoryError
from systrail.inventory.node import InventoryNode, NodeVisitor


def sample_tree() -> InventoryNode:
    root = InventoryNode("System")
    cpu = root.section("Processor")
    cpu.add("Model", "Intel")
    cpu.add("Cores", 12)
    mem = root.section("Memory")
    mem.add("Total RAM", "32 GiB")
    return root


def test_add_returns_child_and_converts_value():
    root = InventoryNode("System")
    child = root.add("Cores", 8)
    assert child is root.children[0]
    assert child.value == "8"


def test_add_none_becomes_empty_string():
    assert InventoryNode("x").add("y", None).value == ""


def test_add_if_skips_blank_values():
    node = InventoryNode("x")
    assert node.add_if("a", None) is None
    assert node.add_if("b", "   ") is None
    assert node.add_if("c", " v ").value == "v"
    assert [c.title for c in node.children] == ["c"]


def test_section_has_no_value():
    section = InventoryNode("System").section("Kernel")
    assert section.value == "" and section.children == []


def test_walk_is_preorder_with_depths():
    walked = [(depth, node.title) for depth, node in sample_tree().walk()]
    assert walked == [(0, "System"), (1, "Processor"), (2, "Model"), (2, "Cores"),
                      (1, "Memory"), (2, "Total RAM")]


def test_find_path_and_missing():
    root = sample_tree()
    assert root.find("Processor", "Model").value == "Intel"
    assert root.find() is root
    assert root.find("Processor", "Nope") is None
    assert root.find("Nope", "Model") is None


def test_find_all():
    root = sample_tree()
    root.section("Other").add("Model", "x")
    assert [n.value for n in root.find_all("Model")] == ["Intel", "x"]


def test_to_dict_omits_children_of_leaves():
    data = sample_tree().to_dict()
    assert data["title"] == "System"
    assert data["children"][0]["children"][0] == {"title": "Model", "value": "Intel"}


def test_from_dict_round_trip():
    root = sample_tree()
    assert InventoryNode.from_dict(root.to_dict()) == root


@pytest.mark.parametrize("bad", [None, {}, {"title": 3}, {"title": "x", "children": "no"}])
def test_from_dict_rejects_invalid(bad):
    with pytest.raises(InventoryError):
        InventoryNode.from_dict(bad)


def test_len_counts_nodes():
    assert len(sample_tree()) == 6


def test_accept_calls_enter_and_leave_in_order():
    events = []

    class Recorder(NodeVisitor):
        def enter(self, node, depth):
            events.append(("enter", node.title, depth))

        def leave(self, node, depth):
            events.append(("leave", node.title, depth))

    tree = InventoryNode("a")
    tree.add("b")
    tree.accept(Recorder())
    assert events == [("enter", "a", 0), ("enter", "b", 1), ("leave", "b", 1), ("leave", "a", 0)]
