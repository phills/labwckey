"""CLI tests.  These must work without a display: `--list` and `--check` are
what people put in scripts, and importing GTK here must not drag in GTK 4.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "src"))

from labwckey.__main__ import main  # noqa: E402

GOOD = """\
<labwc_config>
  <keyboard>
    <keybind key="W-Return"><action name="Execute"><command>foot</command></action></keybind>
    <keybind key="A-F4"><action name="Close" /></keybind>
  </keyboard>
</labwc_config>
"""

DUPLICATE = """\
<labwc_config>
  <keyboard>
    <keybind key="W-F"><action name="Execute"><command>pcmanfm</command></action></keybind>
    <keybind key="W-f"><action name="Execute"><command>luciole</command></action></keybind>
  </keyboard>
</labwc_config>
"""


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def write(self, text):
        path = os.path.join(self.tmpdir, "rc.xml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_list_shows_readable_keys(self):
        path = self.write(GOOD)
        code, out, err = self.run_cli(path, "--list")
        self.assertEqual(code, 0)
        self.assertIn("Super+Return", out)
        self.assertIn("foot", out)
        self.assertIn("2 keybinds", err)
        self.assertNotIn("W-Return", out)

    def test_check_accepts_a_clean_file(self):
        path = self.write(GOOD)
        code, out, _err = self.run_cli(path, "--check")
        self.assertEqual(code, 0)
        self.assertIn("no problems found", out)

    def test_check_flags_case_insensitive_duplicates(self):
        # labwc lowercases keysyms, so W-F and W-f are the same binding.
        path = self.write(DUPLICATE)
        code, out, _err = self.run_cli(path, "--check")
        self.assertEqual(code, 1)
        self.assertIn("Duplicate key W-F", out)

    def test_missing_file_is_reported(self):
        code, _out, err = self.run_cli(os.path.join(self.tmpdir, "nope.xml"), "--check")
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_broken_xml_is_reported(self):
        path = self.write("<labwc_config><keyboard></labwc_config>")
        code, _out, err = self.run_cli(path, "--check")
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)


if __name__ == "__main__":
    unittest.main()
