"""Launcher for the nTop progress window (keeps the GUI process separate).

Source mode uses this script; the frozen EXE re-enters itself with
``--progress`` instead (``app/main.py``), so double-clicking a run row also
works in the packaged build.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.progress import _argv, main  # noqa: E402

if __name__ == '__main__':
    path, poll, case, stage, keep = _argv(sys.argv[1:])
    sys.exit(main(path, poll, case, stage, keep))
