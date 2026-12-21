"""Translation of Qt's own texts: standard dialog buttons and the ``qtbase`` catalog.

``QDialogButtonBox`` and ``QMessageBox`` label their standard buttons with Qt's built-in English
texts unless a ``qtbase_<lang>`` translator is installed, and that catalog is an optional
distribution package (``qttranslations5-l10n``, ``qt5-qttranslations``...). So the texts are
set explicitly from SysTrail's catalogs (:func:`translate_buttons`), and the Qt catalog is
installed when available as a complement (:func:`install_qt_translator`) for the remaining Qt
texts (context menus of line edits, file dialogs...).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from systrail.i18n import N_, tr
from systrail.ui.qt import QtCore, QtWidgets

log = logging.getLogger(__name__)

#: Standard button name -> English source text (translated with ``tr`` when applied).
STANDARD_BUTTON_TEXTS: Dict[str, str] = {
    "Ok": N_("OK"),
    "Apply": N_("Apply"),
    "Cancel": N_("Cancel"),
    "Close": N_("Close"),
    "RestoreDefaults": N_("Restore defaults"),
    "Yes": N_("Yes"),
    "No": N_("No"),
}

#: The QTranslator currently installed (kept referenced: Qt does not own it).
_qt_translator: Optional[Any] = None


def _standard_button(name: str) -> Any:
    enum = getattr(QtWidgets.QDialogButtonBox, "StandardButton", QtWidgets.QDialogButtonBox)
    return getattr(enum, name)


def translate_buttons(box: Any) -> None:
    """Set the translated text of every standard button present in a ``QDialogButtonBox``."""
    for name, text in STANDARD_BUTTON_TEXTS.items():
        button = box.button(_standard_button(name))
        if button is not None:
            button.setText(tr(text))


def ask_yes_no(parent: Any, title: str, text: str) -> bool:
    """Modal Yes/No question with translated buttons; True for Yes."""
    enum = getattr(QtWidgets.QMessageBox, "StandardButton", QtWidgets.QMessageBox)
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(getattr(getattr(QtWidgets.QMessageBox, "Icon", QtWidgets.QMessageBox), "Question"))
    box.setWindowTitle(title)
    box.setText(text)
    box.setStandardButtons(enum.Yes | enum.No)
    box.setDefaultButton(enum.No)
    box.button(enum.Yes).setText(tr("Yes"))
    box.button(enum.No).setText(tr("No"))
    exec_ = getattr(box, "exec", None) or getattr(box, "exec_")
    return exec_() == enum.Yes


def qt_translations_dir() -> str:
    """Directory of Qt's own translation catalogs ("" when unknown)."""
    info = QtCore.QLibraryInfo
    try:
        if hasattr(info, "path"):                                   # Qt 6
            return str(info.path(info.LibraryPath.TranslationsPath))
        return str(info.location(info.TranslationsPath))            # Qt 5
    except (AttributeError, TypeError) as exc:
        log.debug("Qt translations path unavailable: %s", exc)
        return ""


def install_qt_translator(app: Any, language: str) -> bool:
    """Install ``qtbase_<language>`` (replacing the previous one); False when unavailable.

    Harmless when the catalog is not installed: SysTrail's own texts do not depend on it.
    """
    global _qt_translator
    if not hasattr(app, "installTranslator"):        # test doubles, headless use
        return False
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    if language == "en":
        return False
    code = language.replace("-Hant", "_TW") if language.startswith("zh") else language
    directory = qt_translations_dir()
    translator = QtCore.QTranslator()
    for name in (f"qtbase_{code}", f"qt_{code}"):
        if directory and translator.load(name, directory):
            app.installTranslator(translator)
            _qt_translator = translator
            log.debug("Qt translation %s loaded from %s", name, directory)
            return True
    return False
