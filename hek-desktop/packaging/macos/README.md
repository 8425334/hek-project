# macOS packaging

## Artifacts

- `HEKDesktop-<version>-macOS-<arch>.app` bundled into a `.dmg`, plus `release-manifest.json` and `SHA256SUMS`.
- `hek` Core CLI available inside the app bundle (`HEKDesktop.app/Contents/MacOS/hek`) or from the locally installed Core wheel/single-file executable.

## Build steps (run on a macOS runner)

```bash
python scripts/build_release.py --single-file
python -m PyInstaller --noconfirm --clean --windowed --name HEKDesktop \
  --osx-bundle-identifier com.hek.desktop \
  --icon "hek-desktop/src/hek_desktop/assets/icons/app/hek.icns" \
  --paths hek-desktop/src \
  --collect-submodules hek_desktop --collect-submodules hek_core \
  --add-data "hek-desktop/src/hek_desktop/assets:hek_desktop/assets" \
  --add-data "hek-core/assets:hek_core/assets" \
  --add-data "hek-core/src/hek_core/contracts:hek_core/contracts" \
  hek-desktop/src/hek_desktop/app.py
hdiutil create -volname "HEK Desktop <version>" -srcfolder dist/HEKDesktop.app -ov -format UDZO dist/HEKDesktop-<version>.dmg
```

## Code signing and notarization (required for distribution)

```bash
codesign --force --deep --options runtime --timestamp \
  --sign "Developer ID Application: <Team Name> (<TEAM_ID>)" dist/HEKDesktop.app
codesign --verify --deep --strict --verbose=2 dist/HEKDesktop.app
xcrun notarytool submit dist/HEKDesktop-<version>.dmg \
  --keychain-profile "$HEK_NOTARY_PROFILE" --wait
xcrun stapler staple dist/HEKDesktop-<version>.dmg
spctl --assess --type execute --verbose=4 dist/HEKDesktop.app
```

The app bundle `Info.plist` `CFBundleShortVersionString` must equal `desktop_version` in `release-manifest.json`; set `CFBundleIconFile` to the bundled `hek.icns`; embed `release-manifest.json` in `Contents/Resources/` for version/fingerprint queries.

## Verification

```bash
dist/HEKDesktop.app/Contents/MacOS/hek --version --json
shasum -a 256 dist/HEKDesktop-<version>.dmg   # compare with SHA256SUMS / release-manifest.json
```
