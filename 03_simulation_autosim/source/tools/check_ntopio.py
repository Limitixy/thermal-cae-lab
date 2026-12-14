"""Round-trip check for .ntop containers.

    python tools/check_ntopio.py [file.ntop ...]

Reads a notebook with core.ntopio and writes it back unchanged, then compares
byte for byte.  With no arguments it checks the bundled chain template plus
every cases/<id>/input/*.ntop and selftest/<id>/input/*.ntop file.

Exit code 0 = all identical, 1 = mismatch (or unreadable).
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import ntopio  # noqa: E402


def targets(argv: list[str]) -> list[Path]:
    if argv:
        return [Path(a) for a in argv]
    found = sorted((ROOT / 'templates').glob('*.ntop'))
    found += sorted((ROOT / 'cases').glob('*/input/*.ntop'))
    found += sorted((ROOT / 'selftest').glob('*/input/*.ntop'))
    return found


def main(argv: list[str]) -> int:
    files = targets(argv)
    if not files:
        print('no .ntop files found')
        return 1
    ok = True
    tmpdir = Path(tempfile.mkdtemp(prefix='ntopio-'))
    for path in files:
        if not path.is_file():
            print(f'{path}: missing')
            ok = False
            continue
        raw = path.read_bytes()
        nb = ntopio.Notebook.load(path)
        out = nb.to_bytes()
        same = out == raw
        print(f'{path.name:26s} {len(raw):13,d} B  chunks={len(nb.chunks):2d}  identical={same}')
        if not same:
            n = min(len(out), len(raw))
            diff = next((i for i in range(n) if out[i] != raw[i]), n)
            print(f'    first difference at byte {diff:,}  (out {len(out):,} vs src {len(raw):,})')
            out_path = tmpdir / path.name
            out_path.write_bytes(out)
            print(f'    rewritten copy: {out_path}')
            ok = False
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

