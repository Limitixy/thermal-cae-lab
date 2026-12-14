"""Small always-on-top progress window for the nTop stages.

``ntop_run`` / ``export_bv`` write ``progress.json`` next to the notebook and
this window polls it, so the operator can see which step nTop is crunching and
how long it has been running.  The window is independent of the nTop/clobber
process: closing it never stops the computation, and it can be re-opened at any
time from the AutoSim window (double-click the case row).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional


def write(path: Path, **kw) -> None:
    path.write_text(json.dumps(kw, ensure_ascii=False), encoding='utf-8')


def main(path: str, poll_ms: int = 400, case: str = '', stage: str = '',
         keep: bool = False) -> int:
    """Show the progress window.

    ``keep`` leaves the window open after the run finishes: the automatic window
    spawned by ``_run_stream`` closes itself, but one re-opened from the AutoSim
    run list should stay so the operator can read the final state (and it picks
    up a new run if ``progress.json`` becomes active again).
    """
    import tkinter as tk
    from tkinter import ttk

    p = Path(path)
    root = tk.Tk()
    window_title = f'nTop 进度 — {case}' if case else 'nTop 进度'
    root.title(window_title)
    root.attributes('-topmost', True)
    root.geometry('+80+80')
    root.configure(padx=14, pady=12)

    heading = 'nTop 计算中…'
    if stage:
        heading = f'nTop 计算中…（{stage}）'
    done_title = 'nTop 完成' + (f'（{stage}）' if stage else '')
    title = tk.Label(root, text=heading, font=('Segoe UI', 12, 'bold'))
    title.pack(anchor='w')
    if case:
        case_lbl = tk.Label(root, text=f'案例：{case}', font=('Segoe UI', 10),
                            fg='#333', anchor='w')
        case_lbl.pack(anchor='w')
    step = tk.Label(root, text='准备中', font=('Segoe UI', 10), width=46,
                    anchor='w', justify='left', wraplength=380)
    step.pack(anchor='w', pady=(6, 2))
    bar = ttk.Progressbar(root, length=380, mode='determinate', maximum=100)
    bar.pack(anchor='w', pady=4)
    meta = tk.Label(root, text='', font=('Segoe UI', 9), fg='#555', anchor='w')
    meta.pack(anchor='w')
    normal_hint = '可关闭此窗口，不影响计算；在软件里双击该案例可重新打开。'
    hint = tk.Label(root, text=normal_hint,
                    font=('Segoe UI', 8), fg='#888', anchor='w', wraplength=380,
                    justify='left')
    hint.pack(anchor='w', pady=(8, 0))

    state = {'seen_done': False}

    def tick():
        try:
            d = json.loads(p.read_text(encoding='utf-8-sig'))
        except Exception:
            root.after(poll_ms, tick)
            return
        if d.get('done'):
            title.config(text=done_title)
            step.config(text=d.get('detail') or '完成')
            bar['value'] = 100
            el = int(d.get('elapsed') or 0)
            meta.config(text=f'{el // 60:d}:{el % 60:02d}  '
                             f'步骤 {d.get("index", 0)}/{d.get("total", 0)}')
            if keep:
                if not state['seen_done']:
                    state['seen_done'] = True
                    hint.config(text='本次计算已结束；此窗口会保留，可手动关闭。')
                root.after(poll_ms, tick)
            else:
                root.after(1500, root.destroy)
            return
        if state['seen_done']:
            # progress.json was reused by a new nTop stage: go back to live mode
            state['seen_done'] = False
            root.title(window_title)
            title.config(text=heading)
            hint.config(text=normal_hint)
        step.config(text=d.get('detail', ''))
        bar['value'] = float(d.get('pct') or 0)
        el = int(d.get('elapsed') or 0)
        meta.config(text=f'{el // 60:d}:{el % 60:02d}  步骤 {d.get("index", 0)}/{d.get("total", 0)}')
        root.after(poll_ms, tick)

    tick()
    root.mainloop()
    return 0


def _argv(argv: list[str]) -> tuple[str, int, str, str, bool]:
    """Parse ``<progress.json> [--case X] [--stage Y] [--poll MS] [--keep]``."""
    path = ''
    case = ''
    stage = ''
    poll = 400
    keep = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--case' and i + 1 < len(argv):
            case = argv[i + 1]; i += 2; continue
        if a == '--stage' and i + 1 < len(argv):
            stage = argv[i + 1]; i += 2; continue
        if a == '--poll' and i + 1 < len(argv):
            poll = int(argv[i + 1]); i += 2; continue
        if a == '--keep':
            keep = True; i += 1; continue
        if not path and not a.startswith('--'):
            path = a
        i += 1
    return path, poll, case, stage, keep


if __name__ == '__main__':
    p, poll, c, s, keep = _argv(sys.argv[1:])
    sys.exit(main(p, poll, c, s, keep))
