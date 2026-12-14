"""Review gate: open the native app for the operator, block until a decision.

Two artefacts per review point:
  request  -> 30_review/request_<id>.json   (artifacts + digests + deadline)
  approval -> 30_review/approval_<id>.json  (decision + digests it was made on)

Approval is bound to the digests, so re-running an upstream stage invalidates it.
A Tk dialog is the default surface; `console` mode is the fallback for headless
runs (CI) and `auto` mode approves immediately (never used for real cases).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import paths


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def open_ntop(notebook: Path) -> None:
    subprocess.Popen([str(paths.ntop_gui()), str(notebook)], close_fds=True)


def ntop_window_open(notebook_name: str) -> bool:
    """True when an nTop window already shows that notebook (avoid duplicates)."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if 'nTop' in title and notebook_name.lower() in title.lower():
                found.append(title)
                return False
            return True

        user32.EnumWindows(_cb, 0)
        return bool(found)
    except Exception:      # window probing is a nicety, never a hard dependency
        return False


def open_fluent(case_file: Path) -> None:
    subprocess.Popen([str(paths.fluent()), '3ddp', '-i',
                      f'(file/read-case "{case_file.as_posix()}")'],
                     close_fds=True)


def build_request(ctx, kind: str, artifacts: list[Path], ui: dict) -> dict:
    req = {
        'kind': kind,
        'case_id': ctx.params.get('case_id'),
        'created': datetime.now().isoformat(timespec='seconds'),
        'expires': (datetime.now() + timedelta(hours=float(ui.get('stale_after_h', 72)))
                    ).isoformat(timespec='seconds'),
        'operator': ui.get('operator_name') or '',
        'artifacts': [{'path': str(p), 'sha256': sha256(p), 'bytes': p.stat().st_size}
                      for p in artifacts if Path(p).exists()],
    }
    path = ctx.path('30_review', f'request_{kind}.json')
    path.write_text(json.dumps(req, indent=2, ensure_ascii=False), encoding='utf-8')
    return req


def load_approval(ctx, kind: str, req: dict) -> dict | None:
    path = ctx.path('30_review', f'approval_{kind}.json')
    if not path.exists():
        return None
    appr = json.loads(path.read_text(encoding='utf-8'))
    if not appr.get('approved'):
        return {'approved': False, 'reason': appr.get('comment') or 'rejected'}
    current = {a['path']: a['sha256'] for a in req['artifacts']}
    stale = [p for p, h in (appr.get('artifacts') or {}).items() if current.get(p) != h]
    if stale:
        return {'approved': False, 'reason': f'approval is stale for {len(stale)} artifact(s)'}
    if req['expires'] < datetime.now().isoformat(timespec='seconds'):
        return {'approved': False, 'reason': 'request expired'}
    return {'approved': True, 'reviewer': appr.get('reviewer'), 'ts': appr.get('ts')}


def dialog(req: dict, notebook: Path | None, ui: dict, summary: list[str] | None = None,
           export_paths: list[str] | None = None, check=None) -> dict:
    """Tk approval dialog; returns {'approved': bool, 'reviewer': str}.

    ``export_paths`` are the .msh files the operator has to refresh by hand (the
    paths are already written into the nTop export blocks, so the dialog just
    hands them over ready to use).  ``check`` is optional: on "确认继续" it
    returns ``(ok, lines)``; a failed check is shown in the dialog with a
    "continue anyway?" escape hatch (the operator may know the warning is only a
    zone-name mismatch; a bare mesh is still rejected by ``export_bv``).
    """
    import tkinter as tk
    from tkinter import messagebox

    result = {'approved': False, 'reviewer': ui.get('operator_name') or 'operator'}
    root = tk.Tk()
    root.title(f"审查：{req['kind']} — {req.get('case_id')}")
    root.attributes('-topmost', bool(ui.get('topmost', True)))
    tk.Label(root, text=f"请先审查 {req['kind']} 结果，再决定是否继续",
             font=('Microsoft YaHei', 12, 'bold')).pack(padx=16, pady=(16, 6))
    for line in (summary or []):
        tk.Label(root, text=line, anchor='w', justify='left', wraplength=880,
                 fg='#0d47a1' if line.startswith('    ') else 'black',
                 font=('Consolas', 10)).pack(padx=16, anchor='w')
    if export_paths:
        tk.Label(root, text='导出出口（已写进 nTop 导出块，直接计算导出节点即可）',
                 font=('Microsoft YaHei', 10, 'bold'),
                 anchor='w').pack(padx=16, pady=(10, 2), anchor='w')
        for p in export_paths:
            tk.Label(root, text=str(p), anchor='w', justify='left', fg='#1565c0',
                     font=('Consolas', 9), wraplength=860).pack(padx=32, anchor='w')
    for a in req['artifacts']:
        tk.Label(root, text=f"{Path(a['path']).name}  {a['bytes'] / 1e6:.2f} MB",
                 anchor='w', justify='left').pack(padx=16, anchor='w')
        tk.Label(root, text=str(a['path']), anchor='w', justify='left',
                 fg='#1565c0', font=('Consolas', 9), wraplength=860).pack(
            padx=32, anchor='w')
    paths = '\n'.join(str(a['path']) for a in req['artifacts'])

    def copy(text):
        root.clipboard_clear()
        root.clipboard_append(text)

    tools = tk.Frame(root)
    tools.pack(padx=16, pady=(6, 0), fill='x')
    tk.Button(tools, text='复制全部路径', command=lambda: copy(paths)).pack(side='right')
    if export_paths:
        tk.Button(tools, text='打开导出目录',
                  command=lambda: os.startfile(str(Path(export_paths[0]).parent))
                  ).pack(side='right', padx=6)
        tk.Button(tools, text='复制导出路径',
                  command=lambda: copy('\n'.join(str(p) for p in export_paths))
                  ).pack(side='right')
    status = tk.Label(root, text='', anchor='w', justify='left', fg='#b71c1c',
                      wraplength=880, font=('Consolas', 9))
    status.pack(padx=16, anchor='w')
    btn = tk.Frame(root)
    btn.pack(pady=12)

    def do_open():
        if notebook and notebook.exists():
            open_ntop(notebook)

    def do_ok():
        if check is not None:
            try:
                ok, lines = check()
            except Exception as exc:  # a broken check must not block the operator
                ok, lines = True, [f'导出检查失败（已忽略）：{exc}']
            if not ok:
                text = '\n'.join(lines)
                status.configure(text=text)
                if not messagebox.askyesno(
                        '导出检查未通过',
                        text + '\n\n仍然继续？（不推荐：若 .msh 还没导出或没有命名边界，'
                               'export_bv 会立即拒绝并停下）',
                        parent=root):
                    return
        result.update(approved=True, reviewer=ent.get() or result['reviewer'])
        root.destroy()

    def do_no():
        result.update(approved=False, comment='rejected in dialog')
        root.destroy()

    if notebook:
        tk.Button(btn, text='打开 nTop 审阅', command=do_open, width=16).pack(side='left', padx=6)
    tk.Label(btn, text='审查人').pack(side='left', padx=(12, 4))
    ent = tk.Entry(btn, width=14)
    ent.insert(0, result['reviewer'])
    ent.pack(side='left')
    tk.Button(btn, text='确认继续', command=do_ok, width=12,
              bg='#2e7d32', fg='white').pack(side='left', padx=8)
    tk.Button(btn, text='打回', command=do_no, width=8).pack(side='left')
    root.mainloop()
    return result
