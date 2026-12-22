"""Dashboard tabs: schema, migration, model operations and window behavior."""

from __future__ import annotations

from ui_helpers import NOW, make_history, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig, DashboardTab, PanelConfig  # noqa: E402
from systrail.ui.dashmodel import DashboardEditError, DashboardModel  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


# --- schema -------------------------------------------------------------------------------
def test_default_tabs_all_have_panels_and_unique_ids():
    d = AppConfig().dashboard
    assert [t.id for t in d.tabs] == ["overview", "cpu-memory", "storage-network",
                                      "thermal-power", "system"]
    assert all(d.panels_of(t.id) for t in d.tabs)
    ids = [p.id for p in d.panels]
    assert len(ids) == len(set(ids)) and d.current_tab == "overview"


def test_every_default_panel_is_valid():
    from systrail.ui.dashmodel import validate_panel
    for panel in AppConfig().dashboard.panels:
        validate_panel(panel)


def test_round_trip_keeps_tabs_and_assignment():
    cfg = AppConfig()
    cfg.dashboard.tabs.append(DashboardTab("mine", "Mine"))
    cfg.dashboard.panels[0].tab = "mine"
    cfg.dashboard.current_tab = "mine"
    back = AppConfig.from_dict(cfg.to_dict()).dashboard
    assert back.tabs[-1] == DashboardTab("mine", "Mine")
    assert back.panels[0].tab == "mine" and back.current_tab == "mine"


def test_unknown_tab_falls_back_to_first_tab():
    cfg = AppConfig.from_dict({"dashboard": {
        "tabs": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}],
        "current_tab": "zzz",
        "panels": [{"id": "p", "metrics": ["cpu.usage"], "tab": "nope"}]}})
    d = cfg.dashboard
    assert d.current_tab == "a" and d.tab_of(d.panels[0]) == "a"
    assert [p.id for p in d.panels_of("a")] == ["p"] and d.panels_of("b") == []


def test_invalid_tabs_are_reported():
    cfg = AppConfig.from_dict({"dashboard": {"tabs": [
        {"id": "a", "title": "A"}, {"id": "a", "title": "dup"}, "x", {"id": "", "title": "e"},
        {"id": "t", "title": "  "}]}})
    assert [t.id for t in cfg.dashboard.tabs] == ["a", "t"]
    assert cfg.dashboard.tabs[1].title == "t"
    assert sum("dashboard.tabs" in w for w in cfg.warnings) >= 4
    assert AppConfig.from_dict({"dashboard": {"tabs": "x"}}).dashboard.tabs[0].id == "overview"
    assert AppConfig.from_dict({"dashboard": {"tabs": []}}).dashboard.tabs[0].id == "overview"


def test_migration_of_pre_tab_configuration():
    old = {"dashboard": {"panels": [{"id": "cpu", "metrics": ["cpu.usage"]},
                                    {"id": "custom", "metrics": ["memory.usage"]},
                                    {"id": "temperatures", "metrics": ["cpu.temperature"]}]}}
    d = AppConfig.from_dict(old).dashboard
    tabs = {p.id: p.tab for p in d.panels}
    assert tabs["cpu"] == "overview" and tabs["custom"] == "overview"
    assert tabs["temperatures"] == "thermal-power"
    assert [p.id for p in d.panels].count("temperatures") == 1      # not duplicated
    assert d.panels_of("system")                                      # new tabs populated
    assert not any(p.id == "gpu-gauge" for p in d.panels)             # removed overview panel stays removed


# --- model --------------------------------------------------------------------------------
def model():
    return DashboardModel(AppConfig().dashboard)


def test_add_rename_move_remove_tab():
    m = model()
    d = m.add_tab("My tab")
    assert d.tabs[-1].id == "my-tab" and d.current_tab == "my-tab"
    assert m.add_tab("My tab").tabs[-1].id == "my-tab-2"
    assert m.rename_tab("my-tab", "Renamed").tabs[5].title == "Renamed"
    assert m.move_tab("my-tab", -10).tabs[0].id == "my-tab"
    d = m.remove_tab("my-tab")
    assert "my-tab" not in [t.id for t in d.tabs]


def test_tab_errors():
    m = model()
    for call in (lambda: m.add_tab("  "), lambda: m.rename_tab("overview", ""),
                 lambda: m.rename_tab("nope", "x"), lambda: m.set_current_tab("nope"),
                 lambda: m.move_panel_to_tab("cpu", "nope"),
                 lambda: m.add(PanelConfig("z", "Z", "stat", ["cpu.usage"], 1, "nope"))):
        with pytest.raises(DashboardEditError):
            call()


def test_removing_a_tab_removes_its_panels_and_selects_neighbor():
    m = model()
    m.set_current_tab("system")
    doomed = {p.id for p in m.panels_of("system")}
    d = m.remove_tab("system")
    assert not doomed & {p.id for p in d.panels} and d.current_tab == "thermal-power"


def test_last_tab_cannot_be_removed():
    m = model()
    for tab in m.tabs[1:]:
        m.remove_tab(tab.id)
    with pytest.raises(DashboardEditError):
        m.remove_tab("overview")


def test_move_panel_stays_within_its_tab():
    m = model()
    before = [p.id for p in m.panels_of("system")]
    d = m.move(before[1], -1)
    assert [p.id for p in d.panels_of("system")][:2] == [before[1], before[0]]
    assert [p.id for p in d.panels_of("overview")] == [p.id for p in model().panels_of("overview")]
    assert model().move(before[0], -5).panels_of("system")[0].id == before[0]   # clamped


def test_move_panel_to_another_tab():
    m = model()
    d = m.move_panel_to_tab("cpu", "system")
    assert d.panels_of("system")[-1].id == "cpu"
    assert "cpu" not in [p.id for p in d.panels_of("overview")]


# --- window -------------------------------------------------------------------------------
def window(config=None, changes=None):
    from systrail.ui.dashboard import DashboardWindow
    return DashboardWindow(config or AppConfig(), make_history(), now=lambda: NOW,
                           on_change=(changes.append if changes is not None else None))


def tab_titles(w):
    return [w.tab_bar.tabText(i) for i in range(w.tab_bar.count())]


def test_tab_bar_lists_tabs_and_shows_current_panels():
    w = window()
    assert tab_titles(w)[0] == "Overview" and w.tab_bar.count() == 6
    assert tab_titles(w)[-1] == "System logs"          # fixed tab, not a dashboard tab
    assert [p.config.id for p in w.panels] == \
        [p.id for p in AppConfig().dashboard.panels_of("overview")]


def test_switching_tab_rebuilds_and_saves_quietly():
    changes = []
    w = window(changes=changes)
    w.tab_bar.setCurrentIndex(4)
    assert w.current_tab == "system" and changes[-1].current_tab == "system"
    assert {p.config.id for p in w.panels} == {p.id for p in AppConfig().dashboard.panels_of("system")}


def test_saved_current_tab_is_restored():
    cfg = AppConfig()
    cfg.dashboard.current_tab = "thermal-power"
    w = window(cfg)
    assert w.tab_bar.currentIndex() == 3 and w.current_tab == "thermal-power"


def test_cycle_tab_wraps():
    w = window()
    w.cycle_tab(-1)
    assert w.logs_shown
    w.cycle_tab(-1)
    assert w.current_tab == "system" and not w.logs_shown
    w.cycle_tab(1)
    w.cycle_tab(1)
    assert w.current_tab == "overview" and not w.logs_shown


def test_echoed_save_does_not_rebuild():
    changes = []
    w = window(changes=changes)
    w.tab_bar.setCurrentIndex(1)
    widgets = list(w.panels)
    cfg = w._config.copy()
    w.apply_config(cfg)                            # what the app does after saving
    assert w.panels == widgets


def test_external_change_rebuilds():
    w = window()
    cfg = w._config.copy()
    cfg.dashboard.panels = [p for p in cfg.dashboard.panels if p.id != "cpu"]
    w.apply_config(cfg)
    assert "cpu" not in [p.config.id for p in w.panels]


def test_edit_mode_tab_controls_and_operations():
    changes = []
    w = window(changes=changes)
    w.set_edit_mode(True)
    w.edit_button.setChecked(True)
    assert w.tab_bar.isMovable() and w.tab_bar.tabsClosable()
    assert not w.add_tab_button.isHidden()
    w.add_tab("Lab")
    assert tab_titles(w)[-1] == "Lab" and w.current_tab == "lab" and w.panels == []
    w.add_panel(PanelConfig("x", "X", "stat", ["cpu.usage"], 1, "lab"))
    assert [p.config.id for p in w.panels] == ["x"]
    w.rename_tab("lab", "Bench")
    assert tab_titles(w)[-1] == "Bench"
    w.remove_tab("lab")
    assert w.tab_bar.count() == 5 and all(p.id != "x" for p in changes[-1].panels)
    w.edit_button.setChecked(False)
    assert not w.tab_bar.isMovable() and w.add_tab_button.isHidden()


def test_tab_moved_by_drag_is_saved():
    changes = []
    w = window(changes=changes)
    w.tab_bar.moveTab(0, 2)                        # emits tabMoved, like a drag
    assert [t.id for t in changes[-1].tabs][2] == "overview"
    assert [w.tab_bar.tabData(i) for i in range(5)] == [t.id for t in changes[-1].tabs]


def test_panel_editor_offers_tabs():
    from systrail.ui.dashboard import PanelEditorDialog
    tabs = AppConfig().dashboard.tabs
    dialog = PanelEditorDialog(PanelConfig("p", "P", "stat", ["cpu.usage"], 1, "system"),
                               tabs=tabs)
    assert dialog.tab.count() == 5 and dialog.panel().tab == "system"
    dialog.tab.setCurrentIndex(0)
    assert dialog.panel().tab == "overview"
    assert PanelEditorDialog(PanelConfig("p", "P", "stat", ["cpu.usage"], 1)).panel().tab == ""


# --- external tools -----------------------------------------------------------------------
def tool_names(w):
    return [a.text() for a in w.tools_bar.actions()]


def test_tools_follow_the_tab(monkeypatch):
    from systrail.ui import tools
    monkeypatch.setattr(tools.tools_for, "__defaults__", (lambda _program: None,))
    w = window()
    w.show()
    assert tool_names(w) == [] and not w.tools_bar.isVisible()
    w.show_tab("storage-network")
    assert tool_names(w) == ["Baobab", "Nautilus", "ncdu", "BleachBit"]
    assert w.tools_bar.isVisible()
    monkeypatch.setattr(tools.tools_for, "__defaults__", (lambda program: "/bin/" + program,))
    w.show_logs()
    assert tool_names(w) == ["GNOME Logs"]
    w.show_logs(False)
    assert tool_names(w)[-1] == "GNOME Disks"
    w.close()


def test_tool_zones_are_default_tabs():
    from systrail.ui import tools
    ids = {t.id for t in AppConfig().dashboard.tabs} | {tools.LOGS}
    assert {zone for tool in tools.TOOLS for zone in tool.zones} <= ids


def test_tool_commands():
    import os
    from systrail.ui import tools
    by_program = {t.program: t for t in tools.TOOLS}
    home = os.path.expanduser("~")
    everything = lambda program: "/bin/" + program  # noqa: E731
    assert tools.command_for(by_program["baobab"], everything) == ["baobab"]
    assert tools.command_for(by_program["nautilus"], everything) == \
        ["nautilus", "--new-window", home]
    konsole = {"ncdu", "konsole"}
    assert tools.command_for(by_program["ncdu"], lambda p: p if p in konsole else None) == \
        ["konsole", "-e", "ncdu", home]
    with pytest.raises(tools.NoTerminalError):
        tools.command_for(by_program["ncdu"], lambda p: p if p == "ncdu" else None)
    with pytest.raises(FileNotFoundError):
        tools.command_for(by_program["baobab"], lambda _p: None)


def test_launch_tool_and_messages(monkeypatch):
    from systrail.ui import dashboard, tools
    started, messages = [], []
    monkeypatch.setattr(dashboard.QtWidgets.QMessageBox, "information",
                        lambda *args: messages.append(args[-1]))
    monkeypatch.setattr(tools, "start_detached", started.append)
    monkeypatch.setattr(tools, "command_for", lambda tool: [tool.program])
    w = window()
    w.show_tab("storage-network")
    w.tools_bar.actions()[1].trigger()
    assert started == [["nautilus"]] and not messages

    def missing(tool):
        raise FileNotFoundError(tool.program)
    monkeypatch.setattr(tools, "command_for", missing)
    w.tools_bar.actions()[0].trigger()
    assert "'baobab'" in messages[0]

    def no_terminal(tool):
        raise tools.NoTerminalError(tool.program)
    monkeypatch.setattr(tools, "command_for", no_terminal)
    w.tools_bar.actions()[2].trigger()
    assert "terminal" in messages[1] and len(started) == 1


def test_start_detached_runs_in_its_own_session(tmp_path):
    import os
    import time
    from systrail.ui import tools
    out = tmp_path / "sid"
    tools.start_detached(["sh", "-c", f"ps -o sid= -p $$ > {out}.tmp; mv {out}.tmp {out}"])
    end = time.monotonic() + 5
    while not out.exists() and time.monotonic() < end:
        time.sleep(0.02)
    assert int(out.read_text()) != os.getsid(0)


def test_add_panel_button_stays_hidden_outside_edit_mode():
    from systrail.ui.qt import QtWidgets
    w = window()
    w.show()
    QtWidgets.QApplication.processEvents()
    assert not w.add_button.isVisible()
    w.edit_button.setChecked(True)
    QtWidgets.QApplication.processEvents()
    assert w.add_button.isVisible()
    w.close()
