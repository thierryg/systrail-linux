"""Unit tests of the translation layer."""

from __future__ import annotations

import json

import pytest

from systrail.i18n import LANGUAGES, N_, Translator, resolve_language


@pytest.mark.parametrize("env,code", [
    ({"LANG": "fr_FR.UTF-8"}, "fr"), ({"LANG": "de_DE"}, "de"), ({"LANG": "pt_BR.UTF-8"}, "pt"),
    ({"LANG": "zh_TW.UTF-8"}, "zh-Hant"), ({"LANG": "zh_HK"}, "zh-Hant"), ({"LANG": "zh_CN"}, "en"),
    ({"LANG": "C"}, "en"), ({}, "en"), ({"LANGUAGE": "ja:en", "LANG": "fr_FR"}, "ja"),
    ({"LC_ALL": "ko_KR.UTF-8", "LANG": "en_US"}, "ko"), ({"LANG": "nl_BE@euro"}, "nl"),
    ({"LANG": "id_ID"}, "id"), ({"LANG": "ru_RU.KOI8-R"}, "ru"), ({"LANG": "xx_YY"}, "en"),
])
def test_resolve_language_from_environment(env, code):
    assert resolve_language("auto", env) == code


def test_resolve_explicit_language():
    assert resolve_language("es", {"LANG": "fr_FR"}) == "es"
    assert resolve_language("zh-Hant") == "zh-Hant"
    assert resolve_language("klingon") == "en"


def test_eleven_languages():
    assert list(LANGUAGES)[0] == "en" and len(LANGUAGES) == 11


@pytest.fixture
def locales(tmp_path):
    (tmp_path / "fr.json").write_text(json.dumps({"language": "Français", "messages": {
        "Hello": "Bonjour", "{count} alerts": "{count} alertes", "Empty": ""}}), encoding="utf-8")
    (tmp_path / "de.json").write_text("{broken", encoding="utf-8")
    return tmp_path


def test_translate_and_fallback(locales):
    t = Translator(locales, "fr")
    assert t.language == "fr"
    assert t.tr("Hello") == "Bonjour"
    assert t.tr("Unknown") == "Unknown"
    assert t.tr("Empty") == "Empty"                  # empty translations are ignored
    assert t.tr("{count} alerts", count=3) == "3 alertes"
    assert t.tr("{count} alerts") == "{count} alertes"
    assert t.tr("Hi {name}", other=1) == "Hi {name}"  # missing parameter left as-is


def test_broken_catalog_falls_back_to_english(locales, caplog):
    t = Translator(locales, "de")
    assert t.tr("Hello") == "Hello" and "unavailable" in caplog.text


def test_language_change_listeners(locales):
    t = Translator(locales, "en")
    seen = []
    t.on_change(seen.append)
    t.on_change(lambda code: (_ for _ in ()).throw(RuntimeError()))
    assert t.set_language("fr") == "fr"
    t.set_language("fr")                              # unchanged: no second notification
    assert seen == ["fr"]


def test_bad_format_in_translation_falls_back(tmp_path):
    (tmp_path / "es.json").write_text(json.dumps({"messages": {"{n} x": "{n x"}}), encoding="utf-8")
    assert Translator(tmp_path, "es").tr("{n} x", n=2) == "2 x"


def test_noop_marker():
    assert N_("Processor") == "Processor"
def test_placeholder_named_message():
    from systrail.i18n import tr
    assert tr("error: {message}", message="x") == "error: x"


def test_tr_in_translates_without_switching_language():
    from systrail.i18n import tr_in, translator
    previous = translator().language
    translator().set_language("en")
    try:
        assert tr_in("fr", "yes") == "oui"
        assert tr_in("xx", "yes") == "yes"
        assert tr_in("ja", "Language: {language}", language="X").count("X") == 1
        assert translator().language == "en"
    finally:
        translator().set_language(previous)
