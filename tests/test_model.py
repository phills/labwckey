"""Tests for the labwc rc.xml model and the key-name translator.

Run with:  python3 -m unittest discover -s tests
(or: python3 -m pytest tests)
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "src"))

from labwckey import keys            # noqa: E402
from labwckey.model import (         # noqa: E402
    Action, Comment, Config, Keybind, RawNode,
)

SAMPLE = """\
<labwc_config>
  <core>
    <gap>10</gap>
  </core>
  <desktops number="3" />
  <keyboard>
    <!-- Include the default Labwc keybinds -->
    <default />
    <layoutScope>global</layoutScope>
    <!-- Switch workspaces -->
    <keybind key="W-1">
      <action name="GoToDesktop">
        <to>1</to>
      </action>
    </keybind>
    <keybind key="W-s">
      <action name="Execute">
        <command>noctalia msg settings-toggle</command>
      </action>
    </keybind>
    <keybind key="Print" onRelease="yes" layoutDependent="yes">
      <action name="Execute" command="grim -g &quot;$(slurp)&quot;" />
      <action name="Debug" string="after shot" />
    </keybind>
    <keybind key="W-x">
      <action name="SomeFutureAction" weird="attr">
        <child>x</child>
      </action>
    </keybind>
    <placement>
      <policy>automatic</policy>
    </placement>
  </keyboard>
  <theme>
    <name>noctalia</name>
  </theme>
</labwc_config>
"""


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "rc.xml")
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def load(self):
        return Config().load(self.path)

    def test_items_keep_everything_in_order(self):
        config = self.load()
        kinds = [type(item).__name__ for item in config.items]
        self.assertEqual(kinds, [
            "Comment", "RawNode", "RawNode", "Comment",
            "Keybind", "Keybind", "Keybind", "Keybind", "RawNode",
        ])
        self.assertTrue(config.has_default())
        self.assertEqual(len(config.keybinds), 4)

    def test_arguments_keep_their_original_form(self):
        config = self.load()
        first = config.keybinds[0]
        self.assertEqual(first.actions[0].options["to"], "1")
        self.assertEqual(first.actions[0].forms["to"], "child")
        second = config.keybinds[1]
        self.assertEqual(second.actions[0].options["command"],
                         "noctalia msg settings-toggle")
        self.assertEqual(second.actions[0].forms["command"], "child")
        third = config.keybinds[2]
        self.assertEqual(third.actions[0].forms["command"], "attr")

    def test_flags_and_unknown_attributes_round_trip(self):
        config = self.load()
        kb = config.keybinds[2]
        self.assertTrue(kb.flags["onRelease"])
        self.assertTrue(kb.flags["layoutDependent"])
        self.assertFalse(kb.flags["allowWhenLocked"])

    def test_unknown_action_is_preserved_verbatim(self):
        config = self.load()
        kb = config.keybinds[3]
        self.assertTrue(kb.actions[0].is_unknown)
        text = config.to_xml_string()
        self.assertIn('name="SomeFutureAction"', text)
        self.assertIn('weird="attr"', text)
        self.assertIn("<child>x</child>", text)

    def test_round_trip_is_stable(self):
        config = self.load()
        once = config.to_xml_string()
        path2 = os.path.join(self.tmpdir, "rc2.xml")
        with open(path2, "w", encoding="utf-8") as fh:
            fh.write(once)
        twice = Config().load(path2).to_xml_string()
        self.assertEqual(once, twice)

    def test_untouched_sections_are_byte_identical(self):
        config = self.load()
        out = config.to_xml_string()
        self.assertIn("  <core>\n    <gap>10</gap>\n  </core>", out)
        self.assertIn("  <theme>\n    <name>noctalia</name>\n  </theme>", out)
        # comments and non-keybind elements inside <keyboard> survive
        self.assertIn("<!-- Switch workspaces -->", out)
        self.assertIn("<layoutScope>global</layoutScope>", out)
        self.assertIn("<placement>", out)
        self.assertNotIn("&gt;&gt;", out)

    def test_escaping_survives(self):
        config = self.load()
        out = config.to_xml_string()
        self.assertIn('command="grim -g &quot;$(slurp)&quot;"', out)

    def test_edits_are_written_and_backed_up(self):
        config = self.load()
        config.keybinds[1].actions[0].options["command"] = "foot"
        config.keybinds[1].actions[0].explicit.add("command")
        config.save()
        self.assertTrue(os.path.exists(self.path + ".bak"))
        reopened = self.load()
        self.assertEqual(reopened.keybinds[1].actions[0].options["command"], "foot")

    def test_conflicts_and_shadowed_defaults(self):
        config = self.load()
        config.items.append(Keybind(key="W-s", actions=[Action("Close")]))
        conflicts = config.conflicts()
        self.assertEqual(len(conflicts), 1)
        shadowed = config.shadowed_defaults()
        self.assertIn("w-a", keys.normalise_for_compare("W-a"))
        self.assertNotIn("w-a", shadowed)

    def test_unbind_entry_is_not_a_conflict(self):
        config = self.load()
        config.items.append(Keybind(key="W-s", actions=[]))
        self.assertEqual(config.conflicts(), {})

    def test_issues_reports_unknown_action_and_spaces(self):
        config = self.load()
        config.items.append(Keybind(key="W-a W-b", actions=[Action("Close")]))
        problems = config.issues()
        self.assertTrue(any("SomeFutureAction" in p for p in problems))
        self.assertTrue(any("no key chains" in p for p in problems))

    def test_new_action_omits_defaults(self):
        action = Action("GoToDesktop")
        dom = action.to_dom(self.load().doc)
        xml = dom.toprettyxml(indent="  ")
        self.assertIn('name="GoToDesktop"', xml)
        self.assertNotIn("wrap", xml)  # default value stays implicit
        action.options["to"] = "2"
        action.explicit.add("to")
        xml = action.to_dom(self.load().doc).toprettyxml(indent="  ")
        self.assertIn('to="2"', xml)

    def test_comment_editing(self):
        config = self.load()
        config.items.append(Comment("Media keys"))
        self.assertIn("<!-- Media keys -->", config.to_xml_string())

    def test_missing_keyboard_is_an_error(self):
        path = os.path.join(self.tmpdir, "nokb.xml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("<labwc_config><core/></labwc_config>")
        with self.assertRaises(ValueError):
            Config().load(path)


class KeyTest(unittest.TestCase):
    def test_human_input_becomes_labwc_syntax(self):
        cases = {
            "Super+Shift+1": "W-S-1",
            "super shift 1": "W-S-1",
            "W-S-1": "W-S-1",
            "Ctrl+Alt+t": "C-A-t",
            "ctrl+alt+t": "C-A-t",
            "Super+Return": "W-Return",
            "Super enter": "W-Return",
            "alt space": "A-space",
            "Shift+Super+1": "W-S-1",
            "Super+Ctrl+Alt+F5": "C-A-W-F5",
            "Alt+F4": "A-F4",
            "XF86AudioMute": "XF86AudioMute",
            "Super": "Super_L",
            "Super_L": "Super_L",
            "Ctrl+Shift+T": "C-S-t",
            "Print": "Print",
            "Super+comma": "W-comma",
            "": "",
        }
        for typed, expected in cases.items():
            self.assertEqual(keys.parse_human(typed), expected, "typing %r" % typed)

    def test_human_of_is_readable(self):
        self.assertEqual(keys.human_of("W-S-1"), "Super+Shift+1")
        self.assertEqual(keys.human_of("C-A-t"), "Ctrl+Alt+t")
        self.assertEqual(keys.human_of("XF86AudioMute"), "XF86AudioMute")
        self.assertEqual(keys.human_of("Super_L"), "Super_L")

    def test_round_trip_through_human(self):
        for original in ("W-Return", "A-S-Tab", "W-S-1", "XF86MonBrightnessUp",
                         "A-space", "W-less", "C-A-W-F5"):
            self.assertEqual(keys.parse_human(keys.human_of(original)), original)

    def test_unknown_key_is_flagged(self):
        self.assertFalse(keys.is_known_key("W-nosuchkey"))
        self.assertTrue(keys.is_known_key("W-Return"))

    def test_canonical_key_orders_modifiers(self):
        self.assertEqual(keys.canonical_key("S-W-1"), "W-S-1")
        self.assertEqual(keys.canonical_key("A-S-Tab"), "A-S-Tab")

    def test_compare_form_is_case_insensitive_like_labwc(self):
        self.assertEqual(keys.normalise_for_compare("W-F"),
                         keys.normalise_for_compare("W-f"))


BASE = """\
<labwc_config>
  <theme>
    <name>Clearlooks-3.4</name>
  </theme>
  <keyboard>
    <default />
    <keybind key="W-Return">
      <action name="Execute" command="foot" />
    </keybind>
  </keyboard>
</labwc_config>
"""


class BaseConfigTest(unittest.TestCase):
    """install_base_config(): copy labwc's shipped config, keeping a backup."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.source = os.path.join(self.tmpdir, "rc.xml.all")
        with open(self.source, "w", encoding="utf-8") as fh:
            fh.write(BASE)
        self.dest = os.path.join(self.tmpdir, "config", "labwc", "rc.xml")

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def install(self, **kwargs):
        from labwckey.model import install_base_config

        return install_base_config(self.dest, self.source, **kwargs)

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_creates_the_directory_and_copies_the_whole_file(self):
        used, backup = self.install()
        self.assertEqual(used, self.source)
        self.assertIsNone(backup)
        text = self.read(self.dest)
        self.assertIn("<theme>", text)
        self.assertIn('key="W-Return"', text)

    def test_keeps_the_old_file_as_bak(self):
        os.makedirs(os.path.dirname(self.dest))
        old = "<labwc_config><keyboard/></labwc_config>\n"
        with open(self.dest, "w", encoding="utf-8") as fh:
            fh.write(old)
        _used, backup = self.install()
        self.assertEqual(backup, self.dest + ".bak")
        self.assertEqual(self.read(self.dest + ".bak"), old)
        self.assertIn('key="W-Return"', self.read(self.dest))

    def test_provenance_records_the_source_and_labwc_version(self):
        from labwckey import model

        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest, "w", encoding="utf-8") as fh:
            fh.write(BASE)
        self.install()
        note = model.read_provenance(self.dest)
        self.assertIsNotNone(note)
        self.assertIn("Base config copied by labwckey", note)
        self.assertIn(self.source, note)
        self.assertIn("labwc:", note)
        self.assertIn("rc.xml.bak", note)

    def test_provenance_can_be_left_out(self):
        from labwckey import model

        self.install(provenance=False)
        self.assertEqual(self.read(self.dest), BASE)
        self.assertIsNone(model.read_provenance(self.dest))

    def test_provenance_follows_the_xml_declaration(self):
        from labwckey import model

        decl = '<?xml version="1.0" encoding="UTF-8"?>\n'
        with open(self.source, "w", encoding="utf-8") as fh:
            fh.write(decl + BASE)
        self.install()
        text = self.read(self.dest)
        self.assertTrue(text.startswith(decl))
        self.assertTrue(text[len(decl):].startswith("<!--"))
        self.assertIn("W-Return", text)

    def test_a_copied_base_still_round_trips_byte_for_byte(self):
        from labwckey.model import Config

        self.install(provenance=False)
        text = self.read(self.dest)
        self.assertEqual(Config().load(self.dest).to_xml_string(), text)

    def test_rejects_a_file_without_a_keyboard_section(self):
        bad = os.path.join(self.tmpdir, "bad.xml")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("<labwc_config><theme/></labwc_config>")
        with self.assertRaises(ValueError):
            from labwckey.model import install_base_config

            install_base_config(self.dest, bad)
        self.assertFalse(os.path.exists(self.dest))

    def test_rejects_a_broken_source(self):
        from labwckey.model import install_base_config

        with self.assertRaises(ValueError):
            install_base_config(self.dest, os.path.join(self.tmpdir, "absent.xml"))

    def test_refuses_to_copy_a_file_onto_itself(self):
        from labwckey.model import install_base_config

        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest, "w", encoding="utf-8") as fh:
            fh.write(BASE)
        with self.assertRaises(ValueError):
            install_base_config(self.dest, self.dest)

    def test_candidates_are_real_files_in_preference_order(self):
        from labwckey import model

        found = model.base_config_candidates()
        for path in found:
            self.assertTrue(os.path.isfile(path), path)
        self.assertEqual(found, [p for p in model.BASE_CONFIG_CANDIDATES if p in found])


if __name__ == "__main__":
    unittest.main()
