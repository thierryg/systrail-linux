"""Tests of systrail.alerting.messages (templates, formatting, translation fallback)."""

from __future__ import annotations

import json

import pytest

from systrail.alerting import messages
from systrail.alerting.messages import (FIRING_TEMPLATE, RESOLVED_TEMPLATE, build_message,
                                        format_metric_value, metric_label, render_template)
from systrail.alerting.model import AlertState
from systrail.i18n import Translator, translator


@pytest.fixture(autouse=True)
def english():
    previous = translator().language
    translator().set_language("en")
    yield
    translator().set_language(previous)


def test_label_and_value_from_catalog():
    assert metric_label("cpu.temperature") == "CPU temperature"
    assert format_metric_value("cpu.temperature", 91.4) == "91 °C"
    assert format_metric_value("memory.available", 1536 * 1024 ** 2) == "1.5 GiB"
    assert format_metric_value("disk.read", 2048) == "2.0 KiB/s"


def test_unknown_metric_uses_key_and_plain_number():
    assert metric_label("my.metric") == "my.metric"
    assert format_metric_value("my.metric", 2.5) == "2.5"
    assert format_metric_value("my.metric", float("nan")) == "—"


def test_default_messages():
    assert build_message("cpu.usage", AlertState.FIRING, 95, 90) == \
        "CPU usage is 95 % (threshold 90 %)"
    assert build_message("cpu.usage", AlertState.REMINDER, 95, 90) == \
        "CPU usage is 95 % (threshold 90 %)"
    assert build_message("cpu.usage", AlertState.RESOLVED, 40, 90) == \
        "CPU usage is back to normal (40 %)"


def test_resolved_ignores_user_template():
    assert build_message("cpu.usage", AlertState.RESOLVED, 40, 90, "custom {value}") == \
        "CPU usage is back to normal (40 %)"


def test_render_template_rejects_format_specs():
    assert render_template("{label}/{value}", {"label": "L", "value": "V"}) == "L/V"
    with pytest.raises(ValueError):
        render_template("{value:>10}", {"value": "V"})
    with pytest.raises(ValueError):
        render_template("{value!r}", {"value": "V"})
    with pytest.raises(ValueError):
        render_template("{", {})


def test_blank_template_uses_default():
    assert build_message("cpu.usage", AlertState.FIRING, 95, 90, "   ") == \
        "CPU usage is 95 % (threshold 90 %)"


def test_translation_and_fallback(tmp_path, monkeypatch):
    (tmp_path / "fr.json").write_text(json.dumps({"messages": {
        FIRING_TEMPLATE: "{label} vaut {value} (seuil {limit})",
        "CPU usage": "Utilisation CPU"}}), encoding="utf-8")
    custom = Translator(tmp_path, "fr")
    monkeypatch.setattr(messages, "tr", custom.tr)
    assert build_message("cpu.usage", AlertState.FIRING, 95, 90) == \
        "Utilisation CPU vaut 95 % (seuil 90 %)"
    # RESOLVED template missing from the catalog: English fallback, translated label.
    assert build_message("cpu.usage", AlertState.RESOLVED, 10, 90) == \
        "Utilisation CPU is back to normal (10 %)"


def test_broken_translation_falls_back_to_english(tmp_path, monkeypatch):
    (tmp_path / "de.json").write_text(json.dumps({"messages": {
        RESOLVED_TEMPLATE: "{label} {0} kaputt"}}), encoding="utf-8")
    custom = Translator(tmp_path, "de")
    monkeypatch.setattr(messages, "tr", custom.tr)
    assert build_message("cpu.usage", AlertState.RESOLVED, 10, 90) == \
        "CPU usage is back to normal (10 %)"


def test_messages_in_an_explicit_language_leave_the_interface_unchanged():
    text = build_message("cpu.temperature", AlertState.FIRING, 95, 90, language="fr")
    assert text.startswith("Température CPU") and "95" in text
    assert translator().language == "en"
    assert build_message("cpu.temperature", AlertState.FIRING, 95, 90).startswith("CPU temperature")
    assert metric_label("cpu.temperature", "de") != "CPU temperature"
    assert build_message("cpu.usage", AlertState.RESOLVED, 40, 90, language="en") == \
        "CPU usage is back to normal (40 %)"


def test_unknown_language_yields_english():
    assert build_message("cpu.usage", AlertState.FIRING, 95, 90, language="xx") == \
        "CPU usage is 95 % (threshold 90 %)"
