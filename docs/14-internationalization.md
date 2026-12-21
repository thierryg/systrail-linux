# 14. Internationalization

SysTrail is translated into 11 languages. English is the source language and the fallback.

| Code | Language | Native name | Catalog |
|---|---|---|---|
| `en` | English (default) | English | none, source strings |
| `fr` | French | Français | `fr.json` |
| `de` | German | Deutsch | `de.json` |
| `nl` | Dutch | Nederlands | `nl.json` |
| `es` | Spanish | Español | `es.json` |
| `pt` | Portuguese | Português | `pt.json` |
| `id` | Indonesian | Bahasa Indonesia | `id.json` |
| `zh-Hant` | Traditional Chinese | 繁體中文 | `zh-Hant.json` |
| `ja` | Japanese | 日本語 | `ja.json` |
| `ru` | Russian | Русский | `ru.json` |
| `ko` | Korean | 한국어 | `ko.json` |

## Design

The implementation (`systrail/i18n/__init__.py`) is deliberately small and has no dependency
on gettext or Qt Linguist:

* **Source strings are keys.** Code calls `tr("CPU usage")`. The English text is the key, so the
  code stays readable and an untranslated string still shows correct English.
* **JSON catalogs.** `systrail/i18n/locales/<code>.json`:

  ```json
  {
   "language": "日本語",
   "messages": {
    "About {app}": "{app} について",
    "Add panel": "パネルを追加",
    "CPU usage": "CPU 使用率"
   }
  }
  ```

  JSON is readable by translators, diff-friendly and needs no compilation step (no `.mo`
  files to build in the installer or CMake).
* **Named placeholders.** `tr("Keeps {duration} of history in memory", duration="30 min")`
  uses `str.format_map` with named fields, so translators can reorder them. A missing parameter
  is left as `{name}` (`_SafeDict`) instead of raising. A translation with broken braces falls
  back to the English template with the same parameters. The `message` parameter of `tr` is
  positional-only, so any name can be used for a placeholder.
* **Process-wide singleton.** One `Translator` instance (`translator()`) serves every layer
  and thread: CLI messages, metric labels, alert messages built in the engine thread, the state
  file and the windows. `tr`, `N_` and `set_language` are module-level shortcuts.
* **Lazy loading.** A catalog is read on first use, cached, and protected by a lock. An empty
  value counts as "not translated". A missing or invalid catalog logs a warning and falls back
  to English.
* **Deferred marking.** `N_("text")` returns its argument unchanged. It marks strings that are
  defined at import time (metric labels in the catalog, page titles, `RAPL_ROOT_ONLY`) and
  translated later, when displayed, with `tr(text)`.

## Language selection

`resolve_language(requested, env)`:

1. An explicit code (`fr`, `zh-Hant`) is used as is.
2. `auto` reads `LANGUAGE` (a colon-separated priority list), `LC_ALL`, `LC_MESSAGES` and
   `LANG`, in this order, and takes the first supported value.
3. POSIX locales are normalized: `fr_FR.UTF-8` → `fr`, `pt_BR` → `pt`, `de_AT@euro` → `de`.
   `C` and `POSIX` are skipped.
4. Chinese: `zh_TW`, `zh_HK`, `zh_MO` and `zh_Hant` map to `zh-Hant`. Simplified Chinese
   (`zh_CN`, `zh_SG`) is **skipped**, not mapped to Traditional, so the next candidate or English
   is used.
5. Nothing supported: `en`.

The configured language (`language` in the configuration, General page of the settings, step 1
of the wizard) is applied by `SysTrailApp` at start-up and live after a change.
`Translator.set_language()` notifies its listeners, and the tray menu is rebuilt. The open
dashboard, log and inventory windows call their `retranslate()` method from `apply_config()`. The settings dialog
uses the new language the next time it is opened.

The global `--lang CODE` option applies to every command for the current session. For
`systrail run` (and `dashboard`, `settings`, `--window`), `cmd_run` passes it to
`run_tray(language=...)`: `SysTrailApp` uses it instead of `config.language` and ignores later
`language` changes until the tray quits. The override is never saved; without `--lang` the
configured language applies and follows the settings live.

## What is translated

| Translated | Not translated |
|---|---|
| Menus, windows, dialogs, buttons, tooltips | Metric keys (`cpu.usage`) and configuration keys |
| Metric labels and descriptions (catalog) | Values and units (`°C`, `MiB/s`, `W`) |
| Family names, panel titles of the default dashboard | Log messages from the kernel and programs |
| Alert messages (default templates) and notification titles | User-written alert templates |
| CLI messages, wizard, `doctor` report | Developer log output (`logging`), kept in English for support |
| Inventory titles in text, Markdown and HTML exports | Inventory values and JSON export keys |
| State file `label` fields, so the applets show translated labels | The applets' own few static strings |

The voice engines speak `voice.language`, the interface language by default (`auto`): Piper
looks for a voice of that language, Kokoro maps it to a Kokoro language and voice, eSpeak NG to
an eSpeak voice (see [chapter 8](08-alerting.md#text-to-speech)). `Translator.tr_in(language,
text)` translates one text into another language without changing the current one, which the
dispatcher uses for the spoken text.

Qt's own texts are covered twice. The standard buttons of dialog button boxes (OK, Apply,
Cancel, Restore defaults, Yes/No of the confirmation) get their text from SysTrail's catalogs
(`systrail/ui/qt_i18n.py`, `translate_buttons`, refreshed after Apply), so they are translated
even without Qt's catalogs. `install_qt_translator()` also installs `qtbase_<lang>` from
`QLibraryInfo` (`location(TranslationsPath)` in Qt 5, `path(LibraryPath.TranslationsPath)` in
Qt 6) at start-up and on a language change, for the remaining Qt texts (line edit context
menus, file dialogs). The installer adds the optional packages `qttranslations5-l10n`
(Debian, Ubuntu, Mint), `qt5-qttranslations` (Fedora, RHEL) or `dev-qt/qttranslations`
(Gentoo).

`install.sh`, `uninstall.sh` and `load-and-start-systrail.sh` use the same catalogs through the
shell function `t` and the same yes/no answers as the wizard (see
[chapter 15](15-installation-and-packaging.md#localized-installer)).

## Tooling

`tools/extract_strings.py` keeps the catalogs in sync with the code:

* it parses every `systrail/**/*.py` file with `ast` and collects the string literals passed
  as the first argument of `tr()` or `N_()`;
* it adds the `label` and `description` of every catalog metric;
* it collects the literal first argument of the shell function `t` in `install.sh`,
  `uninstall.sh`, `load-and-start-systrail.sh` and `scripts/lib/*.sh` (`\"`, `\$`, `\\` and
  `` \` `` decoded), and refuses (exit 2) a `t` argument that contains an expansion, which could
  never match a catalog key;
* `--sync` adds missing keys (with an empty value), drops obsolete keys and sorts the catalogs;
* `--check` exits with 1 when a catalog is incomplete (for CI);
* `--pot FILE` writes the source strings as a JSON list for translators.

```console
$ python3 tools/extract_strings.py
512 translatable strings
  de        512/512 translated, 0 obsolete
  ...
  zh-Hant   512/512 translated, 0 obsolete
```

`tests/test_i18n_catalogs.py` enforces the rules for every catalog. Each catalog must be
complete with no obsolete key. Each translation must use exactly the placeholders of its
source string. Formatting every string with dummy parameters must leave no unformatted
placeholder.

## Adding a language

1. Add the code and native name to `LANGUAGES` in `systrail/i18n/__init__.py`. Add the code to
   `LANGUAGES` in `systrail/config/schema.py` and to the wizard's `--language` help.
2. Create `systrail/i18n/locales/<code>.json` with `{"language": "<native name>",
   "messages": {}}` and run `python3 tools/extract_strings.py --sync`.
3. Translate every value. Keep the placeholders and technical tokens (`RAPL`, `PSI`, `--rapl-access`,
   paths) unchanged.
4. Optionally add the TTS mappings: `PIPER_PREFIXES`, `KOKORO_LANGUAGES` and `ESPEAK_VOICES` in
   `alerting/tts.py`, and a Piper voice in `scripts/lib/voices.sh`.
5. Run `make test`.
