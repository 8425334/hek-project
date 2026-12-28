# Windows packaging

## Artifacts

- `HEKDesktop-<version>-win-x64.zip` / installer (Inno Setup or WiX MSI) containing the PyInstaller onedir Desktop bundle, a `bin\hek.exe` shim for the wheel/single-file Core CLI, and the uninstaller.
- `release-manifest.json` and `SHA256SUMS` shipped alongside; installer must carry the same `desktop_version` / `source_fingerprint` as the manifest.

## Build steps (PowerShell, run on a Windows runner)

```powershell
python scripts/build_release.py --single-file
# Desktop bundle (onedir recommended so PySide6 plugins stay on disk):
python -m PyInstaller --noconfirm --clean --windowed --name HEKDesktop `
  --icon "hek-desktop/src/hek_desktop/assets/icons/app/hek.ico" `
  --paths hek-desktop/src `
  --collect-submodules hek_desktop --collect-submodules hek_core `
  --add-data "hek-desktop/src/hek_desktop/assets;hek_desktop/assets" `
  --add-data "hek-core/assets;hek_core/assets" `
  --add-data "hek-core/src/hek_core/contracts;hek_core/contracts" `
  hek-desktop/src/hek_desktop/app.py
```

Wrap `dist\HEKDesktop\` in an installer (Inno Setup `.iss` or WiX `.wxs`):

- Default install dir `%LOCALAPPDATA%\HEK\Desktop`; add `bin\` (with `hek.exe` Core CLI) to the user PATH; register an uninstaller entry.
- Use the bundled multi-size icon (`hek-desktop/src/hek_desktop/assets/icons/app/hek.ico`) for the executable, installer, shortcuts and uninstaller; include `release-manifest.json` and `SHA256SUMS` under the install dir; install `hek` as part of the bundle so Node/OpenSpec remain external prerequisites detected by Desktop.

## Code signing (optional, required for distribution)

```powershell
$signtool = "C:\Program Files (x86)\Windows Kits\10\bin\x64\signtool.exe"
& $signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
  /f $env:HEK_WIN_CERT_PFX /p $env:HEK_WIN_CERT_PASSWORD `
  dist\HEKDesktop\HEKDesktop.exe dist\HEKDesktop-<version>-setup.exe
& $signtool verify /pa /v dist\HEKDesktop-<version>-setup.exe
```

Sign both the desktop executable and the final installer; sign `hek.exe` (single-file CLI) if shipped as a standalone download. Keep certificate material outside the repository/CI logs (use GitHub encrypted secrets).

## Verification

```powershell
dist\HEKDesktop\bin\hek.exe --version --json     # or hek --version --json on PATH
dist\HEKDesktop\bin\hek.exe gates catalog --json
Get-FileHash dist\HEKDesktop-<version>-setup.exe -Algorithm SHA256
# compare hash with dist\release-manifest.json and SHA256SUMS
```
