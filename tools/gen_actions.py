#!/usr/bin/env python3
r"""Generate src/labwckey/actions_gen.py from the installed labwc-actions(5).

The action vocabulary of labwc lives in its scdoc man page, one block per
action, e.g.

    \fB<action name="GoToDesktop" to="value" wrap="yes" toggle="no" />\fR
    .RS 4
    Switch to workspace.\&
    .PP
    \fBto\fR The workspace to switch to.\& Supported values are "current", ...
    \fBwrap\fR [yes|no] Wrap around ... Default is yes.\&
    .RE

Parsing it means the editor never drifts from the installed labwc: re-run this
after a labwc upgrade.

    ./tools/gen_actions.py            # writes src/labwckey/actions_gen.py
    ./tools/gen_actions.py --check    # exit 1 if the file is out of date
"""

import gzip
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, os.pardir, "src", "labwckey", "actions_gen.py")

MOD_MASK = re.compile(r"\\f[BIRP]")
SIG = re.compile(r'<action name="([A-Za-z]+)"([^>]*)>')
ARG_MARK = re.compile(r"^\\fB([A-Za-z_][A-Za-z0-9_]*)\\fR")
ARG_BRACKETS = re.compile(r"^\s*\[([^\]]+)\]")
QUOTED = re.compile(r'"([A-Za-z0-9_.\-]+)"')
DEFAULT = re.compile(r"[Dd]efault is \"?([A-Za-z0-9_.\-+]+)\"?")
NOISE = {".PP", ".RS 4", ".RE", ".PD 0", ".PD", ".br", ".nf", ".fi", ""}


def read_roff():
    for path in ("/usr/share/man/man5/labwc-actions.5",
                 "/usr/share/man/man5/labwc-actions.5.gz"):
        if not os.path.exists(path):
            continue
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                return fh.read(), path
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(), path
    try:  # pragma: no cover - fallback for systems without the man page file
        out = subprocess.run(["zcat", "/usr/share/man/man5/labwc-actions.5.gz"],
                             capture_output=True, text=True, check=True).stdout
        return out, "labwc-actions(5)"
    except Exception as exc:  # pragma: no cover
        sys.exit("cannot find labwc-actions(5): %s" % exc)


def clean(text):
    """Strip roff escapes and markup from one line."""
    for old, new in (("\\-", "-"), ("\\(aq", "'"), ("\\(ti", "~"), ("\\(bu", "*"),
                     ("\\(em", "--"), ("\\(en", "-"), ("\\(lq", '"'), ("\\(rq", '"'),
                     ("\\&", ""), ("\\ ", " "), ("\\'", "'")):
        text = text.replace(old, new)
    return MOD_MASK.sub("", text).strip()


def is_noise(line):
    s = line.strip()
    return s in NOISE or s.startswith(".IP")


def block(lines, start):
    """Return (raw_lines_of_body, index_after_block) for the .RS 4 block.

    Nested .RS 4 blocks (argument documentation) are included in the body.
    """
    body, i, depth = [], start, 0
    while i < len(lines):
        s = lines[i].strip()
        if s == ".RS 4":
            depth += 1
        elif s == ".RE":
            depth -= 1
            if depth <= 0:
                break
        elif not is_noise(lines[i]):
            body.append(lines[i])
        i += 1
    return body, i


def arg_docs(raw_lines):
    """Pull per-argument documentation out of a block body.

    Argument docs start at the beginning of a line with the bare arg name in
    bold, e.g. "\\fBwrap\\fR [yes|no] Wrap around ...", and may span lines.
    """
    docs, current = {}, None
    for line in raw_lines:
        m = ARG_MARK.match(line)
        if m:
            current = m.group(1)
            docs[current] = [clean(line[m.end():])]
        elif line.strip() in (".PP", ".RE"):
            current = None
        elif current:
            docs[current].append(clean(line))
    return {name: " ".join(part for part in parts if part).strip()
            for name, parts in docs.items()}


def parse_args(sig_attrs, raw_body):
    docs = arg_docs(raw_body)
    args, seen = [], set()

    def classify(name, value):
        doc = docs.get(name, "")
        bracket = ARG_BRACKETS.match(doc)
        choices = None
        if bracket and "|" in bracket.group(1):
            choices = [v.strip() for v in bracket.group(1).split("|")]
        if choices is None:
            quoted = [q for q in QUOTED.findall(doc) if q != "value"]
            if len(quoted) >= 2:
                choices = quoted
        if choices:
            choices = [c for c in choices if c != "value"]
        if value in ("yes", "no") or (choices and set(choices) == {"yes", "no"}):
            default = value if value in ("yes", "no") else "yes"
            m = DEFAULT.search(doc)
            if m and m.group(1) in ("yes", "no"):
                default = m.group(1)
            return {"name": name, "type": "bool", "choices": None,
                    "default": default, "help": bracket and doc[bracket.end():].strip() or doc}
        if choices:
            default = choices[0]
            m = DEFAULT.search(doc)
            if m and m.group(1) in choices:
                default = m.group(1)
            help_text = doc[bracket.end():].strip() if bracket else doc
            return {"name": name, "type": "enum", "choices": choices,
                    "default": default, "help": help_text}
        return {"name": name, "type": "string", "choices": None,
                "default": "", "help": doc}

    for m in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"([^"]*)"', sig_attrs):
        name, value = m.group(1), m.group(2)
        if name == "name" or name in seen:
            continue
        seen.add(name)
        args.append(classify(name, value))

    # Documented but missing from the signature (rare).
    for name in docs:
        if name not in seen:
            seen.add(name)
            args.append(classify(name, ""))
    return args


def parse_actions(text):
    lines = text.split("\n")
    actions = {}
    i = 0
    while i < len(lines):
        m = SIG.search(lines[i])
        if not m or lines[i].lstrip().startswith(".br"):
            i += 1
            continue
        name, attrs = m.group(1), clean(m.group(2)).rstrip("/")
        body, end = block(lines, i + 1)
        joined = " ".join(clean(line) for line in body)
        joined = SIG.sub(" ", joined).strip()
        help_text = re.split(r"(?<=[.!])\s", joined, maxsplit=1)[0].strip()

        variants = []
        for line in body:
            for vm in SIG.finditer(line):
                vname = vm.group(1)
                if vname == name or vname in actions:
                    continue
                variants.append(vname)
                actions[vname] = {
                    "help": help_text,
                    "args": parse_args(clean(vm.group(2)).rstrip("/"), body),
                }
        if name not in actions:
            actions[name] = {"help": help_text, "args": parse_args(attrs, body)}
        if variants:
            actions[name]["variants"] = variants
        i = end + 1

    for name in ("If", "ForEach"):
        if name in actions:
            actions[name]["args"] = []
            actions[name]["raw"] = True
    return actions


HEADER = '''"""labwc action vocabulary.

GENERATED by tools/gen_actions.py from the installed labwc-actions(5) man
page.  Do not edit by hand; re-run the generator after upgrading labwc.
"""


ACTIONS = {
'''


def render(actions):
    out = [HEADER]
    for name in sorted(actions):
        spec = actions[name]
        out.append("    %r: {\n" % name)
        out.append("        'help': %r,\n" % spec["help"])
        if spec.get("raw"):
            out.append("        'raw': True,\n")
        if spec.get("variants"):
            out.append("        'variants': %r,\n" % spec["variants"])
        out.append("        'args': [\n")
        for arg in spec["args"]:
            out.append("            %r,\n" % (arg,))
        out.append("        ],\n")
        out.append("    },\n")
    out.append("}\n\n#: Every action labwc understands, alphabetically.\n")
    out.append("ACTION_NAMES = sorted(ACTIONS)\n")
    out.append("\n#: Actions that change state rather than require arguments.\n")
    out.append("SIMPLE_ACTIONS = [n for n in ACTION_NAMES\n")
    out.append("                  if not ACTIONS[n]['args'] and not ACTIONS[n].get('raw')]\n")
    return "".join(out)


def main():
    text, source = read_roff()
    actions = parse_actions(text)
    rendered = render(actions)
    if "--check" in sys.argv:
        try:
            current = open(OUT, encoding="utf-8").read()
        except FileNotFoundError:
            current = ""
        if current != rendered:
            print("actions_gen.py is out of date; re-run tools/gen_actions.py")
            return 1
        print("actions_gen.py is up to date (%d actions)" % len(actions))
        return 0
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    print("wrote %s: %d actions from %s" % (os.path.relpath(OUT), len(actions), source))
    return 0


if __name__ == "__main__":
    sys.exit(main())
