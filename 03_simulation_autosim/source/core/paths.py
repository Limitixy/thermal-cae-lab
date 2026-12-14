"""Resolve external Windows tools across different installation layouts.

The pipeline needs three executables that are *not* part of this repository:

* ``ntopcl.exe``  - nTop's command-line evaluator
* ``ntop.exe``    - nTop's GUI (used by the review gate)
* ``fluent.exe``  - ANSYS Fluent (meshing/solver half)

They are installed in different places on different machines, so they must not be
hard-coded.  Resolution order (first existing file wins):

1. an explicit hint (for Fluent, ``fluent.exe`` from the params table)
2. environment variables
3. ``%APPDATA%\\AutoSim\\paths.json``
4. ``PATH`` (``shutil.which``)
5. common install roots / version directories

Every miss raises :class:`ToolNotFound` with the paths that were checked and the
three ways to point AutoSim at the right install.  Nothing is resolved at import
time: a machine without nTop can still open the GUI or run ``--help``.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path

CONFIG_PATH = Path(os.environ.get('APPDATA', str(Path.home()))) / 'AutoSim' / 'paths.json'

_ENV = {
    'ntopcl': ('AUTOSIM_NTOPCL', 'NTOPCL_EXE', 'NTOPCL'),
    'ntop': ('AUTOSIM_NTOP_GUI', 'AUTOSIM_NTOP', 'NTOP_GUI', 'NTOP_EXE'),
    'fluent': ('AUTOSIM_FLUENT', 'AUTOSIM_FLUENT_EXE', 'FLUENT_EXE', 'FLUENT'),
}
_CONFIG_KEYS = {
    'ntopcl': ('ntopcl', 'ntopcl_exe'),
    'ntop': ('ntop', 'ntop_gui', 'ntop_exe'),
    'fluent': ('fluent', 'fluent_exe'),
}


class ToolNotFound(FileNotFoundError):
    """Raised when an external executable cannot be found."""


def _expand(value) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value).strip().strip('"'))))


def _config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _configured(kind: str) -> list[Path]:
    data = _config()
    out = []
    for key in _CONFIG_KEYS[kind]:
        value = data.get(key)
        if value:
            p = _expand(value)
            if not p.is_absolute():
                p = CONFIG_PATH.parent / p
            out.append(p)
    return out


def _env_paths(kind: str) -> list[Path]:
    out = []
    for name in _ENV[kind]:
        value = os.environ.get(name)
        if value:
            out.append(_expand(value))
    return out


def _program_roots() -> list[Path]:
    roots: list[Path] = []
    for name in ('ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)'):
        value = os.environ.get(name)
        if value:
            roots.append(_expand(value))
    system_drive = os.environ.get('SystemDrive', 'C:')
    for drive in {system_drive, 'C:', 'D:', 'E:', 'F:'}:
        for pf in ('Program Files', 'Program Files (x86)'):
            roots.append(Path(f'{drive.rstrip(":")}:/{pf}'))
    out, seen = [], set()
    for p in roots:
        try:
            if p.is_dir() and str(p).lower() not in seen:
                out.append(p)
                seen.add(str(p).lower())
        except OSError:
            continue
    return out


def _patterns(kind: str) -> list[str]:
    pats: list[str] = []
    roots = _program_roots()
    local = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Programs'
    if kind == 'ntopcl':
        for pf in roots:
            pats += [
                str(pf / 'ntop*' / 'install' / 'ntopcl.exe'),
                str(pf / 'ntop*' / 'bin' / 'ntopcl.exe'),
                str(pf / 'ntop*' / 'ntopcl.exe'),
                str(pf / 'nTopology' / '*' / 'ntopcl.exe'),
                str(pf / 'nTopology' / '*' / 'install' / 'ntopcl.exe'),
                str(pf / 'nTopology' / '*' / 'bin' / 'ntopcl.exe'),
            ]
        pats += [
            str(local / 'ntop*' / 'install' / 'ntopcl.exe'),
            str(local / 'nTopology' / '*' / 'ntopcl.exe'),
        ]
        for drive in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
            pats += [f'{drive}:/ntop*/install/ntopcl.exe',
                     f'{drive}:/ntop*/bin/ntopcl.exe',
                     f'{drive}:/ntop*/ntopcl.exe']
    elif kind == 'ntop':
        for pf in roots:
            pats += [
                str(pf / 'ntop*' / 'install' / 'ntop.exe'),
                str(pf / 'ntop*' / 'bin' / 'ntop.exe'),
                str(pf / 'ntop*' / 'ntop.exe'),
                str(pf / 'nTopology' / '*' / 'ntop.exe'),
                str(pf / 'nTopology' / '*' / 'install' / 'ntop.exe'),
                str(pf / 'nTopology' / '*' / 'bin' / 'ntop.exe'),
            ]
        pats += [
            str(local / 'ntop*' / 'install' / 'ntop.exe'),
            str(local / 'nTopology' / '*' / 'ntop.exe'),
        ]
        for drive in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
            pats += [f'{drive}:/ntop*/install/ntop.exe',
                     f'{drive}:/ntop*/ntop.exe']
    elif kind == 'fluent':
        for pf in roots:
            pats += [
                str(pf / 'ANSYS Inc' / 'v*' / 'fluent' / 'ntbin' / 'win64' / 'fluent.exe'),
                str(pf / 'ANSYS Inc' / 'ANSYS Student' / 'v*' / 'fluent' / 'ntbin' / 'win64' / 'fluent.exe'),
            ]
        for name, value in os.environ.items():
            if name.upper().startswith('AWP_ROOT') and value:
                pats.append(str(_expand(value) / 'fluent' / 'ntbin' / 'win64' / 'fluent.exe'))
    return pats


def _version_key(path: str) -> tuple:
    m = re.search(r'[\\/]v(\d+)[\\/]', path, re.I)
    return (int(m.group(1)) if m else 0, str(path).lower())


def _candidates(kind: str, hints=()) -> list[Path]:
    # Explicit / env / config / PATH keep their precedence.  Only the
    # auto-discovered installs are version-sorted (newest first).
    priority: list[Path] = []
    priority += [_expand(h) for h in hints if h]
    priority += _env_paths(kind)
    priority += _configured(kind)
    names = {'ntopcl': ('ntopcl.exe', 'ntopcl'),
             'ntop': ('ntop.exe', 'ntop'),
             'fluent': ('fluent.exe', 'fluent')}[kind]
    for exe in names:
        found = shutil.which(exe)
        if found:
            priority.append(Path(found))
    auto: list[Path] = []
    for pattern in _patterns(kind):
        try:
            auto += [Path(p) for p in glob.glob(pattern, recursive=True)]
        except OSError:
            continue
    if kind == 'fluent':
        auto.sort(key=lambda p: _version_key(str(p)), reverse=True)
    # de-duplicate while keeping order
    uniq, seen = [], set()
    for p in priority + auto:
        key = str(p).lower()
        if key not in seen:
            uniq.append(p)
            seen.add(key)
    return uniq


def _report(kind: str, checked) -> str:
    label = {'ntopcl': 'ntopcl.exe', 'ntop': 'ntop.exe', 'fluent': 'fluent.exe'}[kind]
    env = ', '.join(_ENV[kind])
    lines = [f'{label} was not found.', '',
             f'Set {env}, add it to PATH, or write its full path to',
             f'  {CONFIG_PATH}', '',
             'Checked:']
    shown = [str(p) for p in checked[:18]]
    if shown:
        lines += [f'  - {p}' for p in shown]
    else:
        lines.append('  (no candidate paths — set an environment variable or paths.json)')
    if len(checked) > len(shown):
        lines.append(f'  ... and {len(checked) - len(shown)} more')
    return '\n'.join(lines)


def _resolve(kind: str, hints=()) -> Path:
    checked = _candidates(kind, hints)
    for p in checked:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    raise ToolNotFound(_report(kind, checked))


@lru_cache(maxsize=None)
def ntopcl() -> Path:
    """Full path to ``ntopcl.exe``; raises :class:`ToolNotFound` with diagnostics."""
    return _resolve('ntopcl')


@lru_cache(maxsize=None)
def ntop_gui() -> Path:
    """Full path to the nTop GUI, preferring ``ntop.exe`` next to ``ntopcl.exe``."""
    checked = []
    for p in _env_paths('ntop') + _configured('ntop'):
        checked.append(p)
        try:
            if p.is_file():
                return p
        except OSError:
            pass
    for name in ('ntop.exe', 'ntop'):
        found = shutil.which(name)
        if found:
            p = Path(found)
            checked.append(p)
            if p.is_file():
                return p
    try:
        near = ntopcl().parent / 'ntop.exe'
        checked.append(near)
        if near.is_file():
            return near
    except ToolNotFound:
        pass
    for pattern in _patterns('ntop'):
        for p in glob.glob(pattern, recursive=True):
            checked.append(Path(p))
            if Path(p).is_file():
                return Path(p)
    raise ToolNotFound(_report('ntop', checked))


@lru_cache(maxsize=None)
def fluent(hint: str = '') -> Path:
    """Full path to ``fluent.exe``; ``hint`` is the params-table path if any."""
    return _resolve('fluent', ((hint.strip(),) if hint else ()))  # one hint, if any


def check() -> dict:
    """Resolve all tools once and return a JSON-friendly diagnostic snapshot."""
    out = {}
    for key, fn in (('ntopcl', ntopcl), ('ntop', ntop_gui), ('fluent', fluent)):
        try:
            out[key] = str(fn())
        except ToolNotFound as exc:
            out[key] = None
            out[f'{key}_error'] = str(exc)
    return out
