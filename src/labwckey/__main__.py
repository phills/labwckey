"""Command line entry point.

    labwckey [rc.xml]        open the editor (GUI)
    labwckey --list          print keybinds, one per line
    labwckey --check         print problems; exit status 1 if any
    labwckey --show-base     show the base rc.xml files labwc ships
    labwckey --copy-base     replace rc.xml with the base config (backed up)
    labwckey -h / --help     usage plus provenance (versions, credits, paths)
    labwckey --version
"""

import argparse
import os
import sys

from . import __version__


def default_config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "labwc", "rc.xml")


def _provenance_epilog(path):
    """Text shown under -h/--help: where this tool and the config come from."""
    from .model import base_config_candidates, labwc_version, read_provenance

    candidates = base_config_candidates()
    if candidates:
        base = candidates[0]
        for extra in candidates[1:]:
            base += "\n                " + extra
    else:
        base = "(none found - install labwc's docs to use --copy-base)"
    lines = [
        "provenance:",
        "  labwckey %s - MIT licensed." % __version__,
        "  Derived from obkey by nsf and obkey2 (Python 3 / GTK 3 port).",
        "  Upstream:    https://github.com/phills/labwckey",
        "  labwc:       %s" % labwc_version(),
        "  Base config: %s" % base,
        "  Config file: %s" % path,
    ]
    note = read_provenance(path)
    if note:
        lines.append("  This rc.xml was copied from a base config:")
        for line in note.strip("<!-> \n").splitlines():
            lines.append("    " + line.strip())
    return "\n".join(lines)


def build_parser(path=None):
    path = path or default_config_path()
    parser = argparse.ArgumentParser(
        prog="labwckey",
        description="Edit the keybindings of the labwc Wayland compositor.",
        epilog=_provenance_epilog(path),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
        # -h is declared by hand (rather than argparse's default) so the help
        # text can carry the provenance block above and the flag is listed in
        # the options table like any other.
    )
    parser.add_argument("-h", "--help", action="help",
                        help="show this help (with provenance) and exit")
    parser.add_argument("rc_xml", nargs="?", metavar="RC_XML",
                        help="path to labwc's rc.xml (default: "
                             "${XDG_CONFIG_HOME:-~/.config}/labwc/rc.xml)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true",
                      help="print the keybinds and exit")
    mode.add_argument("--check", action="store_true",
                      help="check for conflicts and unknown actions, then exit")
    mode.add_argument("--show-base", action="store_true",
                      help="list the base rc.xml files shipped with labwc and exit")
    mode.add_argument("--copy-base", action="store_true",
                      help="replace RC_XML with labwc's base config; the old "
                           "file is kept as RC_XML.bak")
    parser.add_argument("--from", dest="base_source", metavar="PATH",
                        help="base config to copy with --copy-base (default: "
                             "the first installed one, see --show-base)")
    parser.add_argument("--no-reload", action="store_true",
                        help="do not ask labwc to reload after --copy-base")
    parser.add_argument("--no-provenance", action="store_true",
                        help="do not add a comment recording where the "
                             "copied config came from")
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


def cmd_show_base(dest):
    from .model import (BASE_CONFIG_CANDIDATES, base_config_candidates,
                        find_base_config, labwc_version, read_base_config,
                        read_provenance)

    candidates = base_config_candidates()
    print("# labwc: %s" % labwc_version())
    if not candidates:
        print("# no base config found - looked in:")
        for path in BASE_CONFIG_CANDIDATES:
            print("#   %s" % path)
        return 1
    chosen = find_base_config()
    print("# base configs on this system, in preference order:")
    for path in candidates:
        mark = "*" if path == chosen else " "
        try:
            detail = "%d keybinds" % len(read_base_config(path).keybinds)
        except ValueError as exc:
            detail = "unusable: %s" % exc
        print("%s %s  (%s)" % (mark, path, detail))
    print("# * = what --copy-base uses by default")
    provenance = read_provenance(dest)
    if provenance:
        print("# %s was copied from a base config:" % dest)
        for line in provenance.strip("<!-> \n").splitlines():
            print("#   %s" % line.strip())
    return 0


def cmd_copy_base(dest, source=None, reload=True, provenance=True):
    from .model import Config, install_base_config

    try:
        used, backup = install_base_config(dest, source=source,
                                           provenance=provenance)
    except ValueError as exc:
        print("labwckey: %s" % exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print("labwckey: cannot write %s: %s" % (dest, exc), file=sys.stderr)
        return 2

    print("Copied %s -> %s" % (used, dest))
    if backup:
        print("Previous file kept as %s" % backup)
    else:
        print("No previous file at %s, nothing to back up" % dest)
    try:
        count = len(Config().load(dest).keybinds)
        print("The base config has %d keybinds" % count)
    except Exception as exc:
        print("labwckey: copied, but it does not parse: %s" % exc, file=sys.stderr)
        return 2
    if reload:
        ok, detail = Config().load(dest).reconfigure()
        print(detail, file=sys.stdout if ok else sys.stderr)
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Peek at RC_XML before the real parse so -h/--help names the file that
    # will actually be edited rather than always the default.
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("rc_xml", nargs="?")
    pre.add_argument("--from", dest="base_source")
    pre.add_argument("--no-reload", "--no-provenance", action="store_true")
    pre.add_argument("--list", "--check", "--show-base", "--copy-base",
                     "--version", "-h", "--help", action="store_true")
    known, _rest = pre.parse_known_args(argv)
    path = os.path.abspath(os.path.expanduser(
        known.rc_xml or default_config_path()))
    args = build_parser(path).parse_args(argv)

    if args.show_base:
        return cmd_show_base(path)
    if args.copy_base:
        return cmd_copy_base(path, source=args.base_source,
                             reload=not args.no_reload,
                             provenance=not args.no_provenance)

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
