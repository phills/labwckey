"""Lossless in-memory model of the <keyboard> section of labwc's rc.xml.

The editor is deliberately conservative: anything it does not understand in
<keyboard> - comments, <default />, <layoutScope>, <repeatRate>, stray elements
- is kept as a RawNode in its original position and written back untouched.
Unknown keybind attributes and unknown actions are preserved as well, so a
newer labwc feature never gets silently deleted by opening the editor.

Only the action vocabulary is generated (see actions_gen.py): everything here
talks to labwc through the same XML dialect (Openbox 3.6) that labwc documents.
"""

import os
import re
import shutil
import subprocess
import time
from xml.dom import Node, minidom

from . import __version__, keys
from .actions_gen import ACTIONS
from .defaults import DEFAULT_KEYBINDS

#: Attributes a <keybind> may carry in labwc-config(5).  Anything else found on
#: a keybind is preserved but not shown in the editor.
KEYBIND_FLAGS = ("onRelease", "layoutDependent", "allowWhenLocked", "overrideInhibition")

TRUTHY = {"yes", "true", "1", "on"}


def _truthy(value):
    return value is not None and value.strip().lower() in TRUTHY


def _text_of(node):
    """Text content of an element, whitespace-trimmed."""
    return "".join(
        child.data for child in node.childNodes if child.nodeType == Node.TEXT_NODE
    ).strip()


def _child_elements(node, tag=None):
    return [
        c for c in node.childNodes
        if c.nodeType == Node.ELEMENT_NODE and (tag is None or c.tagName == tag)
    ]


class Action:
    """One <action name="..."> element."""

    def __init__(self, name="Execute"):
        self.name = name
        self.options = {}
        self.forms = {}        # arg name -> "attr" | "child" (how it was written)
        self.explicit = set()  # args present in the file, or edited by the user
        self.raw_texts = {}    # arg -> exact original text (whitespace included)
        self.parsed_values = {}
        self.extra_attrs = {}  # unknown attributes, kept verbatim
        self.extra_children = []
        self.raw = None        # set for actions we do not model (If/ForEach/newer)
        self.mutate(name)

    # -- construction -----------------------------------------------------
    def mutate(self, name):
        """Change the action type, dropping arguments of the previous type."""
        self.name = name
        self.raw = None
        self.options = {}
        self.forms = {}
        self.explicit = set()
        self.raw_texts = {}
        self.parsed_values = {}
        self.extra_attrs = {}
        self.extra_children = []
        spec = ACTIONS.get(name)
        if spec is None or spec.get("raw"):
            return
        for arg in spec["args"]:
            self.options[arg["name"]] = arg["default"]

    @property
    def spec(self):
        return ACTIONS.get(self.name)

    @property
    def is_unknown(self):
        return self.raw is not None or self.spec is None

    # -- XML ----------------------------------------------------------------
    def parse(self, el):
        self.name = el.getAttribute("name") or ""
        spec = ACTIONS.get(self.name)
        if spec is None or spec.get("raw"):
            # Not in the generated vocabulary: keep the element verbatim.
            self.raw = el.cloneNode(True)
            self.options = {}
            return self
        self.options = {a["name"]: a["default"] for a in spec["args"]}
        known = {"name"} | {a["name"] for a in spec["args"]}
        for i in range(el.attributes.length):
            attr = el.attributes.item(i)
            if attr.name not in known:
                self.extra_attrs[attr.name] = attr.value
        for arg in spec["args"]:
            name = arg["name"]
            if el.hasAttribute(name):
                self.options[name] = el.getAttribute(name)
                self.forms[name] = "attr"
                self.explicit.add(name)
                continue
            child = _child_elements(el, name)
            if child:
                self.options[name] = _text_of(child[0])
                self.raw_texts[name] = "".join(
                    c.data for c in child[0].childNodes if c.nodeType == Node.TEXT_NODE)
                self.parsed_values[name] = self.options[name]
                self.forms[name] = "child"
                self.explicit.add(name)
        known_children = {a["name"] for a in spec["args"]}
        for child in _child_elements(el):
            if child.tagName not in known_children:
                self.extra_children.append(child.cloneNode(True))
        return self

    def to_dom(self, doc):
        if self.raw is not None:
            return doc.importNode(self.raw, True)
        el = doc.createElement("action")
        el.setAttribute("name", self.name)
        spec = self.spec or {"args": []}
        for arg in spec["args"]:
            name = arg["name"]
            value = self.options.get(name, arg["default"])
            if name not in self.explicit and value == arg["default"]:
                continue  # keep defaults implicit, as labwc documents them
            if self.forms.get(name) == "child":
                child = doc.createElement(name)
                text = str(value)
                if text == self.parsed_values.get(name):
                    # Untouched: keep the author's exact text, whitespace and all.
                    text = self.raw_texts.get(name, text)
                child.appendChild(doc.createTextNode(text))
                el.appendChild(child)
            else:
                el.setAttribute(name, str(value))
        for name, value in self.extra_attrs.items():
            el.setAttribute(name, value)
        for child in self.extra_children:
            el.appendChild(doc.importNode(child, True))
        return el

    # -- display ------------------------------------------------------------
    def summary(self):
        if self.is_unknown:
            if self.raw is not None:
                return "%s (preserved as raw XML)" % (self.name or "?")
            return "%s ?" % (self.name or "?")
        spec = self.spec
        args = [a for a in spec["args"]
                if self.options.get(a["name"], a["default"]) != a["default"]
                or a["name"] in self.explicit]
        if not args:
            return self.name
        parts = []
        for arg in args[:2]:
            value = self.options.get(arg["name"], arg["default"])
            if value == "":
                continue
            parts.append("%s=%s" % (arg["name"], value))
        text = "%s %s" % (self.name, " ".join(parts))
        if len(args) > 2:
            text += " ..."
        return text.strip()

    def __repr__(self):
        return "Action(%r, %r)" % (self.name, self.options)


class Keybind:
    """One <keybind key="..."> element."""

    def __init__(self, key="", actions=None):
        self.key = key
        self.actions = list(actions) if actions else []
        self.flags = {flag: False for flag in KEYBIND_FLAGS}
        self.extra_attrs = {}
        self.extra_children = []

    def parse(self, el):
        self.key = el.getAttribute("key")
        for flag in KEYBIND_FLAGS:
            if el.hasAttribute(flag):
                self.flags[flag] = _truthy(el.getAttribute(flag))
                if not self.flags[flag]:
                    self.extra_attrs[flag] = el.getAttribute(flag)
        for i in range(el.attributes.length):
            attr = el.attributes.item(i)
            if attr.name != "key" and attr.name not in KEYBIND_FLAGS:
                self.extra_attrs[attr.name] = attr.value
        for child in el.childNodes:
            if child.nodeType != Node.ELEMENT_NODE:
                continue
            if child.tagName == "action":
                self.actions.append(Action().parse(child))
            else:
                self.extra_children.append(child.cloneNode(True))
        return self

    def to_dom(self, doc):
        el = doc.createElement("keybind")
        el.setAttribute("key", self.key)
        for flag in KEYBIND_FLAGS:
            if self.flags.get(flag):
                el.setAttribute(flag, "yes")
            elif flag in self.extra_attrs:
                el.setAttribute(flag, self.extra_attrs[flag])
        for name, value in self.extra_attrs.items():
            if name not in KEYBIND_FLAGS:
                el.setAttribute(name, value)
        for action in self.actions:
            el.appendChild(action.to_dom(doc))
        for child in self.extra_children:
            el.appendChild(doc.importNode(child, True))
        return el

    def summary(self):
        if not self.actions:
            return "(no action - unbinds the key)"
        return " ; ".join(action.summary() for action in self.actions)

    def __repr__(self):
        return "Keybind(%r, %r)" % (self.key, self.actions)


class Comment:
    """An XML comment inside <keyboard>; labwc users group keybinds with them."""

    def __init__(self, text=""):
        self.text = text

    def parse(self, node):
        self.text = (node.data or "").strip()
        return self

    def to_dom(self, doc):
        # XML comments cannot start or end with '-', and minidom writes them
        # without padding, so add the conventional single spaces.
        return doc.createComment(" %s " % self.text.strip())


class RawNode:
    """Any other element inside <keyboard>, preserved byte-for-byte."""

    def __init__(self, node=None):
        self.node = node.cloneNode(True) if node is not None else None

    @property
    def tag(self):
        return self.node.tagName if self.node is not None else "?"

    def text(self):
        return _text_of(self.node) if self.node is not None else ""

    def summary(self):
        if self.tag == "default":
            return "<default /> - labwc's built-in keybinds are loaded"
        text = self.text()
        return "<%s>%s" % (self.tag, (" " + text) if text else "")

    def to_dom(self, doc):
        return doc.importNode(self.node, True)


class Config:
    """The whole rc.xml, with focus on its <keyboard> section."""

    def __init__(self):
        self.path = None
        self.doc = None
        self.items = []           # ordered Keybind | Comment | RawNode
        self.indent_unit = "  "
        self._keyboard_indent = "  "
        self._had_decl = False
        self._source_text = None
        self.dirty = False
        self.last_reload_message = ""

    # -- loading ------------------------------------------------------------
    def load(self, path):
        self.path = path
        self.doc = minidom.parse(path)
        with open(path, "rb") as fh:
            raw = fh.read()
        self._had_decl = raw.lstrip().startswith(b"<?xml")
        try:
            self._source_text = raw.decode("utf-8")
        except UnicodeDecodeError:
            self._source_text = None  # fall back to full re-serialisation
        root = self.doc.documentElement
        keyboards = _child_elements(root, "keyboard")
        if not keyboards:
            raise ValueError("no <keyboard> section in %s" % path)
        keyboard = keyboards[-1]  # labwc uses the last <keyboard>, like Openbox
        self._keyboard_indent = self._leading_whitespace(keyboard) or "  "
        self.indent_unit = self._detect_unit(keyboard) or "  "
        self.items = []
        for child in keyboard.childNodes:
            if child.nodeType == Node.ELEMENT_NODE:
                if child.tagName == "keybind":
                    self.items.append(Keybind().parse(child))
                else:
                    self.items.append(RawNode(child))
            elif child.nodeType == Node.COMMENT_NODE:
                self.items.append(Comment().parse(child))
        # Collapse runs of blank/whitespace-only comments? No: preserve all.
        self.dirty = False
        return self

    @staticmethod
    def _leading_whitespace(el):
        prev = el.previousSibling
        while prev is not None and prev.nodeType == Node.TEXT_NODE:
            if "\n" in prev.data:
                return prev.data.rsplit("\n", 1)[1]
            prev = prev.previousSibling
        return None

    def _detect_unit(self, keyboard):
        base = self._keyboard_indent
        for child in keyboard.childNodes:
            if child.nodeType == Node.TEXT_NODE and "\n" in child.data:
                indent = child.data.rsplit("\n", 1)[1]
                if indent.startswith(base) and len(indent) > len(base):
                    return indent[len(base):]
                return indent or "  "
        return "  "

    # -- convenience ----------------------------------------------------------
    @property
    def keybinds(self):
        return [item for item in self.items if isinstance(item, Keybind)]

    def has_default(self):
        return any(isinstance(item, RawNode) and item.tag == "default" for item in self.items)

    def mark_dirty(self):
        self.dirty = True

    # -- validation -----------------------------------------------------------
    def conflicts(self):
        """Map normalised key -> list of keybinds bound to it.

        Entries bound to nothing (used to unbind a default) are ignored, and a
        key that only appears once is not reported.
        """
        seen = {}
        for kb in self.keybinds:
            if not kb.actions:
                continue
            norm = keys.normalise_for_compare(kb.key)
            if not norm:
                continue
            seen.setdefault(norm, []).append(kb)
        return {k: v for k, v in seen.items() if len(v) > 1}

    def shadowed_defaults(self):
        """Keybinds that collide with labwc's built-in defaults (<default />)."""
        if not self.has_default():
            return {}
        bound = {keys.normalise_for_compare(kb.key): kb for kb in self.keybinds if kb.actions}
        hits = {}
        for key in DEFAULT_KEYBINDS:
            norm = keys.normalise_for_compare(key)
            if norm in bound:
                hits[norm] = bound[norm]
        return hits

    def issues(self):
        """Human-readable problems that would make labwc ignore or misbehave."""
        problems = []
        for norm, kbs in self.conflicts().items():
            problems.append("Duplicate key %s: %s" % (
                kbs[0].key, " / ".join(kb.summary() or "?" for kb in kbs)))
        for kb in self.keybinds:
            if not kb.key.strip():
                problems.append("A keybind has no key assigned")
                continue
            for action in kb.actions:
                if action.raw is not None and action.name not in ACTIONS:
                    problems.append("Unknown action '%s' on %s (labwc will ignore it)"
                                    % (action.name, kb.key))
            mods, key = keys.split_combination(kb.key)
            if len(key.split()) > 1 or " " in kb.key.strip():
                problems.append("Key '%s' contains spaces; labwc has no key chains"
                                % kb.key)
            if not key:
                problems.append("Key '%s' has no key name" % kb.key)
        return problems

    # -- saving ---------------------------------------------------------------
    def _build_keyboard_element(self):
        """Build a fresh <keyboard> element for the current items."""
        doc = self.doc
        old = _child_elements(doc.documentElement, "keyboard")[-1]
        new = doc.createElement("keyboard")
        for i in range(old.attributes.length):
            attr = old.attributes.item(i)
            new.setAttribute(attr.name, attr.value)

        indent = self._keyboard_indent + self.indent_unit
        unit = self.indent_unit
        for item in self.items:
            node = item.to_dom(doc)
            new.appendChild(doc.createTextNode("\n" + indent))
            if node.nodeType == Node.ELEMENT_NODE:
                _pretty(node, indent, unit)
            new.appendChild(node)
        new.appendChild(doc.createTextNode("\n" + self._keyboard_indent))
        return new

    def to_xml_string(self):
        """Return the new file text.

        Only the <keyboard> element is rebuilt; the rest of the file - theme,
        desktops, comments, attribute spacing, the XML declaration - is spliced
        through from the bytes on disk, so a save produces a minimal diff.
        """
        serialized = SELF_CLOSING_RE.sub(r"\1 />", self._build_keyboard_element().toxml())
        text = self._source_text
        if text is not None:
            match = KEYBOARD_RE.search(text)
            if match:
                candidate = text[:match.start()] + serialized + text[match.end():]
                if _parses(candidate):
                    return candidate
        # Fallback: re-serialise the whole document (still valid XML).
        doc = self.doc
        old = _child_elements(doc.documentElement, "keyboard")[-1]
        new = self._build_keyboard_element()
        doc.documentElement.replaceChild(new, old)
        prefix = '<?xml version="1.0" encoding="UTF-8"?>\n' if self._had_decl else ""
        candidate = prefix + doc.documentElement.toxml() + "\n"
        if not _parses(candidate):
            raise ValueError("refusing to write: the result would not be valid XML")
        return candidate

    def save(self, backup=True):
        """Write rc.xml atomically, keeping the previous file as rc.xml.bak."""
        text = self.to_xml_string()
        if backup and self.path and os.path.exists(self.path):
            shutil.copy2(self.path, self.path + ".bak")
        tmp = self.path + ".tmp-%d" % os.getpid()
        mode = os.stat(self.path).st_mode & 0o7777 if os.path.exists(self.path) else 0o644
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, self.path)
        self.dirty = False

    # -- talking to labwc -------------------------------------------------------
    def reconfigure(self, timeout=5):
        """Ask labwc to re-read its configuration; returns (ok, message)."""
        # `labwc --reconfigure` signals the pid in $LABWC_PID and fails when the
        # editor was not started from inside the labwc session, so fall back to
        # signalling the compositor directly.
        env = dict(os.environ)
        try:
            res = subprocess.run(["labwc", "--reconfigure"], env=env,
                                 capture_output=True, text=True, timeout=timeout)
            if res.returncode == 0:
                self.last_reload_message = "labwc reloaded"
                return True, self.last_reload_message
            first_error = (res.stderr or res.stdout or "").strip()
        except (OSError, subprocess.SubprocessError) as exc:
            first_error = str(exc)
        pid = self._find_labwc_pid(env.get("LABWC_PID"))
        if pid is None:
            msg = "could not find a running labwc to reload (%s)" % (first_error or "no error output")
            self.last_reload_message = msg
            return False, msg
        try:
            os.kill(pid, 1)  # SIGHUP == reload
        except OSError as exc:
            msg = "could not signal labwc (pid %s): %s" % (pid, exc)
            self.last_reload_message = msg
            return False, msg
        time.sleep(0.05)
        self.last_reload_message = "labwc reloaded (pid %s)" % pid
        return True, self.last_reload_message

    @staticmethod
    def _find_labwc_pid(preferred=None):
        if preferred and preferred.isdigit():
            try:
                os.kill(int(preferred), 0)
                return int(preferred)
            except OSError:
                pass
        try:
            out = subprocess.run(["pgrep", "-n", "-x", "labwc"], capture_output=True,
                                 text=True, timeout=3).stdout.strip()
            if out.isdigit():
                return int(out)
        except (OSError, subprocess.SubprocessError):
            pass
        return None


#: Where distributions install labwc's shipped configs.  Most useful first:
#: rc.xml.all is the fully commented reference config, rc.xml is the short
#: example that ships next to it.  The other two paths cover distros that
#: install the config as a system-wide default instead.
BASE_CONFIG_CANDIDATES = (
    "/usr/share/doc/labwc/rc.xml.all",
    "/usr/share/doc/labwc/rc.xml",
    "/usr/share/labwc/rc.xml",
    "/etc/xdg/labwc/rc.xml",
)

#: First line of the comment install_base_config() writes.  Kept stable so a
#: copied file can be recognised later by read_provenance().
PROVENANCE_PREFIX = "Base config copied by labwckey"


def base_config_candidates():
    """Every labwc base config installed on this system, in preference order."""
    return [path for path in BASE_CONFIG_CANDIDATES if os.path.isfile(path)]


def find_base_config():
    """The base config `--copy-base` would use, or None if none is installed."""
    for path in BASE_CONFIG_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def read_base_config(path):
    """Load a candidate base config, raising ValueError with the reason why not.

    Both the CLI and the GUI call this before writing anything, so a broken or
    keyboard-less file is reported instead of being copied into place.
    """
    try:
        return Config().load(path)
    except Exception as exc:
        raise ValueError("%s is not a usable labwc config: %s" % (path, exc))


def labwc_version():
    """`labwc --version` output, or "unknown" when it is not installed."""
    try:
        out = subprocess.run(["labwc", "--version"], capture_output=True,
                             text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if not out:
        return "unknown"
    # "labwc 0.20.3 (+xwayland +nls ...) wlroots-0.20.2" -> "labwc 0.20.3"
    parts = out.split()
    if len(parts) >= 2 and parts[0] == "labwc":
        return "%s %s" % (parts[0], parts[1])
    return out


def base_config_provenance(source, backup=None):
    """An XML comment recording where a copied base config came from.

    Provenance is the difference between "I have no idea what this file is"
    and "this is the stock config from labwc 0.20.3, copied on Tuesday, and my
    old file is next to it".  Comments are invisible to labwc, and because
    Config only rewrites <keyboard> the note survives later saves.
    """
    lines = [
        "%s %s on %s" % (PROVENANCE_PREFIX, __version__,
                         time.strftime("%Y-%m-%dT%H:%M:%S%z")),
        "Source: %s" % source,
        "labwc: %s" % labwc_version(),
    ]
    if backup:
        lines.append("Previous file kept as: %s" % backup)
    return "<!--\n" + "".join("  %s\n" % line for line in lines) + "-->\n"


def _prepend_comment(text, comment):
    """Put `comment` after the XML declaration (or at the very top)."""
    match = re.match(r"\s*<\?xml[^>]*\?>\s*\n?", text)
    if match:
        return text[:match.end()] + comment + text[match.end():]
    return comment + text


def read_provenance(path):
    """The provenance comment in `path`, or None when it was not copied by us."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    start = head.find("<!--")
    if start == -1:
        return None
    end = head.find("-->", start)
    if end == -1:
        return None
    block = head[start:end + 3]
    return block if PROVENANCE_PREFIX in block else None


def install_base_config(dest, source=None, backup=True, provenance=True):
    """Replace `dest` with a copy of labwc's shipped base config.

    The file that is already there is kept as <dest>.bak first - the same
    rolling backup Config.save() writes - and the new file is written to a
    temporary name and renamed into place, so an interrupted copy can never
    leave a truncated rc.xml behind.

    Returns (source, backup_path).  backup_path is None when there was nothing
    to back up (fresh install).  Raises ValueError for an unusable source and
    OSError when the destination cannot be written.
    """
    source = source or find_base_config()
    if not source:
        raise ValueError("no base rc.xml found; looked in %s"
                         % ", ".join(BASE_CONFIG_CANDIDATES))
    read_base_config(source)  # validate before touching anything

    if os.path.exists(dest) and os.path.samefile(source, dest):
        raise ValueError("%s is already that base config" % dest)

    backup_path = None
    if backup and os.path.exists(dest):
        backup_path = dest + ".bak"
        shutil.copy2(dest, backup_path)

    with open(source, "rb") as fh:
        raw = fh.read()
    if provenance:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None  # keep the bytes as they are rather than lose them
        if text is not None:
            note = base_config_provenance(source, backup_path)
            raw = _prepend_comment(text, note).encode("utf-8")

    directory = os.path.dirname(os.path.abspath(dest))
    os.makedirs(directory, exist_ok=True)
    tmp = dest + ".tmp-%d" % os.getpid()
    with open(tmp, "wb") as fh:
        fh.write(raw)
    mode = os.stat(dest).st_mode & 0o7777 if os.path.exists(dest) else 0o644
    os.chmod(tmp, mode)
    os.replace(tmp, dest)
    return source, backup_path


def _pretty(el, indent, unit):
    """Insert indentation whitespace inside `el` so it serialises tidily.

    Elements without element/comment children stay on one line, so
    <action name="Close" /> and <command>foot</command> remain compact.
    """
    doc = el.ownerDocument
    meaningful = [c for c in el.childNodes
                  if c.nodeType in (Node.ELEMENT_NODE, Node.COMMENT_NODE)]
    if not meaningful:
        return
    for child in list(el.childNodes):
        if child.nodeType == Node.TEXT_NODE and not child.data.strip():
            el.removeChild(child)
    inner = indent + unit
    for child in meaningful:
        el.insertBefore(doc.createTextNode("\n" + inner), child)
        _pretty(child, inner, unit)
    el.appendChild(doc.createTextNode("\n" + indent))


#: The <keyboard> element, either empty (<keyboard/>) or with content.  rc.xml
#: has no nested <keyboard>, so a non-greedy match is exact.
KEYBOARD_RE = re.compile(r"<keyboard(\s[^>]*)?(/>|>.*?</keyboard>)", re.S)


#: minidom writes empty elements as <keybind/>, labwc docs and hand written
#: configs use <keybind />.  Cosmetic, but it keeps diffs quiet.
SELF_CLOSING_RE = re.compile(r"(<[A-Za-z][^<>]*?[^\s<>])/>")


def _parses(text):
    try:
        minidom.parseString(text.encode("utf-8"))
        return True
    except Exception:
        return False
