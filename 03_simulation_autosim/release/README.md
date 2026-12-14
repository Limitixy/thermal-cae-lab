# release/

The portable Windows build is **not stored in git**. It is published as a GitHub Release asset:

- [https://github.com/Limitixy/thermal-cae-lab/releases/tag/v1.1.0](https://github.com/Limitixy/thermal-cae-lab/releases/tag/v1.1.0)
- `AutoSim-1.1.0-portable.zip` — 11.2 MB, `sha256 a6b53a9ce317e1fbdda36163e3a5efa7d91bde75b7a048c3648a6aa5299f43f2`

`SHA256SUMS.txt` in this folder pins the same hash, so a downloaded archive can be verified without
trusting the release page text.

The build is produced from this tree with:

```
packaging\build_exe.ps1        # PyInstaller one-dir -> dist\AutoSim\
packaging\build_installer.ps1  # Setup.exe (payload.zip) + portable zip
```

The installer is unsigned; Windows SmartScreen and some AV engines will warn. Prefer the portable zip
if that matters.
