"""Alert message formatting (translated default templates or user templates).

Default templates are English source strings passed to :func:`~systrail.i18n.tr`, so they appear
in the translation catalogs::

    "{label} is {value} (threshold {limit})"      FIRING and REMINDER
    "{label} is back to normal ({value})"         RESOLVED
    "{label}: alert cleared"                      CLEARED (settings changed, never notified)

A user template (``ThresholdConfig.message``) may use ``{label}``, ``{value}`` and ``{limit}``;
unknown placeholders are left untouched and a malformed template (``"{"``) falls back to the
default one, so a typo in the settings never prevents an alert.
"""

from __future__ import annotations

import logging
import math
import string
from typing import Mapping, Optional

from systrail.alerting.model import AlertState
from systrail.core import catalog
from systrail.core.units import format_value
from systrail.i18n import N_, tr, tr_in

log = logging.getLogger(__name__)

FIRING_TEMPLATE = N_("{label} is {value} (threshold {limit})")
RESOLVED_TEMPLATE = N_("{label} is back to normal ({value})")
CLEARED_TEMPLATE = N_("{label}: alert cleared")

_FIELDS = ("label", "value", "limit")


class _KeepMissing(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _translate(language: Optional[str], message: str, **params: object) -> str:
    """``tr`` in the interface language, or ``tr_in`` when a language is given."""
    if language is None:
        return tr(message, **params)
    return tr_in(language, message, **params)


def metric_label(key: str, language: Optional[str] = None) -> str:
    """Translated label of a metric (interface language unless ``language`` is given), or the
    key itself for an unknown metric."""
    if catalog.has_spec(key):
        return _translate(language, catalog.get_spec(key).label)
    return key


def format_metric_value(key: str, value: float) -> str:
    """Format ``value`` with the unit of metric ``key`` (``"92 °C"``, ``"1.5 GiB"``)."""
    if catalog.has_spec(key):
        return format_value(value, catalog.get_spec(key).unit)
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value:g}"


def render_template(template: str, params: Mapping[str, str]) -> str:
    """Substitute ``{label}``, ``{value}``, ``{limit}`` in a user template.

    Raises:
        ValueError: malformed template (unbalanced braces, format specification...).
    """
    # Validate first: only plain named fields are accepted.
    for _, name, spec, conversion in string.Formatter().parse(template):
        if name is not None and (spec or conversion):
            raise ValueError(f"unsupported format specification in {template!r}")
    return template.format_map(_KeepMissing(params))


def build_message(key: str, state: AlertState, value: float, limit: float,
                  template: str = "", language: Optional[str] = None) -> str:
    """Build the translated message of an alert event.

    Args:
        key: Metric key.
        state: Event kind; RESOLVED always uses the "back to normal" default template and
            CLEARED the "alert cleared" one.
        value: Current value.
        limit: Threshold value.
        template: Optional user template for FIRING/REMINDER events.
        language: Language code of the text (default: the interface language); used for
            alerts spoken in another language than the interface's.
    """
    params = {"label": metric_label(key, language), "value": format_metric_value(key, value),
              "limit": format_metric_value(key, limit)}
    if state is AlertState.RESOLVED:
        return _translate(language, RESOLVED_TEMPLATE, **params)
    if state is AlertState.CLEARED:
        return _translate(language, CLEARED_TEMPLATE, **params)
    if template.strip():
        try:
            return render_template(template, params)
        except (ValueError, IndexError, KeyError) as exc:
            log.warning("invalid alert message template for %s: %s", key, exc)
    return _translate(language, FIRING_TEMPLATE, **params)
