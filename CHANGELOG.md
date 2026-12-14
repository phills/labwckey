# Changelog

## [0.1.0] - 2026-12-14

### Added
- Initial release: a GTK 3 keybind editor for labwc's `rc.xml` `<keyboard>`
  section, derived from obkey2 (which itself modernised obkey to Python 3/GTK 3).
- Action vocabulary generated from the installed `labwc-actions(5)` man page
  (`tools/gen_actions.py`), with argument types, choices, defaults and help.
- Human key entry: `Super+Shift+1`, `ctrl alt t`, `alt space` and `W-S-1` are
  all accepted and tidied into labwc syntax; a *Grab* dialog captures real key
  combinations as XKB keysym names.
- Per-keybind labwc attributes: `onRelease`, `layoutDependent`,
  `allowWhenLocked`, `overrideInhibition`.
- Conflict detection (including case-insensitive keysym collisions), shadowed
  `<default />` bindings, unknown actions and Openbox-style chains.
- Surgical save: only `<keyboard>` is rewritten, the rest of rc.xml is spliced
  through untouched; atomic write with `rc.xml.bak`; reload via
  `labwc --reconfigure` with a `SIGHUP` fallback.
- Copy labwc's shipped base config over `rc.xml`: `--copy-base` / *Use the
  labwc base config…* in the GUI. Keeps the old file as `rc.xml.bak`, creates
  `~/.config/labwc` when missing, writes atomically, reloads labwc, and adds a
  provenance comment (source, labwc version, labwckey version, timestamp,
  backup path) that later saves preserve. `--show-base`, `--from`,
  `--no-reload` and `--no-provenance` tune it.
- CLI: `--list`, `--check`, `--show-base`, `--copy-base`, `--version`, and
  `-h`/`--help` with a provenance block (version, credits, labwc version,
  base-config candidates, config path, and where the current file was copied
  from).
- AUR packaging for `labwckey` and `labwckey-git`.
