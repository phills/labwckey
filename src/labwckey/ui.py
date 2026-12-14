"""GTK 3 front end: a keybind editor for labwc's rc.xml.

The layout follows obkey (the Openbox key editor this project is derived from):
a key tree on the left, the actions bound to the selected key on the right.
Everything labwc-specific lives in the details - per-keybind attributes that
Openbox never had, the vocabulary from labwc-actions(5), a key grabber that
speaks XKB keysym names, and a save step that reloads the running compositor.
"""

import copy
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import keys
from .actions_gen import ACTION_NAMES, ACTIONS
from .defaults import DEFAULT_KEYBINDS
from .model import (
    BASE_CONFIG_CANDIDATES, Action, Comment, Config, Keybind, RawNode,
    base_config_candidates, install_base_config, read_base_config,
    read_provenance,
)

APP_NAME = "labwc Keybinds"
COL_ITEM, COL_LABEL, COL_TEXT, COL_SUMMARY, COL_BADGE = range(5)

FLAG_TOOLTIPS = {
    "onRelease": "Trigger when the key is released instead of pressed.\n"
                 "This is how a bare Super key opens a launcher:\n"
                 '<keybind key="Super_L" onRelease="yes">.',
    "layoutDependent": "Match the keysym for the active keyboard layout rather\n"
                       "than the physical key. Needed for keys that only exist\n"
                       "in one layout.",
    "allowWhenLocked": "Also trigger while the session is locked. Rare, and a\n"
                       "security consideration: think twice about binding\n"
                       "commands that open windows.",
    "overrideInhibition": "Trigger even if the focused window inhibits shortcuts\n"
                          "(fullscreen games, VMs).",
}

KEY_REFERENCE = """labwc keybind syntax

  Modifiers (any order, joined with '-'):
    S  shift      C  ctrl       A  alt / Mod1
    W  super      M  meta       H  hyper

  Key: an XKB keysym name - Return, Tab, space, Escape, Left,
       XF86AudioMute, comma, 1, a ...

  A bare modifier is its own keysym: Super_L, Alt_L, Shift_L.
  Pair that with onRelease="yes" to make a "tap Super" binding.

  labwc has no key chains ("W-a W-b") and no multiple
  combinations in one keybind ("W-a A-b"). Add a second
  <keybind> for that.
"""


def tool_button(icon_name, tooltip, callback):
    button = Gtk.ToolButton()
    button.set_icon_name(icon_name)
    button.set_tooltip_text(tooltip)
    button.connect("clicked", callback)
    return button


def scrolled(widget):
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_shadow_type(Gtk.ShadowType.IN)
    scroll.add(widget)
    return scroll


class GrabDialog(Gtk.Dialog):
    """Modal 'press a key' capture window.

    Returns a labwc key string through `self.result`, plus `self.standalone`
    when the captured key was a modifier on its own.
    """

    def __init__(self, parent, current=""):
        Gtk.Dialog.__init__(
            self, title="Capture key combination", transient_for=parent, modal=True,
            destroy_with_parent=True,
        )
        self.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        self.set_default_size(380, -1)
        self.result = None
        self.standalone = False

        box = self.get_content_area()
        box.set_spacing(8)
        box.set_border_width(14)
        self.preview = Gtk.Label()
        self.preview.set_markup("<big>%s</big>" % GLib.markup_escape_text(
            keys.label_of(current) if current else "press a combination..."))
        self.preview.set_xalign(0)
        box.add(self.preview)
        hint = Gtk.Label(label="Esc cancels.\nA modifier on its own is captured as "
                               "Super_L / Alt_L / ... and suggests onRelease.",
                         xalign=0)
        hint.get_style_context().add_class("dim-label")
        box.add(hint)
        self.connect("key-press-event", self._on_key_press)
        self.show_all()

    def _on_key_press(self, _widget, event):
        name = keys.name_of_keyval(event.keyval)
        if name == "Escape":
            self.response(Gtk.ResponseType.CANCEL)
            return True
        mask = event.state & Gtk.accelerator_get_default_mod_mask()
        if keys.is_standalone_modifier(name):
            self.result, self.standalone = name, True
        else:
            self.result = keys.from_gtk(event.keyval, mask)
            if not self.result:
                return True
        self.preview.set_markup("<big>%s</big>" % GLib.markup_escape_text(
            keys.label_of(self.result)))

        def accept():
            self.response(Gtk.ResponseType.OK)
            return False  # one-shot: do not run the timeout again

        # Let the label paint the captured combination before the dialog closes.
        GLib.timeout_add(120, accept)
        return True


class KeybindEditor:
    """The right-hand pane for the selected <keybind>."""

    def __init__(self, parent, on_change):
        self.parent = parent
        self.on_change = on_change
        self.keybind = None
        self.doc = None  # set by App so the XML preview has an owner document

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.widget.set_border_width(6)

        frame = Gtk.Frame(label="Keybind")
        grid = Gtk.Grid(column_spacing=6, row_spacing=6, border_width=8)
        frame.add(grid)
        self.widget.pack_start(frame, False, False, 0)

        self.key_entry = Gtk.Entry()
        self.key_entry.set_placeholder_text("Super+Shift+1   or   Super Return   or   W-S-1")
        self.key_entry.set_tooltip_text(
            "Type the hotkey the way you think of it: Ctrl+Alt+t, Super+Shift+1, "
            "alt space. Full modifier words or labwc codes both work.\n"
            "Press Enter (or leave the field) to tidy it up.")
        self.key_entry.connect("changed", self._key_changed)
        self.key_entry.connect("activate", self._key_committed)
        self.key_entry.connect("focus-out-event", self._key_committed)
        grab = Gtk.Button(label="Grab…")
        grab.set_size_request(90, -1)
        grab.set_tooltip_text("Press a key combination and capture it")
        grab.connect("clicked", self._grab)

        self.preview = Gtk.Label(xalign=0)
        self.preview.set_ellipsize(Pango.EllipsizeMode.END)

        grid.attach(self.key_entry, 0, 0, 2, 1)
        grid.attach(self.preview, 0, 1, 1, 1)
        grid.attach(grab, 2, 0, 1, 1)

        self.flag_buttons = {}
        flags_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        for flag in ("onRelease", "layoutDependent", "allowWhenLocked", "overrideInhibition"):
            check = Gtk.CheckButton(label=flag)
            check.set_tooltip_text(FLAG_TOOLTIPS[flag])
            check.connect("toggled", self._flag_toggled, flag)
            self.flag_buttons[flag] = check
            flags_box.pack_start(check, False, False, 0)
        grid.attach(flags_box, 0, 2, 3, 1)

        self.xml_view = Gtk.TextView()
        self.xml_view.set_editable(False)
        self.xml_view.set_monospace(True)
        expander = Gtk.Expander(label="XML for this keybind")
        expander.add(scrolled(self.xml_view))
        self.widget.pack_start(expander, False, False, 0)

        self.action_editor = ActionEditor(on_change)
        self.widget.pack_start(self.action_editor.widget, True, True, 0)

    def set_keybind(self, keybind):
        self.keybind = keybind
        for widget in [self.key_entry] + list(self.flag_buttons.values()):
            widget.set_sensitive(keybind is not None)
        if keybind is None:
            self._set_entry_text("")
            self.preview.set_text("")
            self.action_editor.set_actions(None)
            self._refresh_xml()
            return
        self._set_entry_text(keys.human_of(keybind.key))
        for flag, check in self.flag_buttons.items():
            check.handler_block_by_func(self._flag_toggled)
            check.set_active(bool(keybind.flags.get(flag)))
            check.handler_unblock_by_func(self._flag_toggled)
        self._refresh_preview()
        self._refresh_xml()
        self.action_editor.set_actions(keybind)

    def _set_entry_text(self, text):
        self.key_entry.handler_block_by_func(self._key_changed)
        self.key_entry.set_text(text)
        self.key_entry.handler_unblock_by_func(self._key_changed)

    def _refresh_preview(self):
        if self.keybind is None:
            return
        typed = self.key_entry.get_text().strip()
        if not typed:
            self.preview.set_markup("<span foreground='#c01c28'>no key set</span>")
            return
        labwc = self.keybind.key
        if not keys.is_known_key(labwc):
            self.preview.set_markup(
                "<span foreground='#c01c28'>labwc does not know a key called "
                "<b>%s</b></span>" % GLib.markup_escape_text(
                    keys.split_combination(labwc)[1] or labwc))
            return
        parts = []
        label = keys.label_of(labwc)
        if label and label.lower() != labwc.lower():
            parts.append(GLib.markup_escape_text(label))
        parts.append("<tt>%s</tt>" % GLib.markup_escape_text(labwc))
        if self.keybind.flags.get("onRelease"):
            parts.append("on release")
        standalone = keys.is_standalone_modifier(keys.split_combination(labwc)[1])
        text = "  ·  ".join(parts)
        if standalone:
            text += "  ·  <i>tip: tick onRelease for a tap-the-key binding</i>"
        self.preview.set_markup(text)

    def _key_changed(self, entry):
        if self.keybind is None:
            return
        self.keybind.key = keys.parse_human(entry.get_text())
        self._refresh_preview()
        self._refresh_xml()
        self.on_change()

    def _key_committed(self, *_args):
        """Tidy the entry into its canonical, unambiguous form."""
        if self.keybind is None:
            return False
        self._set_entry_text(keys.human_of(self.keybind.key))
        self._refresh_preview()
        return False

    def _refresh_xml(self):
        """Show the exact XML that will be written for this keybind."""
        buffer = self.xml_view.get_buffer()
        if self.keybind is None or self.doc is None:
            buffer.set_text("")
            return
        buffer.set_text(self.keybind.to_dom(self.doc).toprettyxml(indent="  ").strip())

    def _flag_toggled(self, check, flag):
        if self.keybind is None:
            return
        self.keybind.flags[flag] = check.get_active()
        self._refresh_preview()
        self._refresh_xml()
        self.on_change()

    def _grab(self, _button):
        dialog = GrabDialog(self.parent, self.key_entry.get_text().strip())
        response = dialog.run()
        captured, standalone = dialog.result, dialog.standalone
        dialog.destroy()
        if response != Gtk.ResponseType.OK or not captured:
            return
        self.key_entry.set_text(keys.human_of(captured))
        if standalone:
            self.flag_buttons["onRelease"].set_active(True)


class ActionEditor:
    """Bottom-right: the actions bound to one keybind, plus their arguments."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.keybind = None
        self.action = None

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        frame = Gtk.Frame(label="Actions")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_border_width(6)
        frame.add(box)
        self.widget.pack_start(frame, True, True, 0)

        toolbar = Gtk.Toolbar()
        toolbar.set_style(Gtk.ToolbarStyle.ICONS)
        toolbar.set_icon_size(Gtk.IconSize.SMALL_TOOLBAR)
        toolbar.insert(tool_button("list-add", "Add action", self._add), -1)
        toolbar.insert(tool_button("list-remove", "Remove action", self._remove), -1)
        toolbar.insert(Gtk.SeparatorToolItem(), -1)
        toolbar.insert(tool_button("go-up", "Move up", lambda b: self._move(-1)), -1)
        toolbar.insert(tool_button("go-down", "Move down", lambda b: self._move(1)), -1)
        sep = Gtk.SeparatorToolItem()
        sep.set_expand(True)
        sep.set_draw(False)
        toolbar.insert(sep, -1)
        self.type_combo = Gtk.ComboBoxText()
        for name in ACTION_NAMES:
            self.type_combo.append_text(name)
        self.type_combo.set_tooltip_text("Action type")
        self.type_combo.connect("changed", self._type_changed)
        type_item = Gtk.ToolItem()
        type_item.add(self.type_combo)
        toolbar.insert(type_item, -1)
        box.pack_start(toolbar, False, False, 0)

        self.store = Gtk.ListStore(str)
        self.view = Gtk.TreeView(model=self.store)
        self.view.set_size_request(-1, 90)
        column = Gtk.TreeViewColumn("Bound actions", Gtk.CellRendererText(), text=0)
        self.view.append_column(column)
        self.view.get_selection().connect("changed", self._selection_changed)
        box.pack_start(scrolled(self.view), True, True, 0)

        self.args_frame = Gtk.Frame(label="Action arguments")
        self.args_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.args_frame.add(self.args_box)
        self.widget.pack_start(self.args_frame, True, True, 0)

    # -- state -------------------------------------------------------------
    def set_actions(self, keybind):
        self.keybind = keybind
        self.action = None
        self.refresh_list(select_index=0 if keybind and keybind.actions else None)
        self._rebuild_args()
        self.widget.set_sensitive(keybind is not None)

    def refresh_list(self, select_index=None):
        if select_index is None:
            index = self._index_of(self.action)
        else:
            index = select_index
        self.store.clear()
        if self.keybind is None:
            return
        for action in self.keybind.actions:
            self.store.append([action.summary()])
        if index is not None and 0 <= index < len(self.store):
            self.view.get_selection().select_path(Gtk.TreePath.new_from_indices([index]))

    def _index_of(self, action):
        if action is None or self.keybind is None:
            return None
        try:
            return self.keybind.actions.index(action)
        except ValueError:
            return None

    def _selected_action(self):
        model, it = self.view.get_selection().get_selected()
        if it is None or self.keybind is None:
            return None, None
        index = model.get_path(it).get_indices()[0]
        if index >= len(self.keybind.actions):
            return None, None
        return self.keybind.actions[index], index

    # -- callbacks -----------------------------------------------------------
    def _selection_changed(self, _selection):
        action, _index = self._selected_action()
        self.action = action
        self._rebuild_args()

    def _type_changed(self, combo):
        if self.action is None:
            return
        name = combo.get_active_text()
        if not name or name == self.action.name:
            return
        self.action.mutate(name)
        self.refresh_list()
        self._rebuild_args()
        self.on_change()

    def _add(self, _button):
        if self.keybind is None:
            return
        action = Action("Execute")
        self.keybind.actions.append(action)
        self.refresh_list(select_index=len(self.keybind.actions) - 1)
        self.on_change()

    def _remove(self, _button):
        action, index = self._selected_action()
        if action is None:
            return
        del self.keybind.actions[index]
        self.action = None
        self.refresh_list(select_index=min(index, len(self.keybind.actions) - 1))
        self._rebuild_args()
        self.on_change()

    def _move(self, delta):
        action, index = self._selected_action()
        if action is None:
            return
        target = index + delta
        if not 0 <= target < len(self.keybind.actions):
            return
        actions = self.keybind.actions
        actions[index], actions[target] = actions[target], actions[index]
        self.refresh_list(select_index=target)
        self.on_change()

    # -- argument widgets ------------------------------------------------------
    def _rebuild_args(self):
        for child in self.args_box.get_children():
            child.destroy()
        self.type_combo.handler_block_by_func(self._type_changed)
        if self.action is not None and self.action.name in ACTION_NAMES:
            self.type_combo.set_active(ACTION_NAMES.index(self.action.name))
        else:
            self.type_combo.set_active(-1)
        self.type_combo.handler_unblock_by_func(self._type_changed)

        if self.action is None:
            self.args_frame.set_label("Action arguments")
            self._placeholder("Select an action to edit its arguments.")
            return
        if self.action.raw is not None:
            self.args_frame.set_label("Action arguments - preserved verbatim")
            self._placeholder(
                "'%s' is not modelled by this editor (nested XML). It is written\n"
                "back unchanged; edit it in a text editor if needed." % self.action.name)
            return

        spec = ACTIONS.get(self.action.name, {"args": [], "help": ""})
        self.args_frame.set_label("Action arguments - %s" % self.action.name)
        if spec.get("raw"):
            self._placeholder("This conditional action is preserved verbatim.")
            return

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        help_label = Gtk.Label(label=spec.get("help", ""), xalign=0, wrap=True)
        help_label.get_style_context().add_class("dim-label")
        box.pack_start(help_label, False, False, 0)

        if not spec["args"]:
            box.pack_start(Gtk.Label(label="Takes no arguments.", xalign=0), False, False, 0)
        grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        for row, arg in enumerate(spec["args"]):
            value = self.action.options.get(arg["name"], arg["default"])
            label = Gtk.Label(label=arg["name"], xalign=0)
            label.set_tooltip_text(arg.get("help") or arg["name"])
            widget = self._widget_for(arg, value)
            widget.set_tooltip_text(arg.get("help") or arg["name"])
            grid.attach(label, 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        box.pack_start(grid, False, False, 0)
        self.args_box.pack_start(box, False, False, 0)
        self.args_box.show_all()

    def _placeholder(self, text):
        label = Gtk.Label(label=text, xalign=0, wrap=True)
        label.get_style_context().add_class("dim-label")
        self.args_box.pack_start(label, False, False, 6)
        self.args_box.show_all()

    def _widget_for(self, arg, value):
        name = arg["name"]

        def store(new_value, explicit=True):
            if self.action is None:
                return
            self.action.options[name] = str(new_value)
            if explicit:
                self.action.explicit.add(name)
            self.refresh_list()
            self.on_change()

        if arg["type"] == "bool":
            check = Gtk.CheckButton()
            check.set_active(str(value).lower() in ("yes", "true", "1"))
            check.connect("toggled", lambda w: store("yes" if w.get_active() else "no"))
            return check

        if arg["type"] == "enum":
            combo = Gtk.ComboBoxText.new_with_entry()
            for choice in arg["choices"] or []:
                combo.append_text(choice)
            entry = combo.get_child()
            entry.set_text(str(value))
            entry.connect("changed", lambda w: store(w.get_text()))
            return combo

        entry = Gtk.Entry()
        entry.set_text(str(value))
        entry.connect("changed", lambda w: store(w.get_text()))
        return entry


class App:
    def __init__(self, path=None):
        self.path = path or os.path.expanduser("~/.config/labwc/rc.xml")
        self.config = Config().load(self.path)
        self.current = None
        self.auto_reload = True

        self.window = Gtk.Window()
        self.window.set_default_size(1040, 680)
        self.window.set_title(APP_NAME)
        self.window.connect("delete-event", self._on_delete)
        self.window.set_titlebar(self._build_header())

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.pack1(self._build_left(), True, False)
        paned.pack2(self._build_right(), True, False)
        root_box.pack_start(paned, True, True, 0)
        root_box.pack_start(self._build_status(), False, False, 0)
        self.window.add(root_box)

        self.window.connect("key-press-event", self._on_window_key)
        self.keybind_editor.doc = self.config.doc
        self.refresh()
        self.window.show_all()
        paned.set_position(430)

    # -- construction ---------------------------------------------------------
    def _build_header(self):
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_NAME)
        header.set_subtitle(self._pretty_path())

        self.save_button = Gtk.Button()
        self.save_button.set_image(Gtk.Image.new_from_icon_name(
            "document-save-symbolic", Gtk.IconSize.BUTTON))
        self.save_button.set_tooltip_text("Save and reload labwc (Ctrl+S)")
        self.save_button.connect("clicked", lambda b: self.save())
        header.pack_start(self.save_button)

        menu_button = Gtk.MenuButton()
        menu_button.set_image(Gtk.Image.new_from_icon_name(
            "open-menu-symbolic", Gtk.IconSize.BUTTON))
        menu = Gtk.Menu()
        for label, callback in (
            ("_Revert to saved file", self.revert),
            ("Use the labwc _base config…", self.copy_base_config),
            ("_Reload labwc", lambda *a: self.reload_compositor()),
            ("Show l_abwc built-in defaults", self.show_defaults),
            ("Keybind syntax _reference", self.show_reference),
            ("_About", self.show_about),
        ):
            item = Gtk.MenuItem(label=label.replace("_", "", 1))
            item.connect("activate", callback)
            menu.append(item)
        menu.show_all()
        menu_button.set_popup(menu)
        header.pack_end(menu_button)
        return header

    def _pretty_path(self):
        home = os.path.expanduser("~")
        path = self.path
        return path.replace(home, "~", 1) if path.startswith(home) else path

    def _build_left(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_border_width(6)

        toolbar = Gtk.Toolbar()
        toolbar.set_style(Gtk.ToolbarStyle.ICONS)
        toolbar.set_icon_size(Gtk.IconSize.SMALL_TOOLBAR)
        toolbar.insert(tool_button("list-add", "Add keybind",
                                   lambda b: self.add_keybind()), -1)
        toolbar.insert(tool_button("insert-text", "Add section comment",
                                   lambda b: self.add_comment()), -1)
        toolbar.insert(tool_button("edit-copy", "Duplicate keybind",
                                   lambda b: self.duplicate_keybind()), -1)
        toolbar.insert(tool_button("list-remove", "Remove selected row",
                                   lambda b: self.remove_selected()), -1)
        toolbar.insert(Gtk.SeparatorToolItem(), -1)
        toolbar.insert(tool_button("go-up", "Move up",
                                   lambda b: self.move_selected(-1)), -1)
        toolbar.insert(tool_button("go-down", "Move down",
                                   lambda b: self.move_selected(1)), -1)
        box.pack_start(toolbar, False, False, 0)

        search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Filter keybinds…  (Ctrl+F)")
        self.search.connect("search-changed", lambda e: self._apply_filter())
        search_box.pack_start(self.search, True, True, 0)

        self.defaults_check = Gtk.CheckButton(label="<default />")
        self.defaults_check.set_tooltip_text(
            "Load labwc's built-in keybinds as well (<keyboard><default />).\n"
            "Unticking it removes the element, so only your own keybinds apply.")
        self.defaults_check.connect("toggled", self._toggle_defaults)
        search_box.pack_start(self.defaults_check, False, False, 0)
        box.pack_start(search_box, False, False, 0)

        self.store = Gtk.ListStore(object, str, str, str, str)
        self.filtered = Gtk.TreeModelFilter(child_model=self.store)
        self.filtered.set_visible_func(self._visible)

        self.view = Gtk.TreeView(model=self.filtered)
        self.view.set_tooltip_column(COL_SUMMARY)
        column = Gtk.TreeViewColumn("Key")
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        column.pack_start(renderer, True)
        column.set_cell_data_func(renderer, self._render_key)
        column.set_resizable(True)
        column.set_min_width(180)
        self.view.append_column(column)

        column = Gtk.TreeViewColumn("Action")
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        column.pack_start(renderer, True)
        column.add_attribute(renderer, "text", COL_SUMMARY)
        column.set_cell_data_func(renderer, self._render_summary)
        column.set_resizable(True)
        self.view.append_column(column)

        self.view.get_selection().connect("changed", self._selection_changed)
        self.view.connect("key-press-event", self._on_tree_key)
        box.pack_start(scrolled(self.view), True, True, 0)
        self.left = box
        return box

    def _build_right(self):
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        self.keybind_editor = KeybindEditor(self.window, self._edited)
        self.stack.add_named(self.keybind_editor.widget, "keybind")

        comment_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        comment_box.set_border_width(6)
        frame = Gtk.Frame(label="Section comment")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.set_border_width(8)
        self.comment_entry = Gtk.Entry()
        self.comment_entry.set_placeholder_text("Media keys")
        self.comment_entry.connect("changed", self._comment_changed)
        inner.pack_start(Gtk.Label(label="Written as <!-- … --> inside <keyboard>.",
                                   xalign=0), False, False, 0)
        inner.pack_start(self.comment_entry, False, False, 0)
        frame.add(inner)
        comment_box.pack_start(frame, False, False, 0)
        self.stack.add_named(comment_box, "comment")

        raw_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        raw_box.set_border_width(6)
        frame = Gtk.Frame(label="Preserved element")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.set_border_width(8)
        self.raw_label = Gtk.Label(xalign=0, wrap=True)
        self.raw_text = Gtk.TextView()
        self.raw_text.set_editable(False)
        self.raw_text.set_monospace(True)
        self.raw_text.set_size_request(-1, 120)
        inner.pack_start(self.raw_label, False, False, 0)
        inner.pack_start(scrolled(self.raw_text), True, True, 0)
        frame.add(inner)
        raw_box.pack_start(frame, True, True, 0)
        self.stack.add_named(raw_box, "raw")

        empty = Gtk.Label(label="Select a keybind, or press the + button to create one.")
        empty.set_justify(Gtk.Justification.CENTER)
        self.stack.add_named(empty, "empty")
        return self.stack

    def _build_status(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.set_border_width(4)
        self.status_label = Gtk.Label(xalign=0)
        bar.pack_start(self.status_label, True, True, 6)
        self.conflict_label = Gtk.Label()
        bar.pack_end(self.conflict_label, False, False, 6)
        return bar

    # -- list handling ---------------------------------------------------------
    def _visible(self, model, it, _data=None):
        needle = self.search.get_text().strip().lower()
        if not needle:
            return True
        item = model.get_value(it, COL_ITEM)
        haystack = " ".join((model.get_value(it, COL_LABEL),
                             model.get_value(it, COL_TEXT),
                             model.get_value(it, COL_SUMMARY))).lower()
        # Section comments stay visible so a filtered list still reads as groups.
        if isinstance(item, Comment):
            return True
        return needle in haystack

    def _apply_filter(self):
        self.filtered.refilter()

    def refresh(self, keep_selection=True):
        selected = self.current if keep_selection else None
        conflicts = self.config.conflicts()
        shadowed = self.config.shadowed_defaults()
        self.store.clear()
        for item in self.config.items:
            if isinstance(item, Keybind):
                norm = keys.normalise_for_compare(item.key)
                badge = ""
                if norm in conflicts:
                    badge = "⚠ duplicate"
                elif norm in shadowed:
                    badge = "overrides default"
                self.store.append([item, keys.label_of(item.key) or "(unset)",
                                   item.key, item.summary(), badge])
            elif isinstance(item, Comment):
                self.store.append([item, "— %s —" % item.text, "", "", ""])
            else:
                self.store.append([item, item.tag, "", item.summary(), "settings"])
        self.defaults_check.handler_block_by_func(self._toggle_defaults)
        self.defaults_check.set_active(self.config.has_default())
        self.defaults_check.handler_unblock_by_func(self._toggle_defaults)
        if selected is not None:
            self._select_item(selected)
        else:
            # Land on a keybind, not on a comment or a preserved element.
            for row in self.store:
                if isinstance(row[COL_ITEM], Keybind):
                    path = self.filtered.convert_child_path_to_path(row.path)
                    if path is not None:
                        self.view.get_selection().select_path(path)
                    break
        self._update_status()

    def _select_item(self, item):
        for row in self.store:
            if row[COL_ITEM] is item:
                path = self.filtered.convert_child_path_to_path(row.path)
                if path is not None:
                    self.view.get_selection().select_path(path)
                    self.view.scroll_to_cell(path, None, False, 0, 0)
                break

    def _selected_item(self):
        model, it = self.view.get_selection().get_selected()
        if it is None:
            return None
        return model.get_value(it, COL_ITEM)

    def _selection_changed(self, _selection):
        item = self._selected_item()
        self.current = item
        if isinstance(item, Keybind):
            self.stack.set_visible_child_name("keybind")
            self.keybind_editor.set_keybind(item)
        elif isinstance(item, Comment):
            self.stack.set_visible_child_name("comment")
            self.comment_entry.handler_block_by_func(self._comment_changed)
            self.comment_entry.set_text(item.text)
            self.comment_entry.handler_unblock_by_func(self._comment_changed)
        elif isinstance(item, RawNode):
            self.stack.set_visible_child_name("raw")
            self.raw_label.set_text(
                "This element is written back exactly as it is. labwc reads it "
                "outside of the keybind list (for example <default />, "
                "<layoutScope>, <repeatRate>, <numlock>).")
            buffer = self.raw_text.get_buffer()
            buffer.set_text(item.node.toprettyxml(indent="  ").strip())
        else:
            self.stack.set_visible_child_name("empty")

    def _update_status(self):
        count = len(self.config.keybinds)
        issues = self.config.issues()
        conflicts = len(self.config.conflicts())
        text = "%d keybind%s" % (count, "" if count == 1 else "s")
        if self.config.has_default():
            text += " · built-in defaults loaded"
        if self.config.dirty:
            text += " · unsaved changes"
        self.status_label.set_text(text)
        if conflicts:
            self.conflict_label.set_markup(
                "<span foreground='#c01c28'>%d conflicting key%s</span>"
                % (conflicts, "" if conflicts == 1 else "s"))
        else:
            self.conflict_label.set_text("")
        self.save_button.set_sensitive(True)

    def _edited(self, *_args):
        self.config.mark_dirty()
        # Keep the row in sync without losing the current selection.
        model, it = self.view.get_selection().get_selected()
        if it is not None:
            item = model.get_value(it, COL_ITEM)
            child_iter = self.filtered.convert_iter_to_child_iter(it)
            if isinstance(item, Keybind):
                self.store.set(child_iter,
                               COL_LABEL, keys.label_of(item.key) or "(unset)",
                               COL_TEXT, item.key,
                               COL_SUMMARY, item.summary())
            elif isinstance(item, Comment):
                self.store.set(child_iter, COL_LABEL, "— %s —" % item.text)
        self._update_status()

    def _render_key(self, _column, renderer, model, it, _data=None):
        item = model.get_value(it, COL_ITEM)
        renderer.set_property("text", model.get_value(it, COL_LABEL))
        if isinstance(item, Comment):
            renderer.set_property("style", Pango.Style.ITALIC)
            renderer.set_property("foreground", "#8a8a8a")
        elif isinstance(item, RawNode):
            renderer.set_property("style", Pango.Style.ITALIC)
            renderer.set_property("foreground", "#8a8a8a")
        else:
            renderer.set_property("style", Pango.Style.NORMAL)
            renderer.set_property("foreground", None)
        if isinstance(item, Keybind) and not item.actions:
            renderer.set_property("foreground", "#8a8a8a")

    def _render_summary(self, _column, renderer, model, it, _data=None):
        item = model.get_value(it, COL_ITEM)
        badge = model.get_value(it, COL_BADGE)
        summary = model.get_value(it, COL_SUMMARY)
        if badge and badge.startswith("⚠"):
            renderer.set_property("text", "%s   %s" % (badge, summary))
            renderer.set_property("foreground", "#c01c28")
        elif badge:
            renderer.set_property("text", "%s   %s" % (badge, summary))
            renderer.set_property("foreground", "#9a6a00")
        else:
            renderer.set_property("text", summary)
            renderer.set_property("foreground", "#8a8a8a" if isinstance(item, (Comment, RawNode)) else None)

    # -- editing commands -------------------------------------------------------
    def add_keybind(self):
        item = self._selected_item()
        keybind = Keybind(key="W-", actions=[Action("Execute")])
        index = len(self.config.items)
        if isinstance(item, Keybind):
            index = self.config.items.index(item) + 1
        self.config.items.insert(index, keybind)
        self.config.mark_dirty()
        self.refresh(keep_selection=False)
        self._select_item(keybind)
        self.keybind_editor.key_entry.grab_focus()
        self.keybind_editor.key_entry.set_position(-1)

    def add_comment(self):
        item = self._selected_item()
        comment = Comment("New section")
        index = len(self.config.items)
        if isinstance(item, Keybind):
            index = self.config.items.index(item) + 1
        self.config.items.insert(index, comment)
        self.config.mark_dirty()
        self.refresh(keep_selection=False)
        self._select_item(comment)
        self.comment_entry.grab_focus()
        self.comment_entry.select_region(0, -1)

    def duplicate_keybind(self):
        item = self._selected_item()
        if not isinstance(item, Keybind):
            return
        clone = Keybind(key=item.key)
        clone.flags = dict(item.flags)
        clone.extra_attrs = dict(item.extra_attrs)
        clone.actions = [copy.deepcopy(action) for action in item.actions]
        self.config.items.insert(self.config.items.index(item) + 1, clone)
        self.config.mark_dirty()
        self.refresh(keep_selection=False)
        self._select_item(clone)

    def remove_selected(self):
        item = self._selected_item()
        if item is None:
            return
        index = self.config.items.index(item)
        del self.config.items[index]
        self.config.mark_dirty()
        self.current = None
        self.refresh(keep_selection=False)
        remaining = len(self.store)
        if remaining:
            self.view.get_selection().select_path(
                Gtk.TreePath.new_from_indices([min(index, remaining - 1)]))

    def move_selected(self, delta):
        item = self._selected_item()
        if item is None:
            return
        items = self.config.items
        index = items.index(item)
        target = index + delta
        if not 0 <= target < len(items):
            return
        items[index], items[target] = items[target], items[index]
        self.config.mark_dirty()
        self.refresh()
        self._select_item(item)

    def _toggle_defaults(self, check):
        existing = [i for i in self.config.items
                    if isinstance(i, RawNode) and i.tag == "default"]
        if check.get_active() and not existing:
            node = self.config.doc.createElement("default")
            self.config.items.insert(0, RawNode(node))
            self.config.mark_dirty()
        elif not check.get_active():
            for node in existing:
                self.config.items.remove(node)
            self.config.mark_dirty()
        self.refresh()

    def _comment_changed(self, entry):
        item = self._selected_item()
        if not isinstance(item, Comment):
            return
        item.text = entry.get_text()
        self.config.mark_dirty()
        self._edited()

    # -- saving ----------------------------------------------------------------
    def save(self):
        issues = self.config.issues()
        if issues:
            dialog = Gtk.MessageDialog(
                transient_for=self.window, modal=True,
                message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.NONE,
                text="labwc will not honour %d of these keybinds" % len(issues))
            dialog.format_secondary_text("\n".join("• " + issue for issue in issues[:12])
                                         + ("\n…" if len(issues) > 12 else ""))
            dialog.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                               "Save _anyway", Gtk.ResponseType.OK)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.OK:
                return
        try:
            self.config.save()
        except OSError as exc:
            self._error("Could not write %s" % self.path, str(exc))
            return
        message = "Saved %s" % self._pretty_path()
        if self.auto_reload:
            ok, detail = self.config.reconfigure()
            message += " · " + detail if ok else " · " + detail
        self.status_label.set_text(message)
        self._update_status()
        self.status_label.set_text("%s (backup: %s.bak)" % (message, os.path.basename(self.path)))

    def reload_compositor(self):
        ok, detail = self.config.reconfigure()
        (self._info if ok else self._error)("Reload labwc", detail)

    def revert(self):
        if self.config.dirty:
            dialog = Gtk.MessageDialog(
                transient_for=self.window, modal=True,
                message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
                text="Discard unsaved changes?")
            dialog.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                               "_Discard", Gtk.ResponseType.OK)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.OK:
                return
        self.config = Config().load(self.path)
        self.keybind_editor.doc = self.config.doc
        self.current = None
        self.refresh(keep_selection=False)

    # -- base config ---------------------------------------------------------------
    def copy_base_config(self):
        """Offer the configs labwc ships and replace rc.xml with the chosen one."""
        sources = base_config_candidates()
        if not sources:
            self._error("No base config found",
                        "labwc does not ship a base rc.xml on this system. "
                        "Looked in:\n\n" + "\n".join(BASE_CONFIG_CANDIDATES))
            return

        dialog = Gtk.Dialog(title="Use the labwc base config",
                            transient_for=self.window, modal=True)
        dialog.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                           "_Replace", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.set_default_size(640, -1)
        area = dialog.get_content_area()
        area.set_spacing(8)
        area.set_border_width(12)

        intro = Gtk.Label(xalign=0, wrap=True)
        intro.set_text(
            "Replace %s with a copy of the config shipped by labwc.\n"
            "Your current file is kept as %s.bak first."
            % (self._pretty_path(), os.path.basename(self.path)))
        area.pack_start(intro, False, False, 0)

        self._base_radios = {}
        group = None
        for source in sources:
            try:
                detail = "%d keybinds" % len(read_base_config(source).keybinds)
            except ValueError as exc:
                detail = "unusable: %s" % exc
            radio = Gtk.RadioButton.new_with_label_from_widget(
                group, "%s\n    %s" % (source, detail))
            if group is None:
                group = radio
            radio.set_active(source == sources[0])
            self._base_radios[radio] = source
            area.pack_start(radio, False, False, 0)

        warning = Gtk.Label(xalign=0, wrap=True)
        warning.set_text(
            "Unlike a normal save this replaces the whole file - theme, core, "
            "mouse and every keybind - and reloads labwc. Unsaved edits in the "
            "editor are discarded%s."
            % (" (you have unsaved changes)" if self.config.dirty else ""))
        area.pack_start(warning, False, False, 0)

        dialog.show_all()
        response = dialog.run()
        chosen = next((src for radio, src in self._base_radios.items()
                       if radio.get_active()), None)
        dialog.destroy()
        if response == Gtk.ResponseType.OK and chosen:
            self._apply_base_config(chosen)

    def _apply_base_config(self, source):
        """Copy `source` over rc.xml, keep a backup, reload it into the view."""
        try:
            used, backup = install_base_config(self.path, source=source)
        except (ValueError, OSError) as exc:
            self._error("Could not copy the base config", str(exc))
            return False
        try:
            self.config = Config().load(self.path)
        except Exception as exc:
            self._error("Copied, but the file does not parse", str(exc))
            return False
        self.keybind_editor.doc = self.config.doc
        self.current = None
        self.refresh(keep_selection=False)
        message = "Copied %s" % used
        if backup:
            message += " · previous file kept as %s" % os.path.basename(backup)
        if self.auto_reload:
            _ok, detail = self.config.reconfigure()
            message += " · " + detail
        self._update_status()  # reset first: it overwrites the status label
        self.status_label.set_text(message)
        return True

    # -- dialogs ------------------------------------------------------------------
    def show_defaults(self):
        lines = ["%s  →  %s" % pair for pair in DEFAULT_KEYBINDS.items()]
        shadowed = self.config.shadowed_defaults()
        if self.config.has_default():
            body = ("labwc's built-in keybinds are loaded because <default /> is present. "
                    "Your own keybind for the same key wins.\n\n")
            if shadowed:
                body += "Overridden by your config: %s\n\n" % ", ".join(
                    kb.key for kb in shadowed.values())
        else:
            body = ("<default /> is not present, so only the keybinds in the file apply.\n\n")
        self._text_dialog("Built-in keybinds", body + "\n".join(lines))

    def show_reference(self):
        self._text_dialog("Keybind syntax", KEY_REFERENCE)

    def show_about(self):
        from . import __version__

        dialog = Gtk.AboutDialog(transient_for=self.window, modal=True)
        dialog.set_program_name("labwckey")
        dialog.set_version(__version__)
        dialog.set_comments("A keybind editor for the labwc Wayland compositor.\n"
                            "Derived from obkey / obkey2 (MIT) by nsf and contributors.")
        dialog.set_license_type(Gtk.License.MIT_X11)
        dialog.set_website("https://github.com/phills/labwckey")
        dialog.run()
        dialog.destroy()

    def _text_dialog(self, title, body):
        dialog = Gtk.Dialog(title=title, transient_for=self.window, modal=True)
        dialog.add_button("_Close", Gtk.ResponseType.CLOSE)
        dialog.set_default_size(620, 460)
        text = Gtk.TextView()
        text.set_editable(False)
        text.set_monospace(True)
        text.get_buffer().set_text(body)
        dialog.get_content_area().add(scrolled(text))
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def _error(self, title, message):
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                   message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=title)
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    def _info(self, title, message):
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                   message_type=Gtk.MessageType.INFO,
                                   buttons=Gtk.ButtonsType.CLOSE, text=title)
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    # -- window events ---------------------------------------------------------
    def _on_tree_key(self, _view, event):
        if event.keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            self.remove_selected()
            return True
        return False

    def _on_window_key(self, _window, event):
        control = event.state & Gdk.ModifierType.CONTROL_MASK
        if control and event.keyval == Gdk.KEY_s:
            self.save()
            return True
        if control and event.keyval == Gdk.KEY_f:
            self.search.grab_focus()
            return True
        if control and event.keyval == Gdk.KEY_n:
            self.add_keybind()
            return True
        return False

    def _on_delete(self, *_args):
        if self.config.dirty:
            dialog = Gtk.MessageDialog(
                transient_for=self.window, modal=True,
                message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.NONE,
                text="You have unsaved changes.")
            dialog.format_secondary_text("Save before closing?")
            dialog.add_buttons("_Discard", Gtk.ResponseType.NO,
                               "_Cancel", Gtk.ResponseType.CANCEL,
                               "_Save", Gtk.ResponseType.YES)
            response = dialog.run()
            dialog.destroy()
            if response == Gtk.ResponseType.CANCEL:
                return True
            if response == Gtk.ResponseType.YES:
                self.save()
        Gtk.main_quit()
        return False

    def run(self):
        Gtk.main()
        self.window.destroy()


def main(path=None):
    App(path).run()
