# Packaging AutoSim for Windows

The repository ships everything needed to build a standalone application and a
per-user installer.  The target machine does **not** need Python, but it does
need nTop and ANSYS Fluent 2025 R2 installed, because the pipeline calls those
executables.  AutoSim discovers `ntopcl.exe` / `ntop.exe` / `fluent.exe`
automatically (PATH, common install roots, `%APPDATA%\AutoSim\paths.json`, or
the `AUTOSIM_*` environment variables); no fixed install path is required.

## 1. Build the EXE (one-dir)

From the repository root, on Windows with Python 3.10+:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
```

The script uses the bundled DSH Python when present (it already ships
PyInstaller 6.x); otherwise it installs PyInstaller into the current Python.
Result:

```
dist\AutoSim\AutoSim.exe          <- double-click
dist\AutoSim\workflows\           <- data
dist\AutoSim\templates\
dist\AutoSim\params.*.template.yaml
dist\AutoSim\selftest\
...
```

The EXE is windowed (no console).  Every pipeline run is started as
`AutoSim.exe --cli --case <case dir>` (the frozen build re-enters itself),
`AutoSim.exe --api` starts the local REST server without the window, and
`AutoSim.exe --progress <progress.json> --case <id> --stage <stage> --keep`
opens the nTop progress window (used when double-clicking a row in the run list).

## 2. Build the installer + portable zip

Requires the .NET Framework 4.x C# compiler that ships with Windows
(`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`).  No 7-Zip, Inno
Setup or NSIS is needed.

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -Version 1.0.0
```

Output:

```
dist\AutoSim-Setup-1.0.0.exe          <- installer, single EXE
dist\AutoSim-1.0.0-portable.zip       <- unzip anywhere and run AutoSim.exe
dist\AutoSim\                         <- raw one-dir build
```

`build_installer.ps1` rebuilds the EXE first; use `-SkipExeBuild` to reuse an
existing `dist\AutoSim`.

The installer is `installer/boot.cs`: it embeds the staged payload as a zip
resource and is compiled with `/win32manifest:installer/asinvoker.manifest`.
The manifest matters — Windows' UAC "installer detection" would otherwise
demand administrator rights merely because the file is named `*Setup*.exe`.
(The 7-Zip `7z.sfx` stub has no manifest and gets flagged that way, which is
why it is no longer used.)

## 3. Installer behaviour

Double-click shows a small "AutoSim 安装程序" progress window, extracts the
payload to a temp folder, runs `install.ps1`, and removes the temp folder
afterwards.  There is no UAC prompt and no confirmation dialog.

| Step | What happens |
|---|---|
| Target | `%LOCALAPPDATA%\Programs\AutoSim` (per user, no admin required) |
| Upgrade | A running AutoSim is stopped, program files are replaced |
| Settings | `%APPDATA%\AutoSim\agent_config.json` is never touched by upgrade |
| Shortcuts | Start Menu + Desktop `AutoSim.lnk` |
| Uninstall | HKCU `...\Uninstall\AutoSim` entry + `uninstall.cmd` in the install dir |
| Launch | AutoSim starts after a successful install |

Uninstall via *Settings → Apps → AutoSim* or the install dir's
`uninstall.cmd`; it asks whether to delete `%APPDATA%\AutoSim`.

Automation hooks used by tests / silent installs (environment variables):

- `AUTOSIM_INSTALL_DIR` — override the install folder
- `AUTOSIM_NO_SHORTCUTS=1` — skip shortcuts + registry entry
- `AUTOSIM_NO_LAUNCH=1` — do not start AutoSim after copying

## 4. Files

| File | Purpose |
|---|---|
| `AutoSim.spec` | PyInstaller one-dir, windowed, data files next to the EXE |
| `build_exe.ps1` | Build `dist\AutoSim` |
| `build_installer.ps1` | Stage payload, compile the boot installer + portable zip |
| `installer/boot.cs` | Installer boot program (embeds payload.zip, runs install.ps1) |
| `installer/asinvoker.manifest` | `asInvoker` manifest embedded by csc (no UAC) |
| `installer/install.cmd`, `installer/install.ps1` | Installer body (copy, shortcuts, registry) |
| `installer/uninstall.cmd`, `installer/uninstall.ps1` | Uninstaller body |
| `installer/README-install.txt` | Chinese install notes copied into the install dir |

## 5. What is inside the package

Bundled: `app/`, `core/`, `workflows/`, `templates/`, the three
`params.*.template.yaml` files, `selftest/smoke` (only `case.yaml` and
`input/geom.ntop`), `README.md`, `NOTES.md`, and `app/agent_config.example.json`.

Deliberately excluded:

- `cases/` — user data, can be several GB; the app creates new cases under the
  chosen output directory.
- `app/agent_config.json` — contains the local API key; the frozen build keeps
  its settings in `%APPDATA%\AutoSim\agent_config.json` instead.
- `build/`, `dist/`, `__pycache__/`, local test scripts.

## 6. Pre-flight checklist before shipping

1. `python run.py --case selftest\smoke --force` passes on a clean machine
   (nTop + Fluent reachable).
2. `dist\AutoSim\AutoSim.exe` opens the window and `--api` answers
   `GET /health`.
3. `dist\AutoSim-Setup-1.0.0.exe` installs to the per-user folder, creates the
   shortcuts, registers the uninstall entry, and starts the app.
4. Uninstall removes shortcuts, registry entry and program files; choosing `y`
   also removes `%APPDATA%\AutoSim`.
5. AI dialog: enter a key, 测试连接 returns a reply (or ship without a key).

## 7. Troubleshooting

- **csc.exe not found** — Windows 10/11 normally ships .NET Framework 4.x.  If
  the folder is missing, install the .NET Framework 4.8 runtime/developer pack.
- **Installer blocked by SmartScreen/antivirus** — unsigned executables are
  sometimes flagged; sign the EXE or distribute the portable zip instead.
- **Install fails because files are locked** — close AutoSim first (the
  installer tries to stop it, but a manually started `AutoSim.exe` from
  another folder is not touched).
- **Stale build** — `build_exe.ps1` removes `build/` and `dist/` before
  building; `build_installer.ps1` removes `build/installer/` each run.
