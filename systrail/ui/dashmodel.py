"""Editing operations on the dashboard layout (no Qt).

The "Edit dashboard" mode of the dashboard window manipulates a list of
:class:`~systrail.config.schema.PanelConfig` through this small model, so that every operation
(add, remove, move, update, range change, tab add/rename/remove/move, move a panel to another
tab) is validated in one place and unit tested without a
GUI. Each mutating method returns a *new* :class:`DashboardConfig` (immutability makes undo,
cancellation and "apply live, save through ConfigStore" straightforward).
"""

from __future__ import annotations

import copy
import dataclasses
import itertools
import re
from typing import List, Optional, Sequence

from systrail.config.schema import PANEL_TYPES, DashboardConfig, DashboardTab, PanelConfig
from systrail.core import catalog

#: Time ranges offered by the dashboard selector, in seconds.
RANGES_S = (60, 300, 900, 3600, 21600, 86400)


class DashboardEditError(ValueError):
    """An edit operation was given invalid arguments."""


def available_ranges(history_size: int, interval_s: float) -> List[int]:
    """Ranges that the in-memory history can actually fill (1 minute is always offered)."""
    capacity = history_size * interval_s
    ranges = [r for r in RANGES_S if r <= capacity * 1.01]
    return ranges or [RANGES_S[0]]


def clamp_range(range_s: int, history_size: int, interval_s: float) -> int:
    """The largest available range not above ``range_s`` (or the smallest one)."""
    ranges = available_ranges(history_size, interval_s)
    candidates = [r for r in ranges if r <= range_s]
    return candidates[-1] if candidates else ranges[0]


def validate_panel(panel: PanelConfig) -> None:
    """Raise :class:`DashboardEditError` when ``panel`` cannot be displayed."""
    if not panel.id:
        raise DashboardEditError("panel id must not be empty")
    if panel.type not in PANEL_TYPES:
        raise DashboardEditError(f"unknown panel type {panel.type!r}")
    if not 1 <= len(panel.metrics) <= 8:
        raise DashboardEditError("a panel shows 1 to 8 metrics")
    unknown = [m for m in panel.metrics if not catalog.has_spec(m)]
    if unknown:
        raise DashboardEditError(f"unknown metrics: {', '.join(unknown)}")
    if not 1 <= panel.width <= 4:
        raise DashboardEditError("panel width must be 1 to 4 columns")


class DashboardModel:
    """Immutable-style editor of a :class:`DashboardConfig`."""

    def __init__(self, config: DashboardConfig) -> None:
        self._config = copy.deepcopy(config)

    @property
    def config(self) -> DashboardConfig:
        return copy.deepcopy(self._config)

    @property
    def panels(self) -> List[PanelConfig]:
        return copy.deepcopy(self._config.panels)

    def index_of(self, panel_id: str) -> int:
        for i, panel in enumerate(self._config.panels):
            if panel.id == panel_id:
                return i
        raise DashboardEditError(f"no panel {panel_id!r}")

    def new_id(self, base: str = "panel") -> str:
        """A panel id not used yet (``panel-1``, ``panel-2``...)."""
        used = {p.id for p in self._config.panels}
        for n in itertools.count(1):
            candidate = f"{base}-{n}"
            if candidate not in used:
                return candidate
        raise AssertionError("unreachable")  # pragma: no cover

    def _replace(self, panels: Sequence[PanelConfig]) -> DashboardConfig:
        self._config = dataclasses.replace(self._config, panels=list(panels))
        return self.config

    # -- tabs ----------------------------------------------------------------------------------
    @property
    def tabs(self) -> List[DashboardTab]:
        return copy.deepcopy(self._config.tabs)

    def tab_index(self, tab_id: str) -> int:
        for i, tab in enumerate(self._config.tabs):
            if tab.id == tab_id:
                return i
        raise DashboardEditError(f"no tab {tab_id!r}")

    def panels_of(self, tab_id: str) -> List[PanelConfig]:
        return copy.deepcopy(self._config.panels_of(tab_id))

    def new_tab_id(self, title: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "tab"
        used = {t.id for t in self._config.tabs}
        if base not in used:
            return base
        for n in itertools.count(2):
            if f"{base}-{n}" not in used:
                return f"{base}-{n}"
        raise AssertionError("unreachable")  # pragma: no cover

    def add_tab(self, title: str, index: Optional[int] = None) -> DashboardConfig:
        """Append (or insert) an empty tab and make it the current one."""
        title = title.strip()
        if not title:
            raise DashboardEditError("tab title must not be empty")
        tab = DashboardTab(self.new_tab_id(title), title)
        tabs = list(self._config.tabs)
        tabs.insert(len(tabs) if index is None else max(0, min(index, len(tabs))), tab)
        self._config = dataclasses.replace(self._config, tabs=tabs, current_tab=tab.id)
        return self.config

    def rename_tab(self, tab_id: str, title: str) -> DashboardConfig:
        title = title.strip()
        if not title:
            raise DashboardEditError("tab title must not be empty")
        tabs = list(self._config.tabs)
        tabs[self.tab_index(tab_id)] = DashboardTab(tab_id, title)
        self._config = dataclasses.replace(self._config, tabs=tabs)
        return self.config

    def remove_tab(self, tab_id: str) -> DashboardConfig:
        """Remove a tab and its panels (the last tab cannot be removed)."""
        index = self.tab_index(tab_id)
        if len(self._config.tabs) == 1:
            raise DashboardEditError("the dashboard needs at least one tab")
        doomed = {p.id for p in self._config.panels_of(tab_id)}
        tabs = [t for t in self._config.tabs if t.id != tab_id]
        panels = [p for p in self._config.panels if p.id not in doomed]
        current = self._config.current_tab
        if current == tab_id:
            current = tabs[max(0, index - 1)].id
        self._config = dataclasses.replace(self._config, tabs=tabs, panels=panels,
                                           current_tab=current)
        return self.config

    def move_tab(self, tab_id: str, offset: int) -> DashboardConfig:
        index = self.tab_index(tab_id)
        tabs = list(self._config.tabs)
        target = max(0, min(len(tabs) - 1, index + offset))
        tabs.insert(target, tabs.pop(index))
        self._config = dataclasses.replace(self._config, tabs=tabs)
        return self.config

    def set_current_tab(self, tab_id: str) -> DashboardConfig:
        self.tab_index(tab_id)
        self._config = dataclasses.replace(self._config, current_tab=tab_id)
        return self.config

    def move_panel_to_tab(self, panel_id: str, tab_id: str) -> DashboardConfig:
        """Move a panel to the end of another tab."""
        self.tab_index(tab_id)
        panels = list(self._config.panels)
        panel = copy.deepcopy(panels.pop(self.index_of(panel_id)))
        panel.tab = tab_id
        panels.append(panel)
        return self._replace(panels)

    def add(self, panel: PanelConfig, index: Optional[int] = None) -> DashboardConfig:
        validate_panel(panel)
        if panel.tab and panel.tab not in {t.id for t in self._config.tabs}:
            raise DashboardEditError(f"no tab {panel.tab!r}")
        if any(p.id == panel.id for p in self._config.panels):
            raise DashboardEditError(f"duplicate panel id {panel.id!r}")
        panels = list(self._config.panels)
        panels.insert(len(panels) if index is None else max(0, min(index, len(panels))),
                      copy.deepcopy(panel))
        return self._replace(panels)

    def remove(self, panel_id: str) -> DashboardConfig:
        index = self.index_of(panel_id)
        panels = list(self._config.panels)
        del panels[index]
        return self._replace(panels)

    def move(self, panel_id: str, offset: int) -> DashboardConfig:
        """Move a panel ``offset`` positions within its tab (negative = towards the top-left)."""
        index = self.index_of(panel_id)
        panels = list(self._config.panels)
        tab = self._config.tab_of(panels[index])
        siblings = [i for i, p in enumerate(panels) if self._config.tab_of(p) == tab]
        position = siblings.index(index)
        target = max(0, min(len(siblings) - 1, position + offset))
        if target == position:
            return self.config
        order = [panels[i] for i in siblings]
        order.insert(target, order.pop(position))
        for slot, panel in zip(siblings, order):
            panels[slot] = panel
        return self._replace(panels)

    def update(self, panel: PanelConfig) -> DashboardConfig:
        """Replace the panel having the same id."""
        validate_panel(panel)
        index = self.index_of(panel.id)
        panels = list(self._config.panels)
        panels[index] = copy.deepcopy(panel)
        return self._replace(panels)

    def set_range(self, range_s: int) -> DashboardConfig:
        if not 30 <= int(range_s) <= 86400:
            raise DashboardEditError("range must be between 30 s and 24 h")
        self._config.range_s = int(range_s)
        return self.config

    def set_columns(self, columns: int) -> DashboardConfig:
        if not 1 <= int(columns) <= 8:
            raise DashboardEditError("columns must be between 1 and 8")
        self._config.columns = int(columns)
        return self.config


#: Minimum width of one grid column, in pixels: below it the dashboard drops columns.
MIN_COLUMN_WIDTH = 300


def effective_columns(configured: int, width: int, min_column_width: int = MIN_COLUMN_WIDTH,
                      spacing: int = 8, margins: int = 20) -> int:
    """Columns actually used for a viewport ``width`` (responsive grid).

    ``configured`` (dashboard.columns) is the maximum, reached on wide screens; on narrower
    windows columns are dropped so that no column is thinner than ``min_column_width``, down to
    a single column (phone-like layout where every panel takes the full width).
    """
    configured = max(1, configured)
    usable = max(0, width - margins)
    fit = (usable + spacing) // (min_column_width + spacing)
    return max(1, min(configured, int(fit)))


def responsive_layout(panels: Sequence[PanelConfig], configured: int,
                      effective: int) -> List[tuple]:
    """Flow layout for ``effective`` columns, scaling each panel width proportionally.

    A panel spanning 2 of 4 configured columns spans 1 of 2 effective columns, and every panel
    becomes full width when a single column remains; relative proportions are kept otherwise.
    """
    configured = max(1, configured)
    effective = max(1, min(effective, configured))
    if effective == configured:
        return layout_grid(panels, configured)
    scaled = []
    for panel in panels:
        span = max(1, min(effective, round(min(panel.width, configured) * effective / configured)))
        scaled.append((panel, span))
    result = []
    row = col = 0
    for panel, span in scaled:
        if col + span > effective:
            row += 1
            col = 0
        result.append((panel, row, col, span))
        col += span
        if col >= effective:
            row += 1
            col = 0
    return result


def layout_grid(panels: Sequence[PanelConfig], columns: int) -> List[tuple]:
    """Flow layout of panels into a grid: ``[(panel, row, column, span), ...]``.

    A panel wider than the remaining space of a row starts a new row; widths larger than the
    number of columns are clamped.
    """
    result = []
    row = col = 0
    columns = max(1, columns)
    for panel in panels:
        span = max(1, min(panel.width, columns))
        if col + span > columns:
            row += 1
            col = 0
        result.append((panel, row, col, span))
        col += span
        if col >= columns:
            row += 1
            col = 0
    return result
