"""Minimal YAML-subset reader + params schema for the coolplate workflow.

Only the subset we actually use is supported: block mappings, block lists,
inline scalars and inline flow lists.  No anchors, no multi-doc, no tags.
"""
from __future__ import annotations

import re
from pathlib import Path

# Legacy constants.  The unit cell (lattice) is defined inside the input nTop
# notebook now, so the params table no longer has a ``cell:`` section; these
# names are kept only to explain old tables and to be import-compatible.
CELL_TYPES = {'Gyroid': 0, 'Diamond': 1, 'Primitive': 2, 'IW_P': 3, 'FRD': 4}

MESH_DEFAULTS = dict(size_mm=0.05, min_mm=0.01)
REQUIRED_CELL = ('type', 'permutation', 'size_mm', 'offset_mm')


class CfgError(Exception):
    pass


def _scalar(tok: str):
    tok = tok.strip()
    if tok == '' or tok.lower() in ('null', '~'):
        return None
    if tok.lower() in ('true', 'false'):
        return tok.lower() == 'true'
    if tok.startswith('[') and tok.endswith(']'):
        inner = tok[1:-1].strip()
        return [] if not inner else [_scalar(x) for x in inner.split(',')]
    if (tok.startswith('"') and tok.endswith('"')) or (tok.startswith("'") and tok.endswith("'")):
        return tok[1:-1]
    try:
        return int(tok) if re.fullmatch(r'[-+]?\d+', tok) else float(tok)
    except ValueError:
        return tok


def _strip_comment(line: str) -> str:
    out, q = [], None
    for ch in line:
        if q:
            out.append(ch)
            if ch == q:
                q = None
        elif ch in '"\'':
            q = ch
            out.append(ch)
        elif ch == '#':
            break
        else:
            out.append(ch)
    return ''.join(out).rstrip()


def parse(text: str):
    rows = []
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line.strip():
            continue
        rows.append((len(line) - len(line.lstrip(' ')), line.strip()))
    obj, i = _block(rows, 0, rows[0][0] if rows else 0)
    if i != len(rows):
        raise CfgError(f'unparsed YAML at row {i}: {rows[i]}')
    return obj


def _block(rows, i, indent):
    if i >= len(rows):
        return None, i
    if rows[i][1].startswith('- '):
        return _list(rows, i, indent)
    return _map(rows, i, indent)


def _map(rows, i, indent):
    obj = {}
    while i < len(rows) and rows[i][0] == indent and not rows[i][1].startswith('- '):
        key, _, rest = rows[i][1].partition(':')
        key, rest = key.strip(), rest.strip()
        i += 1
        if rest:
            obj[key] = _scalar(rest)
        elif i < len(rows) and rows[i][0] > indent:
            obj[key], i = _block(rows, i, rows[i][0])
        else:
            obj[key] = None
    return obj, i


def _list(rows, i, indent):
    out = []
    while i < len(rows) and rows[i][0] == indent and rows[i][1].startswith('- '):
        body = rows[i][1][2:].strip()
        i += 1
        if body and ':' in body and not body.startswith('['):
            key, _, rest = body.partition(':')
            item = {key.strip(): _scalar(rest)}
            while i < len(rows) and rows[i][0] > indent:
                k, _, r = rows[i][1].partition(':')
                i += 1
                if r.strip():
                    item[k.strip()] = _scalar(r)
                elif i < len(rows) and rows[i][0] > indent:
                    item[k.strip()], i = _block(rows, i, rows[i][0])
                else:
                    item[k.strip()] = None
            out.append(item)
        elif body:
            out.append(_scalar(body))
        else:
            out.append(None)
    return out, i


def load_params(path) -> dict:
    text = Path(path).read_text(encoding='utf-8')
    data = parse(text) or {}
    return data


def validate(p: dict) -> tuple[dict, list[str], list[str]]:
    errs, warns = [], []
    # The unit cell (lattice) is defined inside the input notebook, so the old
    # ``cell:`` section is ignored on purpose: it must not override the notebook.
    if p.get('cell'):
        warns.append('cell section is ignored: the unit cell is defined inside the '
                     'input notebook; remove cell: from the params table')

    mesh = dict(MESH_DEFAULTS)
    mesh.update({k: v for k, v in (p.get('mesh') or {}).items() if v is not None})
    if mesh['min_mm'] > mesh['size_mm']:
        errs.append('mesh.min_mm must be <= mesh.size_mm')
    if mesh['min_mm'] > 0.15 * mesh['size_mm']:
        warns.append('mesh.min_mm > 0.15*size_mm: growth may be capped')

    resolved = dict(p)
    resolved.pop('cell', None)
    resolved['mesh'] = mesh
    resolved['export'] = dict(p.get('export') or {})
    # 'auto' means: keep the exported meshes inside the case dir (20_mesh / 03_mesh on
    # disk).  An absolute path still wins when the operator wants it elsewhere.
    resolved['export'].setdefault('dir', 'auto')
    return resolved, errs, warns
