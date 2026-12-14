"""Key-combination handling for labwc's keybind syntax.

labwc key strings look like "W-Return", "A-S-Tab", "W-1", "XF86AudioMute" or a
bare modifier such as "Super_L".  The modifier letters are documented in
labwc-config(5):

    S / Shift        C / Control        A / Alt   (or Mod1)
    H / Hyper (Mod3) W / Super/logo     M / Meta  (or Mod5)
    Mod2

Unlike Openbox, labwc has no key chains ("W-a W-b") and no multi-combination
keys ("W-a A-b"), so a key string is always ``modifier-modifier-key`` with one
final key name.

This module converts between that syntax, GTK accelerators (used for the pretty
"Super+Shift+1" labels) and the names XKB/labwc actually understands.
"""

import gi

# Pin both namespaces: without this, the local `from gi.repository import Gtk`
# in label_of() pulls in GTK 4 and its Gdk 4.0 clashes with the 3.0 loaded here.
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk  # noqa: E402

import re  # noqa: E402

#: Canonical modifier ordering used when writing a combination back out.  labwc
#: accepts any order, but "W-S-1" and "A-S-Tab" are what rc.xml.all uses, so
#: that is what this writes.
MOD_RANK = {"C": 0, "A": 1, "W": 2, "S": 3, "M": 4, "H": 5}

#: Every spelling labwc accepts for a modifier, mapped to its canonical letter.
MOD_ALIASES = {
    "c": "C", "ctrl": "C", "control": "C",
    "a": "A", "alt": "A", "mod1": "A",
    "s": "S", "shift": "S",
    "w": "W", "super": "W", "win": "W", "logo": "W", "mod4": "W",
    "m": "M", "meta": "M", "mod5": "M",
    "h": "H", "hyper": "H", "mod3": "H",
    "mod2": "Mod2",
}

#: Canonical letter -> GTK modifier mask.
MOD_MASKS = {
    "C": Gdk.ModifierType.CONTROL_MASK,
    "A": Gdk.ModifierType.MOD1_MASK,
    "S": Gdk.ModifierType.SHIFT_MASK,
    "W": Gdk.ModifierType.SUPER_MASK,
    "M": Gdk.ModifierType.META_MASK,
    "H": Gdk.ModifierType.HYPER_MASK,
    "Mod2": Gdk.ModifierType.MOD2_MASK,
}

#: GTK modifier masks -> the letter to write into rc.xml.
MASK_LETTERS = [
    (Gdk.ModifierType.CONTROL_MASK, "C"),
    (Gdk.ModifierType.MOD1_MASK, "A"),
    (Gdk.ModifierType.SHIFT_MASK, "S"),
    (Gdk.ModifierType.SUPER_MASK, "W"),
    (Gdk.ModifierType.META_MASK, "M"),
    (Gdk.ModifierType.HYPER_MASK, "H"),
    (Gdk.ModifierType.MOD2_MASK, "Mod2"),
]

#: Keys that are themselves modifiers.  labwc allows binding them on their own
#: (usually together with onRelease="yes"), so they need special treatment when
#: capturing a combination.
STANDALONE_MODIFIERS = {
    "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
    "Super_L", "Super_R", "Hyper_L", "Hyper_R", "Meta_L", "Meta_R",
    "ISO_Level3_Shift", "ISO_Level5_Shift", "Caps_Lock", "Num_Lock",
}


def canonical_modifier(token):
    """Return the canonical letter for a modifier token, or None."""
    canonical = MOD_ALIASES.get(token.lower())
    return canonical


def split_combination(text):
    """Split "W-S-1" into (["W", "S"], "1").

    The final element is the key; anything before it must be a modifier.  A bare
    "Super_L" therefore comes back as ([], "Super_L").
    """
    if not text or not text.strip():
        return [], ""
    tokens = [t for t in text.split("-") if t != ""]
    if not tokens:
        return [], ""
    mods = []
    for token in tokens[:-1]:
        canonical = canonical_modifier(token)
        mods.append(canonical if canonical else token)
    return mods, tokens[-1]


def canonical_key(text):
    """Rewrite a key string with modifiers in a stable order.

    Unknown tokens are kept verbatim; an unparseable string is returned
    unchanged so that nothing the user typed is ever silently mangled.
    """
    if not text:
        return text
    mods, key = split_combination(text)
    if not key:
        return text
    mods = sorted(dict.fromkeys(mods), key=lambda m: (MOD_RANK.get(m, 99), m))
    return "-".join(mods + [key])


#: Words people naturally type for modifiers.  Longest spellings first so that
#: "super" is not eaten by "s".
HUMAN_MODIFIERS = {
    "super": "W", "windows": "W", "windowskey": "W", "win": "W", "logo": "W",
    "cmd": "W", "command": "W", "meta4": "W", "mod4": "W", "superkey": "W",
    "control": "C", "ctrl": "C", "ctl": "C", "primary": "C",
    "alt": "A", "option": "A", "opt": "A", "mod1": "A",
    "shift": "S", "shft": "S",
    "meta": "M", "mod5": "M",
    "hyper": "H", "mod3": "H",
    "mod2": "Mod2", "numlockmod": "Mod2",
}

#: A lone modifier word means "that modifier key on its own", which labwc
#: spells as a keysym (and usually wants onRelease="yes").
STANDALONE_FOR = {
    "W": "Super_L", "A": "Alt_L", "S": "Shift_L", "C": "Control_L",
    "M": "Meta_L", "H": "Hyper_L",
}

#: Friendly key names -> XKB keysym names labwc understands.
KEY_ALIASES = {
    "enter": "Return", "return": "Return", "ret": "Return",
    "esc": "Escape", "escape": "Escape",
    "space": "space", "spacebar": "space", "spc": "space",
    "tab": "Tab", "backtab": "ISO_Left_Tab",
    "backspace": "BackSpace", "bksp": "BackSpace", "bs": "BackSpace",
    "delete": "Delete", "del": "Delete", "insert": "Insert", "ins": "Insert",
    "home": "Home", "end": "End",
    "pageup": "Page_Up", "pgup": "Page_Up", "prior": "Prior",
    "pagedown": "Page_Down", "pgdn": "Page_Down", "next": "Next",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "arrowup": "Up", "arrowdown": "Down", "arrowleft": "Left", "arrowright": "Right",
    "print": "Print", "printscreen": "Print", "prtsc": "Print",
    "menu": "Menu", "pause": "Pause", "scrolllock": "Scroll_Lock",
    "capslock": "Caps_Lock", "numlock": "Num_Lock",
    "plus": "plus", "minus": "minus", "hyphen": "minus",
    "comma": "comma", "period": "period", "dot": "period",
    "slash": "slash", "backslash": "backslash",
    "semicolon": "semicolon", "apostrophe": "apostrophe", "quote": "apostrophe",
    "grave": "grave", "backtick": "grave",
    "bracketleft": "bracketleft", "bracketright": "bracketright",
    "equal": "equal", "equals": "equal",
}

#: Human-facing spellings for the canonical modifier letters.
HUMAN_OF = {"C": "Ctrl", "A": "Alt", "S": "Shift", "W": "Super",
            "M": "Meta", "H": "Hyper", "Mod2": "Mod2"}

TOKEN_SPLIT = re.compile(r"[+\-,\s]+")


def _human_key_name(token):
    """Turn a typed key name into an XKB keysym name labwc will accept."""
    lowered = token.lower()
    if lowered in KEY_ALIASES:
        return KEY_ALIASES[lowered]
    if len(token) == 1:
        # labwc lowercases both sides when matching, so always emit the plain
        # lower-case letter: "Ctrl+Shift+T" and "ctrl-shift-t" both mean C-S-t.
        return token.lower()
    if re.fullmatch(r"f(1[0-9]|2[0-4]|[1-9])", lowered):
        return "F" + lowered[1:]
    if token.startswith("XF86") or token.startswith("KP_"):
        return token
    keyval = Gdk.keyval_from_name(token)
    if keyval and keyval != VOID_SYMBOL:
        return Gdk.keyval_name(keyval) or token
    # "super1" style typos fall through unchanged; labwc will ignore them and
    # the editor flags the key as unknown rather than silently rewriting it.
    return token


def parse_human(text):
    """Convert what a person types into labwc syntax.

    Accepts "Super+Shift+1", "super shift 1", "W-S-1", "Ctrl+Alt+t", "Super"
    (meaning the bare Super key) and so on.  Returns a canonical labwc string,
    or "" when there is nothing usable in the input.
    """
    if not text or not text.strip():
        return ""
    tokens = [t for t in TOKEN_SPLIT.split(text.strip()) if t]
    if not tokens:
        return ""
    if len(tokens) == 1:
        token = tokens[0]
        modifier = HUMAN_MODIFIERS.get(token.lower())
        if modifier is None and canonical_modifier(token):
            modifier = canonical_modifier(token)
        if modifier is not None:
            return STANDALONE_FOR.get(modifier, token)
        if token in STANDALONE_MODIFIERS or re.fullmatch(r"\w+_[LR]", token):
            return token
        return _human_key_name(token)

    # "Super+Shift" typed on the way to "Super+Shift+1" is incomplete, not a
    # key called "Shift": leave the key empty so the preview can say so.
    last = tokens[-1].lower()
    if len(tokens) > 1 and (HUMAN_MODIFIERS.get(last) or canonical_modifier(tokens[-1])):
        return ""

    mods = []
    for token in tokens[:-1]:
        modifier = HUMAN_MODIFIERS.get(token.lower()) or canonical_modifier(token)
        if modifier is None:
            # A non-modifier in the middle: treat everything after the first
            # modifier as the key so "ctrl t" style input still works.
            return canonical_key("-".join(mods + [tokens[-1]])) if mods else ""
        mods.append(modifier)
    key = _human_key_name(tokens[-1])
    return canonical_key("-".join(mods + [key]))


def human_of(text):
    """Render a labwc key string the way a person would type it."""
    mods, key = split_combination(text)
    if not key:
        return text
    parts = [HUMAN_OF.get(mod, mod) for mod in mods]
    return "+".join(parts + [key])


def is_known_key(text):
    """True when the final key name looks like a real keysym."""
    _mods, key = split_combination(text)
    if not key:
        return False
    if key in STANDALONE_MODIFIERS:
        return True
    keyval = Gdk.keyval_from_name(key)
    return bool(keyval and keyval != VOID_SYMBOL and Gdk.keyval_name(keyval)) or len(key) == 1


VOID_SYMBOL = 0xFFFFFF


def keyval_of(key_name):
    """Return the GDK keysym for a labwc key name, or 0."""
    if not key_name:
        return 0
    keyval = Gdk.keyval_from_name(key_name)
    if keyval and keyval != VOID_SYMBOL:
        return keyval
    if len(key_name) == 1:
        return Gdk.unicode_to_keyval(ord(key_name))
    # Common human spellings that XKB does not know.
    special = {
        "space": "space", "escape": "Escape", "esc": "Escape", "tab": "Tab",
        "return": "Return", "enter": "Return", "plus": "plus", "minus": "minus",
        "comma": "comma", "period": "period",
    }
    return Gdk.keyval_from_name(special.get(key_name.lower(), ""))


def name_of_keyval(keyval):
    """Return the XKB keysym name that labwc parses, or ""."""
    return Gdk.keyval_name(keyval) or ""


def masks_of(mods):
    """OR together the GDK masks for a list of canonical modifier letters."""
    mask = Gdk.ModifierType(0)
    for mod in mods:
        mask |= MOD_MASKS.get(mod, Gdk.ModifierType(0))
    return mask


def to_gtk(text):
    """Return (keyval, Gdk.ModifierType) for a labwc key string.

    Used for *display* only: labwc distinguishes some spellings that GTK
    normalises away, so the raw text stays authoritative.
    """
    mods, key = split_combination(text)
    return keyval_of(key), masks_of(mods)


def from_gtk(keyval, mask):
    """Build a labwc key string from a grabbed key event."""
    letters = [letter for bit, letter in MASK_LETTERS if mask & bit]
    key = name_of_keyval(keyval)
    return canonical_key("-".join(letters + [key]))


def label_of(text):
    """Human-readable label ("Super+Shift+1") for a labwc key string."""
    from gi.repository import Gtk

    mods, key = split_combination(text)
    keyval = keyval_of(key)
    if not key:
        return text
    mod_mask = masks_of(mods)
    label = Gtk.accelerator_get_label(keyval, mod_mask)
    return label or text


def is_standalone_modifier(key_name):
    return key_name in STANDALONE_MODIFIERS


def normalise_for_compare(text):
    """Conflict-comparison form: labwc matches keysyms case-insensitively."""
    mods, key = split_combination(text)
    if not key:
        return ""
    mods = sorted(dict.fromkeys(mods))
    return "-".join(mods + [key.lower()]).lower()
