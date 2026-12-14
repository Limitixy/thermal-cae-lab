# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for AutoSim (Windows, one-dir, windowed).

Build from the repository root::

    pyinstaller packaging/AutoSim.spec --noconfirm --distpath dist --workpath build

Result: ``dist/AutoSim/AutoSim.exe`` plus the data folders below.  The EXE
re-enters itself with ``--cli`` for every pipeline run, so the target machine
needs no Python installation.

Notes
-----
* one-dir is intentional: the pipeline subprocess must start fast and some
  Fluent/nTop runs last tens of minutes.
* data files live next to the EXE; ``app/_app_root()``/``run._app_root()``
  resolve ROOT from ``sys.executable`` when frozen.
* ``app/agent_config.json`` is NOT bundled: in frozen mode the assistant keeps
  its key in ``%APPDATA%\\AutoSim\\agent_config.json``.
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))  # noqa: F821 (PyInstaller)

datas = [
    (os.path.join(ROOT, 'workflows'), 'workflows'),
    (os.path.join(ROOT, 'templates'), 'templates'),
    (os.path.join(ROOT, 'params.ntop.template.yaml'), '.'),
    (os.path.join(ROOT, 'params.fluent.template.yaml'), '.'),
    (os.path.join(ROOT, 'params.template.yaml'), '.'),
    (os.path.join(ROOT, 'README.md'), '.'),
    (os.path.join(ROOT, 'NOTES.md'), '.'),
    (os.path.join(ROOT, 'selftest', 'smoke', 'case.yaml'), os.path.join('selftest', 'smoke')),
    (os.path.join(ROOT, 'selftest', 'smoke', 'input', 'geom.ntop'),
     os.path.join('selftest', 'smoke', 'input')),
    (os.path.join(ROOT, 'app', 'agent_config.example.json'), 'app'),
]

hiddenimports = [
    'run',
    'new_case',
    'core.engine',
    'core.stages',
    'core.cfg',
    'core.paths',
    'core.fluent',
    'core.ntopio',
    'core.ntopsplice',
    'core.review',
    'core.plot',
    'core.progress',
    'app.agent',
    'app.api',
    'app.gui',
    'app.params',
    'app.runs',
]

a = Analysis(
    [os.path.join(ROOT, 'app', 'main.py')],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter.test', 'test', 'unittest', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)  # noqa: F821

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AutoSim',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory='.',  # keep workflows/templates/params next to the EXE
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='AutoSim',
)
