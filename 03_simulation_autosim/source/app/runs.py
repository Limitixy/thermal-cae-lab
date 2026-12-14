"""Multi-run manager for AutoSim.

Each *run* is one ``run.py --case <dir>`` child process.  Runs are fully
independent: pause / resume / stop act on the chosen run only.  A background
monitor watches available physical memory; when it drops below the configured
threshold while at least two runs are active, the *most recently started* run
is suspended (and a ``notice`` event is emitted) so the older schemes keep
going.  The user can resume it at any time.

Windows specifics are implemented with ctypes only (no psutil dependency):

* ``NtSuspendProcess`` / ``NtResumeProcess`` from ``ntdll`` freeze a process
  tree; children are found with the Toolhelp32 snapshot API.
* ``GlobalMemoryStatusEx`` reports available physical memory.
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import threading
import time
from collections import deque
from ctypes import wintypes

STAGE_RE = re.compile(r'^\[([A-Za-z_][\w-]*)\]\s+(start|done|failed|skipped|pending)?')

CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
PROCESS_SUSPEND_RESUME = 0x0800
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
STILL_ACTIVE = 259

_WIN = os.name == 'nt'
_kernel32 = ctypes.windll.kernel32 if _WIN else None  # type: ignore[attr-defined]
_ntdll = ctypes.windll.ntdll if _WIN else None  # type: ignore[attr-defined]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', wintypes.DWORD),
        ('dwMemoryLoad', wintypes.DWORD),
        ('ullTotalPhys', ctypes.c_ulonglong),
        ('ullAvailPhys', ctypes.c_ulonglong),
        ('ullTotalPageFile', ctypes.c_ulonglong),
        ('ullAvailPageFile', ctypes.c_ulonglong),
        ('ullTotalVirtual', ctypes.c_ulonglong),
        ('ullAvailVirtual', ctypes.c_ulonglong),
        ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
    ]


class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ('dwSize', wintypes.DWORD),
        ('cntUsage', wintypes.DWORD),
        ('th32ProcessID', wintypes.DWORD),
        ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)),
        ('th32ModuleID', wintypes.DWORD),
        ('cntThreads', wintypes.DWORD),
        ('th32ParentProcessID', wintypes.DWORD),
        ('pcPriClassBase', ctypes.c_long),
        ('dwFlags', wintypes.DWORD),
        ('szExeFile', ctypes.c_char * 260),
    ]


if _WIN:
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32)]
    _kernel32.Process32First.restype = wintypes.BOOL
    _kernel32.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32)]
    _kernel32.Process32Next.restype = wintypes.BOOL
    _kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
    _kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
    _ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtSuspendProcess.restype = wintypes.LONG
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = wintypes.LONG


def child_env() -> dict:
    """Environment for a pipeline child: force UTF-8 on stdout/stderr."""
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    return env


def available_memory_mb() -> int | None:
    """Available physical memory in MiB (None when unsupported)."""
    if not _WIN:
        return None
    mem = _MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        return None
    return int(mem.ullAvailPhys // (1024 * 1024))


def _pid_parents() -> dict[int, int]:
    """Map pid -> parent pid for all visible processes."""
    if not _WIN:
        return {}
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, ctypes.c_void_p(-1).value):
        return {}
    parents: dict[int, int] = {}
    try:
        entry = _PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32)
        ok = _kernel32.Process32First(snap, ctypes.byref(entry))
        while ok:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            ok = _kernel32.Process32Next(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return parents


def process_tree(root_pid: int) -> list[int]:
    """The pid itself plus all descendants, optionally."""
    parents = _pid_parents()
    children: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        children.setdefault(ppid, []).append(pid)
    out = [int(root_pid)]
    stack = list(children.get(int(root_pid), []))
    while stack:
        pid = stack.pop()
        out.append(pid)
        stack.extend(children.get(pid, []))
    return out


def _pid_alive(pid: int) -> bool:
    """True while *pid* still runs (Windows only; False on any failure)."""
    if not _WIN:
        return False
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        ok = _kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok) and code.value == STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(handle)


def _taskkill(pid: int, tree: bool = False) -> None:
    args = ['taskkill', '/PID', str(int(pid)), '/F']
    if tree:
        args.insert(3, '/T')
    try:
        subprocess.run(args, capture_output=True, check=False,
                       creationflags=CREATE_NO_WINDOW)
    except OSError:
        pass


def kill_process_tree(root_pid: int) -> int:
    """Force-kill *root_pid* and every descendant; returns how many pids we saw.

    Works on suspended (paused) trees too: ``taskkill /F`` terminates even
    frozen processes, and surviving pids get a second individual pass.
    """
    if not _WIN or not root_pid:
        return 0
    pids = process_tree(root_pid)
    _taskkill(root_pid, tree=True)
    time.sleep(0.15)
    survivors = [pid for pid in pids if _pid_alive(pid)]
    for pid in survivors:
        _taskkill(pid)
    return len(pids)


def _ps_escape(text: str) -> str:
    return text.replace("'", "''")


def kill_processes_using(case_dirs) -> list[int]:
    """Kill any process whose command line points into one of *case_dirs*.

    This catches background windows that outlive the pipeline process itself
    (nTop review window, Fluent GUI, progress popup, orphaned ntopcl), so
    "stop" really stops everything for that case.  Our own interpreter and
    the PowerShell helper are excluded.  Pass one path or a list of paths.
    """
    if not _WIN:
        return []
    if isinstance(case_dirs, (str, os.PathLike)):
        raw = [str(case_dirs)]
    else:
        raw = [str(d) for d in case_dirs]
    targets = [t.strip() for t in raw if t and t.strip()]
    if not targets:
        return []
    checks: list[str] = []
    for target in targets:
        base = target.rstrip('\\/')
        # Require a path separator after the case dir so that "m3" never
        # matches "m3-1"; both slash styles are accepted.
        for tail in ('\\', '/'):
            needle = _ps_escape(base + tail)
            checks.append(
                f"$_.CommandLine.IndexOf('{needle}',"
                " [System.StringComparison]::OrdinalIgnoreCase) -ge 0"
            )
    joined = ' -or '.join(checks)
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -and "
        f"({joined}) }} | "
        "ForEach-Object { $p = $_.ProcessId; "
        "try { Stop-Process -Id $p -Force -ErrorAction Stop; Write-Output $p } catch {} }"
    )
    try:
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
             '-Command', script],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=10, creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    mine = os.getpid()
    out: list[int] = []
    for line in (proc.stdout or '').splitlines():
        line = line.strip()
        if line.isdigit():
            pid = int(line)
            if pid != mine:
                out.append(pid)
    return out


def _suspend_or_resume(pid: int, suspend: bool) -> bool:
    if not _WIN:
        return False
    handle = _kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, int(pid))
    if not handle:
        return False
    try:
        func = _ntdll.NtSuspendProcess if suspend else _ntdll.NtResumeProcess
        return func(handle) == 0
    finally:
        _kernel32.CloseHandle(handle)


class Run:
    """One pipeline invocation."""

    def __init__(self, key: int, case_id: str, case_dir, cmd: list[str]):
        self.key = key
        self.case_id = case_id
        self.case_dir = case_dir
        self.cmd = cmd
        self.proc: subprocess.Popen | None = None
        self.status = 'starting'
        self.started = time.time()
        self.ended: float | None = None
        self.stage = ''
        self.exit_code: int | None = None
        self.error = ''
        self.log: deque[str] = deque(maxlen=4000)
        self.paused_pids: list[int] = []
        self.stop_requested = False

    # -- helpers ---------------------------------------------------------
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def elapsed(self) -> str:
        seconds = int((self.ended or time.time()) - self.started)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f'{hours}:{minutes:02d}:{seconds:02d}'
        return f'{minutes:02d}:{seconds:02d}'

    def snapshot(self) -> dict:
        return {
            'key': self.key,
            'case_id': self.case_id,
            'case_dir': str(self.case_dir),
            'status': self.status,
            'stage': self.stage,
            'elapsed': self.elapsed(),
            'exit_code': self.exit_code,
            'error': self.error,
            'pid': self.proc.pid if self.proc is not None else None,
        }


class RunManager:
    """Owns the runs and the low-memory watchdog."""

    def __init__(self, on_event=None, mem_min_free_mb: int = 1024,
                 pause_on_low_mem: bool = True, poll_s: float = 2.0):
        self._lock = threading.RLock()
        self._runs: dict[int, Run] = {}
        self._next_key = 1
        self.on_event = on_event
        self.mem_min_free_mb = int(mem_min_free_mb)
        self.pause_on_low_mem = bool(pause_on_low_mem)
        self.poll_s = float(poll_s)
        self._closed = False
        self._monitor = threading.Thread(target=self._memory_loop, daemon=True)
        self._monitor.start()

    # -- plumbing --------------------------------------------------------
    def _emit(self, **event) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(event)
        except Exception:  # noqa: BLE001 - never break the reader threads
            pass

    def set_policy(self, pause_on_low_mem: bool, mem_min_free_mb: int) -> None:
        self.pause_on_low_mem = bool(pause_on_low_mem)
        self.mem_min_free_mb = max(64, int(mem_min_free_mb or 1024))

    def get(self, key: int) -> Run | None:
        with self._lock:
            return self._runs.get(int(key))

    def snapshot(self) -> list[dict]:
        with self._lock:
            runs = sorted(self._runs.values(), key=lambda r: r.key)
            return [r.snapshot() for r in runs]

    def log_tail(self, key: int, tail: int = 800) -> list[str]:
        run = self.get(key)
        if run is None:
            return []
        return list(run.log)[-tail:]

    def active(self) -> list[Run]:
        with self._lock:
            return [r for r in self._runs.values() if r.alive()]

    # -- lifecycle -------------------------------------------------------
    def start(self, cmd: list[str], case_id: str, case_dir) -> int:
        if self._closed:
            raise RuntimeError('运行管理器已关闭')
        with self._lock:
            for run in self._runs.values():
                if run.alive() and str(run.case_dir) == str(case_dir):
                    raise RuntimeError(f'案例 {case_id} 已经在运行')
            key = self._next_key
            self._next_key += 1
        flags = CREATE_NO_WINDOW
        proc = subprocess.Popen(
            cmd, cwd=str(case_dir), env=child_env(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace', bufsize=1,
            creationflags=flags,
        )
        run = Run(key, case_id, case_dir, cmd)
        run.proc = proc
        run.status = 'running'
        with self._lock:
            self._runs[key] = run
        self._emit(type='status', run=key, case_id=case_id, status='running',
                   stage='', elapsed=run.elapsed(), exit_code=None)
        self._emit(type='log', run=key, case_id=case_id,
                   line=f'$ {" ".join(cmd)}')
        threading.Thread(target=self._reader, args=(run,), daemon=True).start()
        return key

    def _reader(self, run: Run) -> None:
        proc = run.proc
        assert proc is not None and proc.stdout is not None
        try:
            for line in proc.stdout:
                text = line.rstrip('\r\n')
                run.log.append(text)
                self._emit(type='log', run=run.key, case_id=run.case_id, line=text)
                match = STAGE_RE.match(text)
                if match:
                    run.stage = match.group(1)
                    self._emit(type='stage', run=run.key, case_id=run.case_id,
                               stage=run.stage)
        finally:
            code = proc.wait()
            run.exit_code = code
            run.ended = time.time()
            if run.stop_requested:
                run.status = 'stopped'
            elif code == 0:
                run.status = 'done'
            else:
                run.status = 'failed'
            self._emit(type='status', run=run.key, case_id=run.case_id,
                       status=run.status, stage=run.stage,
                       elapsed=run.elapsed(), exit_code=code)

    # -- controls --------------------------------------------------------
    def pause(self, key: int, reason: str = '') -> bool:
        run = self.get(key)
        if run is None or not run.alive() or run.status == 'paused':
            return False
        pids = process_tree(run.proc.pid)  # type: ignore[union-attr]
        suspended = [pid for pid in pids if _suspend_or_resume(pid, True)]
        run.paused_pids = suspended
        run.status = 'paused'
        note = f'[AutoSim] 已暂停案例 {run.case_id}' + (f'（{reason}）' if reason else '')
        run.log.append(note)
        self._emit(type='log', run=key, case_id=run.case_id, line=note)
        self._emit(type='status', run=key, case_id=run.case_id,
                   status='paused', stage=run.stage,
                   elapsed=run.elapsed(), exit_code=None)
        return True

    def resume(self, key: int) -> bool:
        run = self.get(key)
        if run is None or not run.alive() or run.status != 'paused':
            return False
        pids = run.paused_pids or process_tree(run.proc.pid)  # type: ignore[union-attr]
        for pid in pids:
            _suspend_or_resume(pid, False)
        run.paused_pids = []
        run.status = 'running'
        note = f'[AutoSim] 继续案例 {run.case_id}'
        run.log.append(note)
        self._emit(type='log', run=key, case_id=run.case_id, line=note)
        self._emit(type='status', run=key, case_id=run.case_id,
                   status='running', stage=run.stage,
                   elapsed=run.elapsed(), exit_code=None)
        return True

    def _stop_tree(self, run: Run) -> tuple[bool, int]:
        """Kill the live process tree of *run* (works while paused)."""
        run.stop_requested = True
        proc_alive = run.proc is not None and run.proc.poll() is None
        pid = run.proc.pid if proc_alive and run.proc is not None else None
        seen = kill_process_tree(pid) if pid else 0
        active = proc_alive or run.status in ('starting', 'running', 'paused')
        if active:
            run.status = 'stopped'
            run.ended = run.ended or time.time()
            self._emit(type='status', run=run.key, case_id=run.case_id,
                       status='stopped', stage=run.stage,
                       elapsed=run.elapsed(), exit_code=run.exit_code)
        return active, seen

    def _sweep(self, runs: list[Run], sync: bool = False) -> None:
        """Kill leftover background windows for the given runs' case dirs.

        Runs in a daemon thread by default (PowerShell/WMI takes ~1.5 s and
        must not freeze the GUI); the result is reported in the run log.
        """
        dirs = [str(r.case_dir) for r in runs if str(r.case_dir or '').strip()]
        if not dirs:
            return

        def work() -> None:
            try:
                killed = kill_processes_using(dirs)
            except Exception:  # noqa: BLE001 - cleanup must never crash a thread
                killed = []
            for run in runs:
                text = (f'[AutoSim] 后台清理完成：终止遗留进程 {len(killed)} 个'
                        if killed else '[AutoSim] 后台清理完成：没有遗留进程')
                run.log.append(text)
                self._emit(type='log', run=run.key, case_id=run.case_id, line=text)

        if sync:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def stop(self, key: int) -> bool:
        """Terminate one run *and* its background windows.

        Works for running and paused runs (a paused tree is killed directly,
        without resuming it first).  For a run that already ended it still
        sweeps leftover windows started for that case (nTop review, Fluent,
        progress popup, orphaned ntopcl), so "stop" is a full stop for the
        case no matter what state the row is in.
        """
        run = self.get(key)
        if run is None:
            return False
        active, seen = self._stop_tree(run)
        text = (f'[AutoSim] 已停止案例 {run.case_id}：终止进程树 {seen} 个进程'
                if active else f'[AutoSim] 案例 {run.case_id} 已结束，开始清理遗留后台进程')
        run.log.append(text)
        self._emit(type='log', run=key, case_id=run.case_id, line=text)
        self._sweep([run])
        return True

    def stop_all(self) -> None:
        with self._lock:
            runs = list(self._runs.values())
        if not runs:
            return
        for run in runs:
            active, seen = self._stop_tree(run)
            text = (f'[AutoSim] 已停止案例 {run.case_id}：终止进程树 {seen} 个进程'
                    if active else f'[AutoSim] 案例 {run.case_id} 已结束，开始清理遗留后台进程')
            run.log.append(text)
            self._emit(type='log', run=run.key, case_id=run.case_id, line=text)
        self._sweep(runs)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with self._lock:
            runs = list(self._runs.values())
        for run in runs:
            self._stop_tree(run)
        # On exit a synchronous sweep is worth the ~1.5 s: nothing may be
        # left running behind a closed window.
        self._sweep(runs, sync=True)

    # -- memory watchdog -------------------------------------------------
    def _memory_loop(self) -> None:
        while not self._closed:
            free = available_memory_mb()
            if free is not None:
                self._emit(type='mem', free_mb=free,
                           threshold=self.mem_min_free_mb,
                           running=len(self.active()))
                if self.pause_on_low_mem and free < self.mem_min_free_mb:
                    self._maybe_pause_newest(free)
            time.sleep(self.poll_s)

    def _maybe_pause_newest(self, free_mb: int) -> None:
        running = [r for r in self.active() if r.status == 'running']
        if len(running) < 2:
            return
        newest = max(running, key=lambda r: r.started)
        reason = f'可用内存 {free_mb} MB < {self.mem_min_free_mb} MB'
        if self.pause(newest.key, reason=reason):
            self._emit(
                type='notice',
                run=newest.key,
                case_id=newest.case_id,
                text=(f'可用内存不足（{free_mb} MB < {self.mem_min_free_mb} MB），'
                      f'已自动暂停最后启动的方案「{newest.case_id}」，'
                      f'其他方案继续运行。可在运行列表选中它后点“继续选中”。'),
            )
