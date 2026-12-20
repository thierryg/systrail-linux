"""The inventory tree (Composite pattern).

An :class:`InventoryNode` is both a leaf (``title: value``) and a container of child nodes, so
sections, devices and properties share one type and every consumer (exporters, the UI tree view,
tests) walks a single uniform structure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from systrail.errors import InventoryError


@dataclass
class InventoryNode:
    """One node of the inventory: an English ``title`` (translated when rendered) and a value.

    ``value`` holds data (model names, sizes, paths) and is never translated.
    """

    title: str
    value: str = ""
    children: List["InventoryNode"] = field(default_factory=list)

    def add(self, title: str, value: object = "") -> "InventoryNode":
        """Append a child ``title: value`` and return it (``None`` becomes ``""``)."""
        child = InventoryNode(title, "" if value is None else str(value))
        self.children.append(child)
        return child

    def add_if(self, title: str, value: object) -> Optional["InventoryNode"]:
        """Append a child only when ``value`` is meaningful (not ``None`` nor blank)."""
        if value is None or str(value).strip() == "":
            return None
        return self.add(title, str(value).strip())

    def section(self, title: str) -> "InventoryNode":
        """Append a child without value (a section header) and return it."""
        return self.add(title)

    def walk(self) -> Iterator[Tuple[int, "InventoryNode"]]:
        """Yield ``(depth, node)`` in pre-order; this node has depth 0."""
        stack: List[Tuple[int, InventoryNode]] = [(0, self)]
        while stack:
            depth, node = stack.pop()
            yield depth, node
            stack.extend((depth + 1, child) for child in reversed(node.children))

    def find(self, *titles: str) -> Optional["InventoryNode"]:
        """Follow ``titles`` down from this node (first matching child each step).

        ``find()`` with no argument returns this node; a missing step returns ``None``.
        """
        node: Optional[InventoryNode] = self
        for title in titles:
            if node is None:
                return None
            node = next((child for child in node.children if child.title == title), None)
        return node

    def find_all(self, title: str) -> List["InventoryNode"]:
        """Every descendant (any depth, this node included) whose title is ``title``."""
        return [node for _, node in self.walk() if node.title == title]

    def accept(self, visitor: "NodeVisitor", depth: int = 0) -> None:
        """Double dispatch entry point of the Visitor pattern (pre/post-order callbacks)."""
        visitor.enter(self, depth)
        for child in self.children:
            child.accept(visitor, depth + 1)
        visitor.leave(self, depth)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation; ``children`` is omitted for leaves."""
        result: Dict[str, Any] = {"title": self.title, "value": self.value}
        if self.children:
            result["children"] = [child.to_dict() for child in self.children]
        return result

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "InventoryNode":
        """Rebuild a tree produced by :meth:`to_dict`; raise :class:`InventoryError` if invalid."""
        if not isinstance(data, Mapping) or not isinstance(data.get("title"), str):
            raise InventoryError("invalid inventory node: a 'title' string is required")
        children = data.get("children", [])
        if not isinstance(children, list):
            raise InventoryError("invalid inventory node: 'children' must be a list")
        node = cls(data["title"], str(data.get("value", "") or ""))
        node.children = [cls.from_dict(child) for child in children]
        return node

    def __len__(self) -> int:
        """Number of nodes in this subtree, including this node."""
        return sum(1 for _ in self.walk())


class NodeVisitor:
    """Visitor over an inventory tree: override :meth:`enter` and/or :meth:`leave`."""

    def enter(self, node: InventoryNode, depth: int) -> None:
        """Called before the children of ``node`` are visited."""

    def leave(self, node: InventoryNode, depth: int) -> None:
        """Called after the children of ``node`` have been visited."""
