# AUR packaging

Two packages, both `arch=('any')`:

| Directory | Package | Source |
| --- | --- | --- |
| `labwckey/` | `labwckey` | release tarball of tag `v0.1.0` |
| `labwckey-git/` | `labwckey-git` | `git+https://github.com/phills/labwckey.git` |

## Building locally

```bash
cd packaging/labwckey && makepkg -si
```

## Publishing to the AUR

One-time: put your public key in the AUR account settings
(<https://aur.archlinux.org/account>), then:

```bash
# first upload creates the package
git clone ssh://aur@aur.archlinux.org/labwckey.git ~/aur/labwckey
cp packaging/labwckey/PKGBUILD packaging/labwckey/.SRCINFO ~/aur/labwckey/
cd ~/aur/labwckey
git add . && git commit -m "labwckey 0.1.0-1" && git push
```

Same for `labwckey-git`, with `packaging/labwckey-git/`.

## Cutting a new release

1. Bump `version` in `pyproject.toml` and `__init__.py`, add a `CHANGELOG.md` entry.
2. `git commit && git tag -a vX.Y.Z -m "labwckey X.Y.Z" && git push --tags`
3. Update `pkgver` in both PKGBUILDs, then in `packaging/labwckey`:
   ```bash
   updpkgsums
   makepkg --printsrcinfo > .SRCINFO
   ```
4. Copy `PKGBUILD` + `.SRCINFO` to the AUR clone, commit, push.
5. `makepkg --printsrcinfo > .SRCINFO` in `labwckey-git` too (pkgver is derived
   from git, so only the checksum-free metadata changes).

`.SRCINFO` is generated — never hand-edit it.
