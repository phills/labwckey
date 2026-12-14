"""Command line entry point.

    labwckey [rc.xml]     open the editor (GUI)
    labwckey --list       print keybinds, one per line
    labwckey --check      print problems; exit status 1 if any
    labwckey --version
"""

import argparse
import os
import sys

from . import __version__


def default_config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "labwc", "rc.xml")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="labwckey",
        description="Edit the keybindings of the labwc Wayland compositor.",
    )
    parser.add_argument("rc_xml", nargs="?", metavar="RC_XML",
                        help="path to labwc's rc.xml (default: "
                             "${XDG_CONFIG_HOME:-~/.config}/labwc/rc.xml)")
    parser.add_argument("--list", action="store_true",
                        help="print the keybinds and exit")
    parser.add_argument("--check", action="store_true",
                        help="check for conflicts and unknown actions, then exit")
    parser.add_argument("--version", action="version",
                        version="%(prog)s " + __version__)
    return parser


def cmd_list(config):
    from . import keys
    from .model import Keybind

    count = 0
    for item in config.items:
        if isinstance(item, Keybind):
            count += 1
            print("%-24s %s" % (keys.label_of(item.key) or item.key, item.summary()))
    print("# %d keybinds in %s" % (count, config.path), file=sys.stderr)
    return 0


def cmd_check(config):
    issues = config.issues()
    for issue in issues:
        print(issue)
    if issues:
        print("%d problem(s) found" % len(issues), file=sys.stderr)
        return 1
    print("%d keybinds, no problems found" % len(config.keybinds))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    path = args.rc_xml or default_config_path()
    path = os.path.abspath(os.path.expanduser(path))

    from .model import Config

    if not os.path.exists(path):
        print("labwckey: %s does not exist" % path, file=sys.stderr)
        return 2
    try:
        config = Config().load(path)
    except Exception as exc:  # XML syntax error, missing <keyboard>, ...
        print("labwckey: cannot read %s: %s" % (path, exc), file=sys.stderr)
        return 2

    if args.list:
        return cmd_list(config)
    if args.check:
        return cmd_check(config)

    from .ui import main as ui_main

    try:
        ui_main(path)
    except Exception as exc:  # pragma: no cover - display not reachable etc.
        print("labwckey: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
