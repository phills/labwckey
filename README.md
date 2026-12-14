# labwckey

A graphical keybind editor for [labwc](https://labwc.github.io), the wlroots
window-stacking compositor. It edits the `<keyboard>` section of
`~/.config/labwc/rc.xml` and reloads the running compositor when you save.

![labwckey editing a real rc.xml](docs/screenshot.png)

## Why another one

labwc uses the Openbox 3.6 configuration dialect, so
[obkey](https://github.com/nsf/obkey) — the Openbox key editor — is tantalisingly
close to being a labwc editor. This is a port of
[obkey2](https://github.com/aaron-imbrock/obkey2) (obkey modernised to Python 3
and GTK 3) that closes the gap:

- **labwc's action vocabulary, generated from the man page.** `labwc-actions(5)`
  is parsed by `tools/gen_actions.py` into `actions_gen.py`, so the action list
  and every argument (types, allowed values, defaults, help text) match the
  labwc you actually have installed. Re-run it after a labwc upgrade.
- **No Openbox leftovers.** No key chains, no `chroot`, no `finalactions`,
  no mousebinds pretending to be keys. labwc has none of those.
- **labwc's per-keybind attributes**: `onRelease`, `layoutDependent`,
  `allowWhenLocked`, `overrideInhibition` are checkboxes with explanations.
- **Type the hotkey the way you think of it.** `Super+Shift+1`, `ctrl alt t`,
  `Super Return`, `alt space` and `W-S-1` all work; the field tidies itself up
  and shows what labwc will read.
- **Press it instead.** The *Grab* button captures a real key combination and
  writes the XKB keysym name labwc expects (`XF86AudioMute`, `Super_L`, …).
- **Saves are surgical.** Only `<keyboard>` is rewritten; the rest of your file
  is spliced through unchanged. Opening and saving without editing produces a
  byte-identical file.
- **Nothing is thrown away.** Comments, `<default />`, `<layoutScope>`,
  `<repeatRate>`, unknown attributes and unknown actions are all preserved and
  written back.
- **It tells you when labwc will ignore you.** Duplicate key combinations
  (labwc matches keysyms case-insensitively, so `W-F` and `W-f` collide),
  keybinds that shadow a `<default />` binding, unknown action names, and
  Openbox-style chains that labwc cannot parse are all flagged before saving.

## Requirements

- Python 3.9+ with PyGObject and GTK 3
  (`python-gobject` and `gtk3` on Arch)
- labwc (only needed for the *reload on save* button; the editor works on files)

## Install

### Arch Linux

```bash
git clone https://aur.archlinux.org/labwckey.git
cd labwckey && makepkg -si
```

or the always-current `labwckey-git` package.

### From source

```bash
git clone https://github.com/phills/labwckey
cd labwckey
pip install --user .
labwckey
```

or run it straight from the checkout without installing:

```bash
PYTHONPATH=src python3 -m labwckey
```

## Usage

```bash
labwckey                 # edit ~/.config/labwc/rc.xml
labwckey ~/other/rc.xml  # edit a specific file
labwckey -h              # help, with provenance (versions, credits, paths)
labwckey --list          # print the keybinds
labwckey --check         # exit non-zero if anything would be ignored
labwckey --show-base     # show the base rc.xml files labwc ships
labwckey --copy-base     # replace rc.xml with the base config (backed up)
```

| Shortcut | Action |
| --- | --- |
| `Ctrl+S` | Save and reload labwc |
| `Ctrl+N` | New keybind |
| `Ctrl+F` | Filter the list |
| `Delete` | Remove the selected row |

Saving writes `rc.xml.bak` (the previous file) and then asks labwc to
reconfigure. If the editor was started outside the labwc session it falls back
to `SIGHUP` on the running compositor.

### Start again from the base config

labwc's package ships example configs in `/usr/share/doc/labwc/`: `rc.xml.all`
is the fully commented reference (16 keybinds) and `rc.xml` is a short example
(2 keybinds). When a config is beyond repair, *Use the labwc base config…* in
the menu button — or:

```bash
labwckey --show-base     # * marks the one --copy-base would pick
labwckey --copy-base     # copy it over ~/.config/labwc/rc.xml
labwckey --copy-base --from /usr/share/doc/labwc/rc.xml   # pick the other
```

The old file is kept as `rc.xml.bak` first, `~/.config/labwc/` is created if it
does not exist, the copy is written atomically, and labwc is asked to reload
(`--no-reload` skips that).

A copied file records where it came from in a comment after the XML
declaration — provenance that survives later edits, since the editor only
rewrites `<keyboard>`:

```xml
<!--
  Base config copied by labwckey 0.1.0 on 2026-12-14T14:21:10-0500
  Source: /usr/share/doc/labwc/rc.xml.all
  labwc: labwc 0.20.3
  Previous file kept as: /home/pls/.config/labwc/rc.xml.bak
-->
```

`--no-provenance` writes the file byte-for-byte as shipped. `labwckey -h` and
`labwckey --show-base` print that provenance back, along with the labwc and
labwckey versions.

Unlike a normal save this replaces the **whole** file — theme, core, mouse and
all — which is why the GUI confirms it first and names the backup.

### Keyboard-level settings

The `<default />` checkbox in the toolbar adds or removes labwc's built-in
keybinds. Other `<keyboard>` children (`<layoutScope>`, `<repeatRate>`,
`<repeatDelay>`, `<numlock>`) are shown as *settings* rows and are edited by hand —
they are written back untouched.

## How the key strings work

| You type | Written to rc.xml | labwc sees |
| --- | --- | --- |
| `Super+Shift+1` | `W-S-1` | super+shift+1 |
| `Ctrl+Alt+t` | `C-A-t` | ctrl+alt+t |
| `Super` | `Super_L` (with `onRelease`) | the Super key on its own |
| `alt space` | `A-space` | alt+space |
| `Print` | `Print` | the PrintScreen keysym |

Modifier letters are `S`, `C`, `A` (or `Mod1`), `W` (or `Mod4`), `M` (or
`Mod5`), `H` (or `Mod3`). The last element is always an XKB keysym name.

## Development

```bash
python3 -m unittest discover -s tests            # model + key tests
xvfb-run -a python3 -m unittest discover -s tests  # also the GUI smoke tests
./tools/gen_actions.py                            # regenerate the action table
./tools/gen_actions.py --check                    # verify it is current
```

Layout:

```
src/labwckey/keys.py        key syntax, human input, XKB names, grabbed keys
src/labwckey/model.py       lossless model of <keyboard> (parse, edit, save)
src/labwckey/actions_gen.py GENERATED from labwc-actions(5)
src/labwckey/defaults.py    labwc's built-in keybinds
src/labwckey/ui.py          GTK 3 window
tools/gen_actions.py        man page -> actions_gen.py
packaging/                  AUR PKGBUILDs
```

## Credits

Derived from [obkey](https://github.com/nsf/obkey) by nsf and its Python 3 port
[obkey2](https://github.com/aaron-imbrock/obkey2). Both are MIT licensed; the
same licence applies here. See [LICENSE](LICENSE).

## Licence

MIT.
