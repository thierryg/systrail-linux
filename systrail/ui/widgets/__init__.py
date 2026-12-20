"""Grafana-like dashboard panel widgets (pure QPainter, no QtCharts dependency).

:func:`create_panel` is the Factory used by the dashboard window: it maps a
:class:`~systrail.config.schema.PanelConfig` ``type`` to its widget class through the
:data:`PANEL_WIDGETS` registry.
"""

from __future__ import annotations

from typing import Dict, Type

from systrail.config.schema import PanelConfig
from systrail.ui.theme import Theme
from systrail.ui.widgets.base import PanelWidget
from systrail.ui.widgets.bargauge import BarGaugePanel
from systrail.ui.widgets.gauge import GaugePanel
from systrail.ui.widgets.stat import StatPanel
from systrail.ui.widgets.timeseries import TimeseriesPanel

PANEL_WIDGETS: Dict[str, Type[PanelWidget]] = {
    "timeseries": TimeseriesPanel,
    "gauge": GaugePanel,
    "stat": StatPanel,
    "bargauge": BarGaugePanel,
}


def create_panel(config: PanelConfig, theme: Theme, parent: object = None) -> PanelWidget:
    """Instantiate the widget of ``config.type`` (time series for an unknown type)."""
    cls = PANEL_WIDGETS.get(config.type, TimeseriesPanel)
    return cls(config, theme, parent)


__all__ = ["PANEL_WIDGETS", "PanelWidget", "TimeseriesPanel", "GaugePanel", "StatPanel",
           "BarGaugePanel", "create_panel"]
