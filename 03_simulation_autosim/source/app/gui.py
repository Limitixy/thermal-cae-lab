"""AutoSim desktop window (Tk).

Layout
------
* 输入/输出: pick a bodies-only nTop notebook (any file name), the nTop
  parameter table, the Fluent parameter table, an optional case id and the
  output folder that receives ``<case>/input`` + ``<case>/01_params ... 06_result``.
* 运行日志: every line of the pipeline as it happens.
* AI 助手: multi-provider chat (DeepSeek / OpenAI / Claude / Kimi / Qwen /
  GLM / custom) with a "思考强度" slider.  It is woken automatically when a
  run exits non-zero, can diagnose the current state, and can be started by
  the user at any time.
* API 设置: provider presets + a full parameter table + open the JSON file.
* 对外接口: start/stop the local REST API (``app/api.py``) so other tools can
  drive AutoSim over HTTP.

Launch by double-clicking ``AutoSim.bat`` (recommended; uses pythonw, no
console window) or ``AutoSim.pyw``.
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

ROOT = (Path(sys.executable).resolve().parent
        if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent.parent)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import agent, api as app_api, params as app_params, runs as app_runs  # noqa: E402

_STAGE_RE = re.compile(r'^\[([A-Za-z_][\w-]*)\]\s+(start|done|failed|skipped|pending)?')

FONT_UI = ('Microsoft YaHei UI', 10)
FONT_UI_SMALL = ('Microsoft YaHei UI', 9)
FONT_UI_BOLD = ('Microsoft YaHei UI', 10, 'bold')
FONT_MONO = ('Consolas', 10)
FONT_TITLE = ('Microsoft YaHei UI', 11, 'bold')

# slider position -> (reasoning_effort, label)
EFFORT_STEPS = [('', '关'), ('low', '低'), ('medium', '中'), ('high', '高')]
_LEVEL_COLORS = {'': '#888', 'low': '#0a6', 'medium': '#c80', 'high': '#c33'}

# Under pythonw a Tk callback exception is swallowed and the window can look
# frozen without any message.  Keep a small log so such failures are visible.
GUI_ERROR_LOG = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'AutoSim' / 'gui_errors.log'


def _python_exe() -> Path:
    """pythonw.exe cannot stream a child's stdout reliably; prefer python.exe."""
    exe = Path(sys.executable)
    if exe.name.lower().startswith('pythonw'):
        cand = exe.with_name('python.exe')
        if cand.is_file():
            return cand
    return exe


PYTHON = _python_exe()
FROZEN = bool(getattr(sys, 'frozen', False))


def _run_cmd(*args: str) -> list[str]:
    """Command that starts the pipeline.

    Frozen (PyInstaller) builds re-enter the same EXE with ``--cli``; source
    mode calls ``run.py`` with the current Python interpreter.
    """
    if FROZEN:
        return [sys.executable, '--cli', *args]
    return [str(PYTHON), str(ROOT / 'run.py'), *args]


def _progress_cmd(path: str, case: str, stage: str) -> list[str]:
    """Command that re-opens the progress window for an already running case.

    ``--keep`` makes the window stay after nTop reports done, so the operator can
    leave it open and watch the next stage.  Frozen builds re-enter the EXE with
    ``--progress`` (same trick as ``--cli``), so this works in the packaged app
    too instead of only in source mode.
    """
    args = [str(path), '--case', case, '--stage', stage or '', '--keep']
    if FROZEN:
        return [sys.executable, '--progress', *args]
    return [str(PYTHON), str(ROOT / 'tools' / 'progress_win.py'), *args]


class AutoSimApp:
    POLL_MS = 120
    MAX_LOG_LINES = 4000

    def __init__(self, root: tk.Tk):
        self.root = root
        self.queue: queue.Queue = queue.Queue()
        self.agent_cfg = agent.load_config()
        self.runs = app_runs.RunManager(
            on_event=self._on_run_event,
            mem_min_free_mb=int(self.agent_cfg.get('mem_min_free_mb') or 1024),
            pause_on_low_mem=bool(self.agent_cfg.get('pause_on_low_mem', True)))
        self.selected_run: int | None = None
        self.current_case: str | None = None
        self.last_stage: str = ''
        self.history: list[dict] = []
        self.free_mb: int | None = None
        self._progress_at: dict = {}
        self._progress_cache: dict = {}
        self._composing = False
        self.api = app_api.ApiServer(ROOT)

        root.title('AutoSim — nTop → 网格 → 审阅 → Fluent 自动化')
        root.geometry('1280x1060')
        root.minsize(1080, 860)
        try:
            root.tk.call('tk', 'scaling', 1.2)
        except tk.TclError:
            pass

        self._setup_style()
        outer = ttk.Frame(root, padding=(10, 8))
        outer.pack(fill='both', expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        self._build_inputs(outer)
        self._build_actions(outer)
        self._build_statebar(outer)
        self._build_runs(outer)
        self._build_panes(outer)
        self._build_footer(outer)
        self.root.after(300, self._place_sashes)

        self.root.after(self.POLL_MS, self._drain)
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self._log('AutoSim 就绪：选 nTop 文件 + 两份参数表 + 输出目录，然后点“开始运行”。')
        self._log('可同时运行多个方案：上方列表选中某一行后，可单独暂停/继续/停止它。')
        self._log('内存紧张时会自动暂停最后启动的方案并提示；其他方案继续运行。')
        self._log('说明：边界和导出都在 nTop 里手动完成（导出地址已写进导出块）；'
                  '审阅窗点“确认继续”后程序只读 .msh，Fluent 半程自动接上。')
        self._log('并行运行列表：双击行、点“进度”列的“打开”或右键，可重开进度窗口。')
        self._log('AI 助手：点“API 设置”选服务商、填 key；对话或点“诊断当前状态”。')
        self._log_environment()
        self._refresh_agent_status()

    def _log_environment(self) -> None:
        """Print the resolved install paths; a missing tool is a warning, not a crash."""
        try:
            from core import paths
        except Exception as exc:
            self._log(f'环境警告：路径解析模块不可用（{exc}）。')
            return
        for label, fn in (('nTopCL', paths.ntopcl), ('nTop GUI', paths.ntop_gui),
                          ('Fluent', paths.fluent)):
            try:
                self._log(f'环境：{label} = {fn()}')
            except Exception as exc:
                first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
                self._log(f'环境警告：{label} 未找到（{first}）；点“开始运行”前请配置安装路径。')

    # ------------------------------------------------------------------ style
    def _setup_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass
        style.configure('.', font=FONT_UI)
        style.configure('TLabel', font=FONT_UI)
        style.configure('TLabelframe.Label', font=FONT_UI_BOLD, foreground='#1f3b57')
        style.configure('TCheckbutton', font=FONT_UI)
        style.configure('TButton', font=FONT_UI, padding=(8, 3))
        style.configure('Accent.TButton', font=FONT_UI_BOLD)
        style.configure('Big.TButton', font=FONT_UI_BOLD, padding=(12, 5))
        style.configure('Hint.TLabel', font=FONT_UI_SMALL, foreground='#666')
        style.configure('Agent.TLabel', font=FONT_UI_SMALL, foreground='#0a6')
        style.configure('Status.TLabel', font=FONT_UI_BOLD)

    # ------------------------------------------------------------------ UI --
    def _build_inputs(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text='① 输入 / 输出', padding=(10, 6))
        frame.grid(row=0, column=0, sticky='ew')
        frame.columnconfigure(1, weight=1)

        self.var_ntop = tk.StringVar()
        self.var_ntop_params = tk.StringVar(value=str(ROOT / 'params.ntop.template.yaml'))
        self.var_fluent_params = tk.StringVar(value=str(ROOT / 'params.fluent.template.yaml'))
        self.var_case = tk.StringVar()
        self.var_outdir = tk.StringVar(value=str(ROOT / 'cases'))

        def browse_file(var: tk.StringVar, patterns: list[tuple[str, str]]) -> None:
            current = Path(var.get().strip())
            opts: dict = {'title': '选择文件', 'filetypes': patterns, 'parent': self.root}
            if current.parent.is_dir():
                opts['initialdir'] = str(current.parent)
            self._log(f'[浏览] 打开文件选择框（初始目录：{opts.get("initialdir", "系统默认")}）')
            path = filedialog.askopenfilename(**opts)
            self._log(f'[浏览] 文件选择框已返回：{path or "（取消）"}')
            if path:
                var.set(path)

        def browse_dir(var: tk.StringVar) -> None:
            current = Path(var.get().strip())
            opts: dict = {'title': '选择输出目录', 'parent': self.root}
            if current.is_dir():
                opts['initialdir'] = str(current)
            elif current.parent.is_dir():
                opts['initialdir'] = str(current.parent)
            self._log(f'[浏览] 打开目录选择框（初始目录：{opts.get("initialdir", "系统默认")}）')
            path = filedialog.askdirectory(**opts)
            self._log(f'[浏览] 目录选择框已返回：{path or "（取消）"}')
            if path:
                var.set(path)

        rows = [
            ('nTop 文件', self.var_ntop, '任意文件名；整条流水线的起点',
             lambda: browse_file(self.var_ntop, [('nTop 工程', '*.ntop'), ('所有文件', '*.*')])),
            ('nTop 参数表', self.var_ntop_params, '网格 / 导出 / 审阅（无 geometry 段）',
             lambda: browse_file(self.var_ntop_params, [('YAML', '*.yaml *.yml'), ('所有文件', '*.*')])),
            ('Fluent 参数表', self.var_fluent_params, '材料 / 边界 / 求解 / 报告曲线',
             lambda: browse_file(self.var_fluent_params, [('YAML', '*.yaml *.yml'), ('所有文件', '*.*')])),
            ('案例编号', self.var_case, '留空 = 用 nTop 文件名（自动转 ASCII）', None),
            ('输出目录', self.var_outdir, '每个案例一个子文件夹（输入与所有结果都放这里）',
             lambda: browse_dir(self.var_outdir)),
        ]
        for i, (label, var, hint, cmd) in enumerate(rows):
            ttk.Label(frame, text=label, width=12, anchor='w').grid(
                row=i, column=0, sticky='w', pady=3)
            ttk.Entry(frame, textvariable=var, font=FONT_UI).grid(
                row=i, column=1, sticky='ew', padx=(4, 5), pady=3)
            if cmd is not None:
                ttk.Button(frame, text='浏览…', width=8, command=cmd).grid(
                    row=i, column=2, pady=3)
            else:
                ttk.Label(frame, text='（可空）', style='Hint.TLabel').grid(
                    row=i, column=2, sticky='w')
            ttk.Label(frame, text=hint, style='Hint.TLabel').grid(
                row=i, column=3, sticky='w', padx=(8, 0), pady=3)

    def _build_actions(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.grid(row=1, column=0, sticky='ew', pady=(8, 4))
        self.btn_start = ttk.Button(bar, text='▶ 开始运行', style='Big.TButton',
                                    command=self.start)
        self.btn_pause = ttk.Button(bar, text='⏸ 暂停选中', command=self.pause_selected,
                                    state='disabled')
        self.btn_resume = ttk.Button(bar, text='▶ 继续选中', command=self.resume_selected,
                                     state='disabled')
        self.btn_stop = ttk.Button(bar, text='■ 停止选中', command=self.stop_selected,
                                   state='disabled')
        self.btn_stop_all = ttk.Button(bar, text='■ 停止全部', command=self.stop_all,
                                       state='disabled')
        self.btn_progress = ttk.Button(bar, text='打开进度窗',
                                       command=self._open_progress_selected,
                                       state='disabled')
        self.btn_case = ttk.Button(bar, text='打开案例目录', command=self.open_case_dir)
        self.btn_result = ttk.Button(bar, text='打开结果目录', command=self.open_result_dir)
        self.btn_outdir = ttk.Button(bar, text='打开输出目录', command=self.open_out_dir)
        self.btn_api = ttk.Button(bar, text='API 设置', command=self.open_api_settings)
        self.btn_rest = ttk.Button(bar, text='对外接口', command=self.open_api_server)
        for b in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_stop,
                  self.btn_stop_all, self.btn_progress, self.btn_case, self.btn_result,
                  self.btn_outdir):
            b.pack(side='left', padx=(0, 5))
        self.btn_api.pack(side='right')
        self.btn_rest.pack(side='right', padx=(0, 6))

    def _build_statebar(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.grid(row=2, column=0, sticky='ew', pady=(2, 4))
        self.var_status = tk.StringVar(value='运行中 0 · 暂停 0')
        self.var_agent = tk.StringVar()
        ttk.Label(bar, textvariable=self.var_status, style='Status.TLabel').pack(side='left')
        ttk.Label(bar, textvariable=self.var_agent, style='Agent.TLabel').pack(side='right')

    def _build_runs(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text='⏱ 并行运行（选中一行后可单独暂停 / 继续 / 停止）',
                               padding=(6, 4))
        frame.grid(row=3, column=0, sticky='ew', pady=(0, 4))
        frame.columnconfigure(0, weight=1)
        columns = ('case', 'stage', 'status', 'elapsed', 'progress')
        self.runs_table = ttk.Treeview(frame, columns=columns, show='headings',
                                       height=4, selectmode='browse')
        for column, title, width, anchor in (
                ('case', '案例', 240, 'w'), ('stage', '阶段', 140, 'w'),
                ('status', '状态', 80, 'w'), ('elapsed', '已运行', 80, 'w'),
                ('progress', '进度', 64, 'center')):
            self.runs_table.heading(column, text=title)
            self.runs_table.column(column, width=width, anchor=anchor)
        self.runs_table.grid(row=0, column=0, sticky='ew')
        self.runs_table.bind('<<TreeviewSelect>>', self._on_run_select)
        self.runs_table.bind('<ButtonRelease-1>', self._on_runs_click)
        self.runs_table.bind('<Double-1>', self._on_runs_double)
        self.runs_table.bind('<Button-3>', self._on_runs_right)
        ttk.Label(frame, text='双击任意行、点“进度”列的“打开”，或右键，可重新打开该案例的 nTop 进度窗',
                  style='Hint.TLabel').grid(row=1, column=0, sticky='w', pady=(2, 0))

    def _build_panes(self, parent: ttk.Frame) -> None:
        pane = ttk.PanedWindow(parent, orient='vertical')
        pane.grid(row=4, column=0, sticky='nsew')
        self.panes = pane

        log_frame = ttk.LabelFrame(pane, text='② 运行日志', padding=4)
        self.log = scrolledtext.ScrolledText(log_frame, wrap='none', height=14,
                                             state='disabled', font=FONT_MONO)
        self.log.pack(fill='both', expand=True)
        pane.add(log_frame, weight=3)

        chat_frame = ttk.LabelFrame(pane, text='③ AI 助手', padding=4)
        pane.add(chat_frame, weight=2)

        # Pack the input box and the toolbar from the bottom first, so they are
        # never squeezed out when the pane is short; the transcript then takes
        # whatever height is left.
        row = ttk.Frame(chat_frame)
        row.pack(side='bottom', fill='x', pady=(6, 0))
        self.var_say = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.var_say, font=FONT_UI)
        entry.pack(side='left', fill='x', expand=True)
        entry.bind('<Return>', lambda _e: self.send_chat())
        ttk.Button(row, text='发送', command=self.send_chat).pack(side='left', padx=(6, 0))

        tool = ttk.Frame(chat_frame)
        tool.pack(side='bottom', fill='x', pady=(5, 0))
        ttk.Label(tool, text='思考强度').pack(side='left')
        self.var_effort = tk.IntVar(value=self._effort_index())
        self.lbl_effort = ttk.Label(tool, text=EFFORT_STEPS[self.var_effort.get()][1],
                                    style='Status.TLabel')
        self.scale_effort = ttk.Scale(tool, from_=0, to=len(EFFORT_STEPS) - 1,
                                      orient='horizontal', length=110,
                                      command=self._on_effort_move)
        self.scale_effort.pack(side='left', padx=(4, 6))
        self.lbl_effort.pack(side='left', padx=(0, 10))
        ttk.Button(tool, text='诊断当前状态', command=self.diagnose).pack(side='left')
        ttk.Button(tool, text='清空对话', command=self.clear_chat).pack(side='left', padx=(6, 0))

        self.chat = scrolledtext.ScrolledText(chat_frame, wrap='word', height=8,
                                              state='disabled', font=FONT_UI)
        self.chat.pack(side='top', fill='both', expand=True)

        self.panes = pane

    def _place_sashes(self) -> None:
        """Give the log and the AI chat pane a sane initial split.

        Without an explicit sash position the vertical PanedWindow can open with
        the chat pane (thinking slider + input box) collapsed; users then have to
        drag it open manually.  56 %/44 % keeps the log readable and the chat
        toolbar/input always visible.
        """
        try:
            height = self.panes.winfo_height()
            if height < 320:
                self.root.after(200, self._place_sashes)
                return
            self.panes.sashpos(0, max(240, int(height * 0.53)))
        except Exception:  # noqa: BLE001 - layout is best effort
            pass

    def _build_footer(self, parent: ttk.Frame) -> None:
        self.var_hint = tk.StringVar(
            value='提示：参数表见 README §4；软件用法见 README §10；'
                  '其他程序可调 127.0.0.1 REST 接口（“对外接口”）。')
        ttk.Label(parent, textvariable=self.var_hint, style='Hint.TLabel').grid(
            row=5, column=0, sticky='w', pady=(4, 0))

    # ------------------------------------------------------------------ ai --
    def _effort_index(self) -> int:
        effort = str(self.agent_cfg.get('reasoning_effort') or '')
        for i, (value, _label) in enumerate(EFFORT_STEPS):
            if value == effort:
                return i
        return 0

    def _on_effort_move(self, _value=None) -> None:
        idx = int(round(float(self.scale_effort.get())))
        idx = max(0, min(len(EFFORT_STEPS) - 1, idx))
        effort, label = EFFORT_STEPS[idx]
        self.var_effort.set(idx)
        self.lbl_effort.configure(text=label)
        self.agent_cfg['reasoning_effort'] = effort
        try:
            agent.save_config(self.agent_cfg)
        except OSError:
            pass
        self._refresh_agent_status()

    def _refresh_agent_status(self) -> None:
        self.agent_cfg = agent.load_config()
        try:
            self.runs.set_policy(bool(self.agent_cfg.get('pause_on_low_mem', True)),
                                 int(self.agent_cfg.get('mem_min_free_mb') or 1024))
        except (AttributeError, TypeError, ValueError):
            pass
        if agent.is_ready(self.agent_cfg):
            p = agent.preset(self.agent_cfg.get('provider'))
            self.var_agent.set(f'AI：{p["label"]} / {self.agent_cfg.get("model")}')
        else:
            self.var_agent.set('AI：未配置（点“API 设置”）')

    def _ask_agent(self, extra: str | None = None, remember: bool = False) -> None:
        ctx = agent.status_prompt(self.current_case, self.last_stage,
                                  '\n'.join(self._selected_tail()))
        messages: list[dict] = [
            {'role': 'system', 'content': agent.SYSTEM_PROMPT},
            {'role': 'user', 'content': '（运行上下文）\n' + ctx},
        ]
        messages += self.history
        if extra:
            messages.append({'role': 'user', 'content': extra})
        try:
            text = agent.chat(messages, self.agent_cfg)
        except agent.AgentError as exc:
            text = f'AI 助手调用失败：{exc}'
        if remember:
            self.history.append({'role': 'assistant', 'content': text})
        self.queue.put(('chat', text))

    def send_chat(self) -> None:
        text = self.var_say.get().strip()
        if not text:
            return
        self.var_say.set('')
        self._append_chat('user', text)
        self.history.append({'role': 'user', 'content': text})
        threading.Thread(target=self._ask_agent, kwargs={'remember': True}, daemon=True).start()

    def diagnose(self) -> None:
        if not agent.is_ready(self.agent_cfg):
            self._append_chat('assistant',
                              '还没有配置 AI API key。点“API 设置”选择服务商并填入 key，然后重试。')
            return
        self._append_chat('user', '（诊断当前状态）')
        prompt = ('请主动检查当前运行状态：如果正在运行，说明目前进展与风险；如果已停止/失败，'
                  '指出问题出在哪一层并给 2~4 条具体动作；如果尚未开始，提示用户下一步。')
        threading.Thread(target=self._ask_agent, kwargs={'extra': prompt}, daemon=True).start()

    def _auto_diagnose(self, code: int) -> None:
        tail = '\n'.join(self._selected_tail())
        if not agent.is_ready(self.agent_cfg):
            self._append_chat('assistant',
                              f'本次运行以 exit {code} 结束，但我还没有配置 AI key，无法自动诊断。\n'
                              '可以：1) 点“API 设置”配置 key 后点“诊断当前状态”；'
                              '2) 把上面日志末尾贴给 AI。')
            return
        self._append_chat('assistant', '（运行异常，正在请求 AI 助手诊断…）')
        prompt = (f'运行以 exit {code} 结束。请判断阻塞发生在哪一层（参数/网格/nTop/审阅/Fluent），'
                  f'并给出 2~4 条具体修复动作；如果只是正常中间状态，请指出。\n\n'
                  f'日志末尾：\n```\n{tail[-4000:]}\n```')
        threading.Thread(target=self._ask_agent, kwargs={'extra': prompt}, daemon=True).start()

    # ------------------------------------------------------------- settings --
    def open_api_settings(self) -> None:
        win = tk.Toplevel(self.root)
        win.title('API 设置')
        win.transient(self.root)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=12)
        body.pack(fill='both', expand=True)

        cfg = agent.load_config()
        labels = agent.preset_labels()
        keys = [k for k, _ in labels]
        var_provider = tk.StringVar(value=agent.preset(cfg.get('provider'))['label'])
        var_key = tk.StringVar(value=str(cfg.get('api_key') or ''))
        var_base = tk.StringVar(value=str(cfg.get('base_url') or ''))
        var_model = tk.StringVar(value=str(cfg.get('model') or ''))

        ttk.Label(body, text='服务商', width=10, anchor='w').grid(row=0, column=0, sticky='w', pady=3)
        combo = ttk.Combobox(body, textvariable=var_provider, width=30, state='readonly',
                             values=[label for _, label in labels], font=FONT_UI)
        combo.grid(row=0, column=1, columnspan=2, sticky='w', pady=3)

        def on_provider(_event=None) -> None:
            idx = combo.current()
            if idx < 0 or idx >= len(keys):
                return
            filled = agent.apply_provider(cfg, keys[idx])
            var_base.set(filled['base_url'])
            var_model.set(filled['model'])
            preset = agent.preset(keys[idx])
            hint.configure(text=f'思考强度：{_reasoning_hint(keys[idx])}\n'
                                f'默认环境变量：{preset["env"] or "—"}')

        combo.bind('<<ComboboxSelected>>', on_provider)

        for i, (label, var, show) in enumerate([
            ('API Key', var_key, '*'),
            ('Base URL', var_base, ''),
            ('Model', var_model, ''),
        ], start=1):
            ttk.Label(body, text=label, width=10, anchor='w').grid(row=i, column=0, sticky='w', pady=3)
            ttk.Entry(body, textvariable=var, width=52, show=show, font=FONT_UI).grid(
                row=i, column=1, columnspan=2, sticky='w', pady=3)

        hint = ttk.Label(body,
                         text='思考强度：' + _reasoning_hint(cfg.get('provider')) + '\n'
                              '默认环境变量：'
                              + (agent.preset(cfg.get('provider'))['env'] or '—'),
                         style='Hint.TLabel', wraplength=520, justify='left')
        hint.grid(row=4, column=0, columnspan=3, sticky='w', pady=(2, 6))
        result = ttk.Label(body, text='', style='Hint.TLabel')
        result.grid(row=5, column=0, columnspan=3, sticky='w')

        def current() -> dict:
            idx = combo.current()
            provider = keys[idx] if 0 <= idx < len(keys) else cfg.get('provider')
            new = dict(cfg)
            new.update({
                'provider': provider,
                'api_key': var_key.get().strip(),
                'base_url': var_base.get().strip() or agent.preset(provider)['base_url'],
                'model': var_model.get().strip() or agent.preset(provider)['model'],
            })
            return new

        def save() -> None:
            new = current()
            try:
                agent.save_config(new)
            except OSError as exc:
                messagebox.showerror('AutoSim', f'保存失败：{exc}', parent=win)
                return
            self._refresh_agent_status()
            win.destroy()

        def test() -> None:
            result.configure(text='测试中…')
            new = current()

            def worker() -> None:
                try:
                    reply = agent.chat([
                        {'role': 'system', 'content': agent.SYSTEM_PROMPT},
                        {'role': 'user', 'content': '连通性测试：只回复“ok”。'},
                    ], new, timeout_s=30)
                    text = f'连接成功：{reply[:120]}'
                except agent.AgentError as exc:
                    text = f'连接失败：{exc}'
                self.queue.put(('log', '[AI] ' + text))
                win.after(0, lambda: result.configure(text=text))

            threading.Thread(target=worker, daemon=True).start()

        def open_table() -> None:
            self.open_config_table(win)

        row = ttk.Frame(body)
        row.grid(row=6, column=0, columnspan=3, sticky='ew', pady=(8, 0))
        ttk.Button(row, text='参数配置表…', command=open_table).pack(side='left')
        ttk.Button(row, text='打开配置文件', command=_open_config_file).pack(side='left', padx=6)
        ttk.Button(row, text='测试连接', command=test).pack(side='right', padx=4)
        ttk.Button(row, text='保存', command=save).pack(side='right', padx=4)
        ttk.Button(row, text='取消', command=win.destroy).pack(side='right')

    def open_config_table(self, parent: tk.Misc | None = None) -> None:
        """Editable table of every key in app/agent_config.json."""
        win = tk.Toplevel(parent or self.root)
        win.title('AI 参数配置表')
        win.transient(parent or self.root)
        win.grab_set()
        body = ttk.Frame(win, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='每行对应 agent_config.json 的一个键；改完点“保存”。',
                  style='Hint.TLabel').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 6))
        cfg = agent.load_config()
        entries: dict[str, tk.StringVar] = {}
        for i, (key, value) in enumerate(agent.config_rows(cfg), start=1):
            ttk.Label(body, text=key, width=18, anchor='w').grid(row=i, column=0, sticky='w', pady=2)
            var = tk.StringVar(value=value)
            show = '*' if key in ('api_key', 'api_token') else ''
            ttk.Entry(body, textvariable=var, width=46, show=show, font=FONT_UI).grid(
                row=i, column=1, sticky='w', pady=2)
            entries[key] = var

        def save() -> None:
            new = dict(cfg)
            for key, var in entries.items():
                text = var.get().strip()
                if key in ('temperature',):
                    try:
                        new[key] = float(text)
                    except ValueError:
                        messagebox.showerror('AutoSim', f'{key} 必须是数字', parent=win)
                        return
                elif key in ('timeout_s',):
                    try:
                        new[key] = float(text)
                    except ValueError:
                        messagebox.showerror('AutoSim', f'{key} 必须是数字', parent=win)
                        return
                elif key in ('max_tokens', 'api_port', 'mem_min_free_mb'):
                    try:
                        new[key] = int(float(text))
                    except ValueError:
                        messagebox.showerror('AutoSim', f'{key} 必须是整数', parent=win)
                        return
                elif key in ('pause_on_low_mem',):
                    new[key] = text.strip().lower() in (
                        '1', 'true', 'yes', 'on', '是', '开')
                else:
                    new[key] = text
            if new.get('provider') not in agent.PROVIDERS:
                messagebox.showerror('AutoSim', 'provider 不合法，可选：'
                                     + ', '.join(agent.PROVIDERS), parent=win)
                return
            try:
                agent.save_config(new)
            except OSError as exc:
                messagebox.showerror('AutoSim', f'保存失败：{exc}', parent=win)
                return
            self._refresh_agent_status()
            win.destroy()

        row = ttk.Frame(body)
        row.grid(row=len(entries) + 1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        ttk.Button(row, text='打开 JSON 文件', command=_open_config_file).pack(side='left')
        ttk.Button(row, text='保存', command=save).pack(side='right', padx=4)
        ttk.Button(row, text='取消', command=win.destroy).pack(side='right')

    # ------------------------------------------------------------ api server --
    def open_api_server(self) -> None:
        win = tk.Toplevel(self.root)
        win.title('对外接口（本地 REST API）')
        win.transient(self.root)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=12)
        body.pack(fill='both', expand=True)

        cfg = agent.load_config()
        var_port = tk.StringVar(value=str(cfg.get('api_port') or 8765))
        var_token = tk.StringVar(value=str(cfg.get('api_token') or ''))
        var_url = tk.StringVar(value=self.api.url() if self.api.running else '未启动')
        var_state = tk.StringVar(value='运行中' if self.api.running else '已停止')

        ttk.Label(body, text='端口', width=8, anchor='w').grid(row=0, column=0, sticky='w', pady=3)
        ttk.Entry(body, textvariable=var_port, width=10).grid(row=0, column=1, sticky='w')
        ttk.Label(body, text='令牌（可空）', width=10, anchor='w').grid(row=1, column=0, sticky='w', pady=3)
        ttk.Entry(body, textvariable=var_token, width=32).grid(row=1, column=1, sticky='w')
        ttk.Label(body, text='地址', width=8, anchor='w').grid(row=2, column=0, sticky='w', pady=3)
        ttk.Label(body, textvariable=var_url).grid(row=2, column=1, sticky='w')
        ttk.Label(body, textvariable=var_state, style='Status.TLabel').grid(
            row=3, column=1, sticky='w', pady=(4, 0))
        ttk.Label(body, text='只监听 127.0.0.1；可调用 GET /status /runs /log，'
                             'POST /run /pause /resume /stop /chat（多个方案可同时运行）。',
                  style='Hint.TLabel', wraplength=430).grid(
            row=4, column=0, columnspan=2, sticky='w', pady=(6, 6))

        def start() -> None:
            try:
                port = int(var_port.get().strip())
            except ValueError:
                messagebox.showerror('AutoSim', '端口必须是整数', parent=win)
                return
            token = var_token.get().strip()
            try:
                url = self.api.start(port, token)
            except OSError as exc:
                messagebox.showerror('AutoSim', f'启动失败：{exc}', parent=win)
                return
            var_url.set(url)
            var_state.set('运行中')
            cfg2 = agent.load_config()
            cfg2['api_port'] = port
            cfg2['api_token'] = token
            try:
                agent.save_config(cfg2)
            except OSError:
                pass
            self._log(f'[API] 对外接口已启动：{url}')

        def stop() -> None:
            self.api.stop()
            var_url.set('未启动')
            var_state.set('已停止')
            self._log('[API] 对外接口已停止')

        row = ttk.Frame(body)
        row.grid(row=5, column=0, columnspan=2, sticky='e', pady=(8, 0))
        ttk.Button(row, text='启动', command=start).pack(side='left', padx=4)
        ttk.Button(row, text='停止', command=stop).pack(side='left', padx=4)
        ttk.Button(row, text='关闭', command=win.destroy).pack(side='left')

    # --------------------------------------------------------------- logging --
    def _log(self, text: str) -> None:
        self.log.configure(state='normal')
        self.log.insert('end', text + '\n')
        try:
            lines = int(self.log.index('end-1c').split('.')[0])
        except (tk.TclError, ValueError):
            lines = 0
        if lines > self.MAX_LOG_LINES:
            self.log.delete('1.0', f'{lines - 3000}.0')
        self.log.see('end')
        self.log.configure(state='disabled')

    def report_callback_exception(self, exc, val, tb) -> None:  # noqa: D401
        """Log Tk callback errors; pythonw otherwise hides them completely."""
        import traceback

        text = ''.join(traceback.format_exception(exc, val, tb))
        try:
            GUI_ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
            with GUI_ERROR_LOG.open('a', encoding='utf-8') as fh:
                fh.write(f'\n[{time.strftime("%Y-%m-%d %H:%M:%S")}]\n{text}')
        except OSError:
            pass
        try:
            self._log(f'界面内部异常（详情见 {GUI_ERROR_LOG}）：{val}')
        except Exception:
            pass

    def _append_chat(self, role: str, text: str) -> None:
        prefix = '我：' if role == 'user' else 'AI 助手：\n'
        self.chat.configure(state='normal')
        self.chat.insert('end', prefix + text.strip() + '\n\n')
        self.chat.see('end')
        self.chat.configure(state='disabled')

    def clear_chat(self) -> None:
        self.chat.configure(state='normal')
        self.chat.delete('1.0', 'end')
        self.chat.configure(state='disabled')
        self.history.clear()

    # ------------------------------------------------------------------ run --
    def _out_dir(self) -> Path:
        text = self.var_outdir.get().strip()
        return Path(text) if text else ROOT / 'cases'

    def start(self) -> None:
        ntop_text = self.var_ntop.get().strip()
        if not ntop_text:
            messagebox.showerror('AutoSim', '请先选择 nTop 文件（任意文件名都可以）。', parent=self.root)
            return
        ntop = Path(ntop_text)
        ntop_params = Path(self.var_ntop_params.get().strip())
        fluent_params = Path(self.var_fluent_params.get().strip())
        out_dir = self._out_dir()
        case_id = self.var_case.get().strip() or app_params.sanitize_id(ntop.stem)
        case_dir = app_params.find_case(ROOT, case_id, out_dir)

        clear_first = False
        if case_dir.exists():
            choice = messagebox.askyesnocancel(
                '案例已存在',
                f'案例 {case_id} 已存在于输出目录：\n{case_dir}\n\n'
                '是：清空该案例并重新开始\n'
                '否：沿用已有案例（忽略此次选择的文件/参数表）\n'
                '取消：返回',
                parent=self.root,
            )
            if choice is None:
                return
            if choice:
                clear_first = True
            else:
                self._log(f'[AutoSim] 沿用已有案例 {case_id}（未重新生成参数表）')
                self._launch(case_dir)
                return

        if self._composing:
            messagebox.showinfo('AutoSim', '上一份参数表还在生成，请稍候。', parent=self.root)
            return
        self._composing = True
        self.btn_start.configure(state='disabled')
        self._log(f'[参数] 正在生成案例 {case_id} 的参数表（不阻塞界面）…')

        def work() -> None:
            try:
                if clear_first:
                    shutil.rmtree(case_dir)
                info = app_params.compose_case(
                    ROOT, ntop, ntop_params, fluent_params, case_id, out_dir=out_dir)
            except Exception as exc:  # noqa: BLE001 - reported on the UI thread
                self.queue.put(('compose_err', exc))
            else:
                self.queue.put(('compose_ok', info))

        threading.Thread(target=work, name='compose-case', daemon=True).start()

    def _compose_done(self, info: dict) -> None:
        self._composing = False
        try:
            self.btn_start.configure(state='normal')
        except tk.TclError:
            return
        self.var_case.set(info['case_id'])
        self._log(f'[参数] 案例 {info["case_id"]}：{info["params"]}')
        self._log(f'[参数] 输入：{info["input"]}')
        self._log(f'[参数] 输出：{info["case_dir"]}')
        for warn in info['warnings']:
            self._log(f'[参数] 警告：{warn}')
        self._launch(Path(info['case_dir']))

    def _compose_failed(self, exc: Exception) -> None:
        self._composing = False
        try:
            self.btn_start.configure(state='normal')
        except tk.TclError:
            return
        self._log(f'[参数] 失败：{exc}')
        if isinstance(exc, app_params.ComposeError):
            messagebox.showerror('参数表问题', str(exc), parent=self.root)
        elif isinstance(exc, OSError):
            messagebox.showerror('AutoSim', f'读写文件失败（可能被其它程序占用）：{exc}', parent=self.root)
        else:
            messagebox.showerror('AutoSim', f'生成参数表失败：{exc!r}', parent=self.root)

    def _launch(self, case_dir: Path) -> None:
        cmd = _run_cmd('--case', str(case_dir))
        try:
            key = self.runs.start(cmd, case_dir.name, case_dir)
        except RuntimeError as exc:
            messagebox.showinfo('AutoSim', str(exc), parent=self.root)
            return
        except OSError as exc:
            messagebox.showerror('AutoSim', f'无法启动 run.py：{exc}', parent=self.root)
            return
        self.selected_run = key
        self.current_case = case_dir.name
        self._refresh_runs()
        self._select_run(key)
        self._set_run_buttons()
        self._update_status()

    # ------------------------------------------------------- run management --
    def _on_run_event(self, event: dict) -> None:
        """Called from RunManager threads; marshal into the Tk polling queue."""
        self.queue.put(('evt', event))

    def _handle_event(self, event: dict) -> None:
        kind = event.get('type')
        if kind == 'log':
            text = event.get('line') or ''
            snaps = self.runs.snapshot()
            self._log(f'[{event.get("case_id")}] {text}' if len(snaps) > 1 else text)
            match = _STAGE_RE.match(text)
            if match:
                self.last_stage = match.group(1)
                if self.selected_run == event.get('run'):
                    self.current_case = event.get('case_id')
        elif kind in ('stage', 'status'):
            if self.selected_run == event.get('run'):
                self.current_case = event.get('case_id')
                self.last_stage = event.get('stage') or self.last_stage
            self._refresh_runs()
            self._set_run_buttons()
            self._update_status()
            if kind == 'status' and event.get('status') in ('done', 'failed', 'stopped'):
                self._run_finished(event)
        elif kind == 'mem':
            self.free_mb = event.get('free_mb')
            self._update_status()
        elif kind == 'notice':
            self._log('[AutoSim] ' + str(event.get('text') or ''))
            messagebox.showwarning('内存不足', str(event.get('text') or ''), parent=self.root)

    def _run_finished(self, event: dict) -> None:
        status = event.get('status')
        case_id = event.get('case_id')
        code = event.get('exit_code')
        self._log(f'[AutoSim] 案例 {case_id} 结束（{status}，exit {code}）')
        if status == 'failed':
            old = self.selected_run
            self.selected_run = event.get('run')
            self.current_case = case_id
            self.last_stage = event.get('stage') or ''
            self._auto_diagnose(int(code or -1))
            self.selected_run = old
            self._set_run_buttons()

    def _refresh_runs(self) -> None:
        snaps = self.runs.snapshot()
        ids = {str(run['key']) for run in snaps}
        for run in snaps:
            try:
                has_progress = self._progress_file(run.get('case_dir')) is not None
            except OSError:
                has_progress = False
            values = (run['case_id'], run['stage'] or '—',
                      run['status'], run['elapsed'],
                      '打开' if has_progress else '—')
            iid = str(run['key'])
            if self.runs_table.exists(iid):
                self.runs_table.item(iid, values=values)
            else:
                self.runs_table.insert('', 'end', iid=iid, values=values)
        for child in self.runs_table.get_children():
            if child not in ids:
                self.runs_table.delete(child)

    def _select_run(self, key: int) -> None:
        iid = str(key)
        if self.runs_table.exists(iid):
            self.runs_table.selection_set(iid)
            self.runs_table.see(iid)

    def _on_run_select(self, _event=None) -> None:
        selection = self.runs_table.selection()
        self.selected_run = int(selection[0]) if selection else None
        run = self._selected_run()
        if run is not None:
            self.current_case = run.case_id
            self.last_stage = run.stage or self.last_stage
        self._set_run_buttons()

    def _selected_run(self):
        return self.runs.get(self.selected_run) if self.selected_run is not None else None

    def _open_progress_selected(self, _event=None) -> None:
        """Toolbar button: open the progress window for the selected case."""
        self._open_progress(self._selected_run())

    def _progress_file(self, case_dir, fresh: bool = False) -> Path | None:
        """Newest progress.json under a case, or None when nTop never wrote one.

        The result is cached for a couple of seconds because the table refreshes
        several times per second; a row/toolbar click asks with ``fresh=True``.
        """
        base = Path(case_dir)
        key = str(base)
        now = time.monotonic()
        if not fresh:
            hit = self._progress_cache.get(key)
            if hit is not None and now - hit[0] < 2.0:
                return hit[1]
        path: Path | None = None
        if base.is_dir():
            progs = list(base.rglob('progress.json'))

            def mtime(p: Path) -> float:
                try:
                    return p.stat().st_mtime
                except OSError:  # file vanished between rglob and stat
                    return 0.0

            if progs:
                path = max(progs, key=mtime)
        self._progress_cache[key] = (now, path)
        return path

    def _open_progress(self, run) -> None:
        if run is None:
            return
        path = self._progress_file(run.case_dir, fresh=True)
        if path is None:
            messagebox.showinfo(
                'nTop 进度',
                f'案例 {run.case_id} 还没有进度文件。\n\n'
                f'当前阶段：{run.stage or "未开始"}\n'
                '进度窗口只在 nTop 计算阶段（build / ntop_run / export_bv）出现，'
                '等进度文件生成后再试。', parent=self.root)
            self._log(f'[进度] 案例 {run.case_id} 暂无进度文件'
                      f'（当前阶段：{run.stage or "未开始"}）。')
            return
        now = time.monotonic()
        key = (run.key, str(path))
        if now - self._progress_at.get(key, 0.0) < 1.5:  # double-click fires twice
            return
        self._progress_at[key] = now
        try:
            subprocess.Popen(_progress_cmd(str(path), run.case_id, run.stage or ''),
                             cwd=str(ROOT),
                             creationflags=app_runs.CREATE_NO_WINDOW)
        except OSError as exc:
            self._log(f'[进度] 打开进度窗口失败：{exc}')

    def _on_runs_click(self, event) -> None:
        row = self.runs_table.identify_row(event.y)
        if not row:
            return
        if self.runs_table.selection() != (row,):
            self.runs_table.selection_set(row)
        if self.runs_table.identify_column(event.x) == '#5':
            self._open_progress(self.runs.get(int(row)))

    def _on_runs_double(self, event) -> None:
        row = self.runs_table.identify_row(event.y)
        if row:
            self.runs_table.selection_set(row)
        self._open_progress_selected()

    def _on_runs_right(self, event) -> None:
        row = self.runs_table.identify_row(event.y)
        if not row:
            return
        self.runs_table.selection_set(row)
        run = self.runs.get(int(row))
        if run is None:
            return
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label='打开进度窗口',
                         command=lambda: self._open_progress(run))
        menu.add_command(label='打开案例目录',
                         command=lambda: self._open_dir(run.case_dir))
        menu.add_command(label='复制案例目录',
                         command=lambda: self._copy(str(run.case_dir)))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _selected_tail(self) -> list[str]:
        if self.selected_run is not None:
            return self.runs.log_tail(self.selected_run)
        snaps = self.runs.snapshot()
        return self.runs.log_tail(snaps[-1]['key']) if snaps else []

    def _set_run_buttons(self) -> None:
        run = self._selected_run()
        running = bool(run is not None and run.status == 'running')
        paused = bool(run is not None and run.status == 'paused')
        self.btn_pause.configure(state='normal' if running else 'disabled')
        self.btn_resume.configure(state='normal' if paused else 'disabled')
        # 停止也负责清理该案例已经跑完但仍在后台的窗口（nTop / Fluent / 进度窗）
        self.btn_stop.configure(state='normal' if run is not None else 'disabled')
        self.btn_stop_all.configure(state='normal' if self.runs.snapshot() else 'disabled')
        self.btn_progress.configure(state='normal' if run is not None else 'disabled')

    def _update_status(self) -> None:
        snaps = self.runs.snapshot()
        running = sum(1 for run in snaps if run['status'] == 'running')
        paused = sum(1 for run in snaps if run['status'] == 'paused')
        free = f' · 可用内存 {self.free_mb} MB' if self.free_mb is not None else ''
        self.var_status.set(f'运行中 {running} · 暂停 {paused}{free}')

    def pause_selected(self) -> None:
        if self.selected_run is not None:
            self.runs.pause(self.selected_run)
            self._set_run_buttons()

    def resume_selected(self) -> None:
        if self.selected_run is not None:
            self.runs.resume(self.selected_run)
            self._set_run_buttons()

    def stop_selected(self) -> None:
        run = self._selected_run()
        if run is None:
            return
        if not messagebox.askyesno(
                'AutoSim',
                f'停止案例 {run.case_id}？\n\n'
                '会终止它的整个进程树和后台窗口（nTop 审阅窗、Fluent、进度窗），'
                '只影响该方案。',
                parent=self.root):
            return
        self.runs.stop(run.key)
        self._refresh_runs()
        self._set_run_buttons()

    def stop_all(self) -> None:
        if not self.runs.snapshot():
            return
        if not messagebox.askyesno(
                'AutoSim',
                '停止全部方案？\n\n'
                '会终止每个方案的整个进程树和后台窗口（nTop 审阅窗、Fluent、进度窗）。',
                parent=self.root):
            return
        self.runs.stop_all()
        self._refresh_runs()
        self._set_run_buttons()

    def _drain(self) -> None:
        try:
            try:
                while True:
                    kind, payload = self.queue.get_nowait()
                    if kind == 'log':
                        self._log(payload)
                        match = _STAGE_RE.match(payload)
                        if match:
                            self.last_stage = match.group(1)
                    elif kind == 'evt':
                        self._handle_event(payload)
                    elif kind == 'chat':
                        self._append_chat('assistant', payload)
                    elif kind == 'compose_ok':
                        self._compose_done(payload)
                    elif kind == 'compose_err':
                        self._compose_failed(payload)
            except queue.Empty:
                pass
            if self.runs.active():
                self._refresh_runs()
                self._update_status()
        except Exception as exc:  # noqa: BLE001 - a bad tick must not kill the loop
            try:
                self._log(f'[AutoSim] 界面刷新出错（已忽略，下一轮继续）：{exc!r}')
            except tk.TclError:
                return
        finally:
            try:
                self.root.after(self.POLL_MS, self._drain)
            except tk.TclError:  # window already closed
                pass

    # ------------------------------------------------------------- shell ops --
    def _case_dir(self) -> Path | None:
        case_id = self.current_case or self.var_case.get().strip()
        if not case_id:
            return None
        return app_params.find_case(ROOT, case_id, self._out_dir())

    def _open_dir(self, path) -> None:
        target = Path(path)
        if not target.exists():
            messagebox.showinfo('AutoSim', f'目录不存在：{target}', parent=self.root)
            return
        os.startfile(str(target))  # type: ignore[attr-defined]

    def _copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def open_case_dir(self) -> None:
        path = self._case_dir()
        if path is None or not path.exists():
            messagebox.showinfo('AutoSim', '还没有案例目录。', parent=self.root)
            return
        os.startfile(str(path))  # type: ignore[attr-defined]

    def open_result_dir(self) -> None:
        path = self._case_dir()
        if path is None:
            return
        result = path / '06_result'
        target = result if result.exists() else path
        os.startfile(str(target))  # type: ignore[attr-defined]

    def open_out_dir(self) -> None:
        path = self._out_dir()
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    # ----------------------------------------------------------------- close --
    def _on_close(self) -> None:
        if self.runs.active():
            if not messagebox.askyesno('AutoSim', '还有方案在运行/暂停，退出会停止它们。确定退出？', parent=self.root):
                return
        try:
            # 关闭时对列表里所有方案（含已结束的）做一次后台清理，避免残留 nTop/Fluent 窗口。
            self.runs.close()
        except Exception:  # noqa: BLE001 - best effort on exit
            pass
        try:
            self.api.stop()
        except Exception:  # noqa: BLE001 - best effort on exit
            pass
        self.root.destroy()


def _reasoning_hint(provider: str | None) -> str:
    p = agent.preset(provider)
    if p['reasoning'] == 'effort':
        return '该服务商支持推理强度（通过 reasoning_effort 发送）。'
    if p['reasoning'] == 'budget':
        return '该服务商支持思考预算（通过 thinking.budget_tokens 发送）。'
    return '该服务商暂不支持显式思考强度（滑条只保存，不会改变请求）。'


def _open_config_file() -> None:
    path = agent.CONFIG_PATH
    if not path.is_file():
        try:
            agent.save_config(agent.load_config())
        except OSError:
            pass
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        messagebox.showinfo('AutoSim', f'配置文件：{path}')


def main() -> None:
    root = tk.Tk()
    AutoSimApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
