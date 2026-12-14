"""AutoSim entry point with four modes.

* default      -> Tk desktop window (``app/gui.py``)
* ``--cli``    -> the pipeline CLI (``run.py``); used by the window/API child
                  processes and by the frozen EXE to re-enter itself
* ``--api``    -> the local REST server (``app/api.py``)
* ``--progress`` -> the small nTop progress window; the frozen build re-enters
                  itself this way so double-clicking a run row works there too

In source mode::

    python app/main.py                 # GUI
    python app/main.py --cli --case v1 # pipeline
    python app/main.py --api --port 8765
    python app/main.py --progress <progress.json> --case v1 --stage ntop_run --keep

PyInstaller uses this module as the EXE entry (windowed, one-dir build).
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path


def _app_root() -> Path:
    """Repo root in source mode; the EXE folder when frozen."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _app_root()


def _show_error(exc: BaseException) -> None:
    """A windowed EXE has no console: show startup errors in a dialog."""
    text = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    sys.stderr.write(text)
    try:
        import tkinter.messagebox as messagebox
        messagebox.showerror('AutoSim 启动失败',
                             f'{exc}\n\n{text[-3000:]}')
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    gui_mode = not any(flag in argv for flag in ('--cli', '--api', '--progress'))
    try:
        if '--cli' in argv:
            argv.remove('--cli')
            import run  # noqa: E402
            return int(run.main(argv) or 0)

        if '--api' in argv:
            argv.remove('--api')
            from app import api  # noqa: E402
            return int(api.main(argv) or 0)

        if '--progress' in argv:
            argv.remove('--progress')
            from core.progress import _argv as progress_argv  # noqa: E402
            from core.progress import main as progress_main  # noqa: E402
            path, poll, case, stage, keep = progress_argv(argv)
            if not path:
                raise SystemExit('--progress requires a progress.json path')
            return int(progress_main(path, poll, case, stage, keep) or 0)

        from app import gui  # noqa: E402
        return int(gui.main() or 0)
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - last-resort UX guard
        if gui_mode:
            _show_error(exc)
        raise


if __name__ == '__main__':
    raise SystemExit(main())
