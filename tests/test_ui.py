"""GUI smoke tests.  Need a display; skipped otherwise.

    xvfb-run -a python3 -m unittest discover -s tests

They build the real window against a copy of an rc.xml and drive the widget
callbacks, so a broken signal connection or a missing attribute shows up
without a human having to click anything.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "src"))

SAMPLE = """\
<labwc_config>
  <core><gap>10</gap></core>
  <keyboard>
    <default />
    <!-- Workspaces -->
    <keybind key="W-1">
      <action name="GoToDesktop"><to>1</to></action>
    </keybind>
    <keybind key="W-Return">
      <action name="Execute"><command>foot</command></action>
    </keybind>
  </keyboard>
</labwc_config>
"""


def display_available():
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return Gtk.init_check([])[0]
    except Exception:
        return False


@unittest.skipUnless(display_available(), "no display")
class UiTest(unittest.TestCase):
    def setUp(self):
        from labwckey.ui import App

        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "rc.xml")
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)
        self.app = App(self.path)
        self.app.auto_reload = False  # never signal a real compositor in tests

    def tearDown(self):
        self.app.window.destroy()
        shutil.rmtree(self.tmpdir)

    def rows(self):
        return len(self.app.store)

    def select_row(self, index):
        self.app.view.get_selection().select_path(__import__("gi").repository.Gtk.TreePath.new_from_indices([index]))

    def test_rows_match_config_items(self):
        self.assertEqual(self.rows(), len(self.app.config.items))

    def test_selecting_each_row_updates_the_right_pane(self):
        for index in range(self.rows()):
            self.select_row(index)
            self.assertTrue(self.app.stack.get_visible_child_name())

    def test_keybind_pane_shows_human_key(self):
        self.select_row(3)
        self.assertEqual(self.app.keybind_editor.key_entry.get_text(), "Super+Return")
        self.assertEqual(self.app.keybind_editor.keybind.key, "W-Return")

    def test_typing_a_hotkey_in_words(self):
        from labwckey.ui import App
        from labwckey.model import Keybind

        self.app.add_keybind()
        entry = self.app.keybind_editor.key_entry
        entry.set_text("Super+Shift+7")
        keybind = self.app.keybind_editor.keybind
        self.assertIsInstance(keybind, Keybind)
        self.assertEqual(keybind.key, "W-S-7")
        # the entry is tidied into the readable form on commit
        self.app.keybind_editor._key_committed()
        self.assertEqual(entry.get_text(), "Super+Shift+7")

    def test_typing_a_bare_modifier_offers_onrelease(self):
        self.app.add_keybind()
        entry = self.app.keybind_editor.key_entry
        entry.set_text("super")
        self.assertEqual(self.app.keybind_editor.keybind.key, "Super_L")
        self.assertIn("onRelease", self.app.keybind_editor.preview.get_text())

    def test_grabbed_combination_round_trips(self):
        from labwckey import keys

        self.app.add_keybind()
        entry = self.app.keybind_editor.key_entry
        entry.set_text(keys.human_of("C-A-W-F5"))
        self.assertEqual(self.app.keybind_editor.keybind.key, "C-A-W-F5")

    def test_add_action_and_change_type(self):
        from labwckey.actions_gen import ACTION_NAMES

        self.select_row(3)  # W-Return
        editor = self.app.keybind_editor.action_editor
        self.assertEqual(len(editor.keybind.actions), 1)
        editor._add(None)
        self.assertEqual(len(editor.keybind.actions), 2)
        self.assertEqual(editor.keybind.actions[1].name, "Execute")
        editor.type_combo.set_active(ACTION_NAMES.index("GoToDesktop"))
        self.assertEqual(editor.keybind.actions[1].name, "GoToDesktop")
        self.assertEqual(editor.keybind.actions[1].options["to"], "current")
        # the argument grid was rebuilt with a widget per argument
        self.assertGreater(len(editor.args_box.get_children()), 0)

    def test_comment_and_raw_rows_render(self):
        texts = [row[1] for row in self.app.store]
        self.assertIn("— Workspaces —", texts)
        self.assertIn("default", texts)

    def test_save_writes_the_new_key_and_reloads_nothing(self):
        from labwckey.model import Config

        self.app.add_keybind()
        self.app.keybind_editor.key_entry.set_text("Ctrl+Alt+t")
        self.app.save()
        reloaded = Config().load(self.path)
        self.assertIn("C-A-t", [kb.key for kb in reloaded.keybinds])
        self.assertFalse(self.app.config.dirty)

    def test_delete_removes_row(self):
        before = self.rows()
        self.select_row(3)
        self.app.remove_selected()
        self.assertEqual(self.rows(), before - 1)

    def test_apply_base_config_replaces_the_rows_and_backs_up(self):
        source = os.path.join(self.tmpdir, "rc.xml.all")
        with open(source, "w", encoding="utf-8") as fh:
            fh.write('<labwc_config><keyboard>'
                     '<keybind key="W-q"><action name="Close" /></keybind>'
                     '</keyboard></labwc_config>\n')
        self.assertTrue(self.app._apply_base_config(source))
        self.assertEqual([kb.key for kb in self.app.config.keybinds], ["W-q"])
        self.assertEqual(self.rows(), len(self.app.config.items))
        self.assertTrue(os.path.exists(self.path + ".bak"))
        self.assertIn("Copied", self.app.status_label.get_text())
        self.assertIn("rc.xml.bak", self.app.status_label.get_text())

    def test_apply_base_config_reports_a_bad_source(self):
        errors = []
        self.app._error = lambda title, message: errors.append(title)
        self.assertFalse(self.app._apply_base_config(
            os.path.join(self.tmpdir, "does-not-exist.xml")))
        self.assertEqual(len(errors), 1)

    def test_filter_keeps_matching_keybinds(self):
        self.app.search.set_text("Return")
        self.app._apply_filter()
        visible = sum(1 for row in self.app.store
                      if self.app.filtered.convert_child_path_to_path(row.path) is not None)
        self.assertGreaterEqual(visible, 1)
        self.app.search.set_text("")
        self.app._apply_filter()


if __name__ == "__main__":
    unittest.main()
