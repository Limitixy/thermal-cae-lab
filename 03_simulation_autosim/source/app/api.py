"""Small local REST API so other AI tools / scripts can drive AutoSim.

Run it from the AutoSim window ("对外接口" button) or headless::

    python -m app.api --port 8765

Endpoints (all JSON, ``127.0.0.1`` only; several runs may be active at once):

    GET  /health              -> {ok, name, version}
    GET  /status[?run=N]      -> aggregate status (or one run when ``run`` given)
    GET  /runs                -> {runs: [{key, case_id, status, stage, ...}], free_mb}
    GET  /log[?run=N&tail=200]-> {lines: [...]}  (default: newest run)
    POST /run                 -> body: {ntop, ntop_params?, fluent_params?,
                                         case_id?, out_dir?, reuse?}
                                 -> {run, case_id, case_dir, warnings}
    POST /pause[?run=N]       -> {paused: bool}   (only that run)
    POST /resume[?run=N]      -> {resumed: bool}
    POST /stop[?run=N]        -> {stopped: n}     (no run -> stop all)
    POST /chat                -> body: {message?, messages?, run?} -> {reply}

Optional auth: set an ``api_token`` in the window / config; callers then send
``X-AutoSim-Token: <token>`` or ``?token=<token>``.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

def _app_root() -> Path:
    """Repo root in source mode; the EXE folder when frozen."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _app_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import agent, params as app_params, runs as app_runs  # noqa: E402

VERSION = '1.1'


def _python_exe() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower().startswith('pythonw'):
        cand = exe.with_name('python.exe')
        if cand.is_file():
            return cand
    return exe


PYTHON = _python_exe()
FROZEN = bool(getattr(sys, 'frozen', False))


def _run_cmd(root: Path, case_dir: Path) -> list[str]:
    """Pipeline command: same EXE with ``--cli`` when frozen, else run.py."""
    if FROZEN:
        return [sys.executable, '--cli', '--case', str(case_dir)]
    return [str(PYTHON), str(Path(root) / 'run.py'), '--case', str(case_dir)]


def _memory_policy() -> tuple[bool, int]:
    cfg = agent.load_config()
    return (bool(cfg.get('pause_on_low_mem', True)),
            int(cfg.get('mem_min_free_mb') or 1024))


class Manager:
    """Multi-run API facade over :class:`app.runs.RunManager`."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root or ROOT)
        pause, min_mb = _memory_policy()
        self.mgr = app_runs.RunManager(on_event=None, mem_min_free_mb=min_mb,
                                       pause_on_low_mem=pause)

    def refresh_policy(self) -> None:
        pause, min_mb = _memory_policy()
        self.mgr.set_policy(pause, min_mb)

    def _run_or_error(self, run_key):
        try:
            run = self.mgr.get(int(run_key))
        except (TypeError, ValueError):
            run = None
        if run is None:
            raise ValueError(f'run {run_key} not found')
        return run

    # -- introspection ---------------------------------------------------
    def snapshot(self, run_key=None, tail: int = 60) -> dict:
        self.refresh_policy()
        runs = self.mgr.snapshot()
        free = app_runs.available_memory_mb()
        if run_key is not None:
            run = self._run_or_error(run_key)
            data = run.snapshot()
            data.update({
                'running': run.status == 'running',
                'paused': run.status == 'paused',
                'free_mb': free,
                'log_tail': self.mgr.log_tail(run.key, tail),
            })
            return data
        return {
            'running': any(r['status'] == 'running' for r in runs),
            'paused': any(r['status'] == 'paused' for r in runs),
            'running_count': sum(1 for r in runs if r['status'] == 'running'),
            'paused_count': sum(1 for r in runs if r['status'] == 'paused'),
            'free_mb': free,
            'runs': runs,
        }

    def log_lines(self, run_key=None, tail: int = 200) -> list[str]:
        runs = self.mgr.snapshot()
        if run_key is not None:
            key = self._run_or_error(run_key).key
        elif runs:
            key = runs[-1]['key']
        else:
            return []
        return self.mgr.log_tail(key, tail)

    # -- actions ---------------------------------------------------------
    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError('body must be a JSON object')
        ntop = payload.get('ntop') or payload.get('notebook')
        if not ntop:
            raise ValueError('"ntop" (path to the .ntop notebook) is required')
        ntop = Path(ntop)
        ntop_params = Path(payload.get('ntop_params')
                           or self.root / 'params.ntop.template.yaml')
        fluent_params = Path(payload.get('fluent_params')
                             or self.root / 'params.fluent.template.yaml')
        out_dir = payload.get('out_dir') or None
        case_id = payload.get('case_id') or None
        reuse = bool(payload.get('reuse'))

        if reuse and case_id:
            case_dir = app_params.find_case(self.root, case_id, out_dir)
            if not (case_dir / 'case.yaml').is_file():
                raise ValueError(f'case.yaml not found in {case_dir}')
            info = {'case_id': case_id, 'case_dir': case_dir, 'warnings': []}
        else:
            info = app_params.compose_case(
                self.root, ntop, ntop_params, fluent_params,
                case_id=case_id, out_dir=out_dir)

        case_dir = Path(info['case_dir'])
        key = self.mgr.start(_run_cmd(self.root, case_dir), info['case_id'], case_dir)
        return {'run': key, 'case_id': info['case_id'],
                'case_dir': str(case_dir), 'warnings': info.get('warnings') or []}

    def stop(self, run_key=None) -> dict:
        if run_key is not None:
            run = self._run_or_error(run_key)
            return {'stopped': 1 if self.mgr.stop(run.key) else 0, 'run': run.key}
        count = 0
        for run in self.mgr.snapshot():
            if run['status'] in ('running', 'paused'):
                count += 1 if self.mgr.stop(run['key']) else 0
        return {'stopped': count}

    def pause(self, run_key) -> dict:
        run = self._run_or_error(run_key)
        return {'run': run.key, 'paused': self.mgr.pause(run.key)}

    def resume(self, run_key) -> dict:
        run = self._run_or_error(run_key)
        return {'run': run.key, 'resumed': self.mgr.resume(run.key)}

    def chat(self, payload: dict) -> str:
        if not isinstance(payload, dict):
            raise ValueError('body must be a JSON object')
        cfg = agent.load_config()
        if not agent.is_ready(cfg):
            raise RuntimeError('AI is not configured (API 设置 in the window)')
        run_key = payload.get('run')
        status = self.snapshot(run_key, tail=120)
        runs = self.mgr.snapshot()
        summary = '; '.join(f'#{r["key"]} {r["case_id"]} {r["status"]} '
                            f'stage={r["stage"] or "-"}' for r in runs) or '（无运行记录）'
        tail = status.get('log_tail') or self.log_lines(run_key)
        messages = [
            {'role': 'system', 'content': agent.SYSTEM_PROMPT},
            {'role': 'user', 'content':
             f'（AutoSim 运行状态）runs: {summary}\n'
             f'free_mb={status.get("free_mb")}\n'
             f'日志末尾：\n```\n' + '\n'.join(tail[-80:]) + '\n```'},
        ]
        if isinstance(payload.get('messages'), list):
            for m in payload['messages']:
                if isinstance(m, dict) and m.get('role') in ('user', 'assistant'):
                    messages.append({'role': m['role'],
                                     'content': str(m.get('content') or '')})
        if payload.get('message'):
            messages.append({'role': 'user', 'content': str(payload['message'])})
        if len(messages) <= 2:
            raise ValueError('"message" (or a "messages" list) is required')
        return agent.chat(messages, cfg)


def _make_handler(manager: Manager, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'AutoSim/' + VERSION

        # -- helpers --
        def _json(self, code: int, data: dict) -> None:
            body = json.dumps(data, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-AutoSim-Token')
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self) -> bool:
            if not token:
                return True
            if self.headers.get('X-AutoSim-Token') == token:
                return True
            if self._query('token') == token:
                return True
            self._json(401, {'ok': False, 'error': 'missing or invalid token'})
            return False

        def _query(self, name: str, default=None):
            qs = (self.path.split('?', 1) + [''])[1]
            for part in qs.split('&'):
                if '=' in part:
                    key, value = part.split('=', 1)
                    if key == name:
                        return value
            return default

        def _query_int(self, name: str, default=None):
            value = self._query(name)
            if value is None or value == '':
                return default
            try:
                return int(value)
            except ValueError as exc:
                raise ValueError(f'query "{name}" must be an integer') from exc

        def _body(self) -> dict:
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0:
                return {}
            raw = self.rfile.read(n).decode('utf-8', errors='replace')
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise ValueError(f'invalid JSON: {exc}') from exc
            return data if isinstance(data, dict) else {}

        def _path(self) -> str:
            return self.path.split('?', 1)[0].rstrip('/') or '/'

        def _run_key(self, body: dict | None = None):
            value = self._query('run')
            if value in (None, '') and isinstance(body, dict):
                value = body.get('run')
            return None if value in (None, '') else value

        # -- methods --
        def do_OPTIONS(self) -> None:  # CORS preflight
            self.send_response(204)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-AutoSim-Token')
            self.end_headers()

        def do_GET(self) -> None:
            if not self._authorised():
                return
            path = self._path()
            try:
                if path in ('/', '/health'):
                    self._json(200, {'ok': True, 'name': 'AutoSim', 'version': VERSION,
                                     'endpoints': ['/status', '/runs', '/log',
                                                   '/run', '/pause', '/resume',
                                                   '/stop', '/chat']})
                elif path == '/status':
                    self._json(200, {'ok': True, **manager.snapshot(
                        self._run_key(), tail=self._query_int('tail', 60))})
                elif path == '/runs':
                    data = manager.snapshot()
                    self._json(200, {'ok': True, 'runs': data['runs'],
                                     'running_count': data['running_count'],
                                     'paused_count': data['paused_count'],
                                     'free_mb': data['free_mb'],
                                     'mem_min_free_mb': manager.mgr.mem_min_free_mb})
                elif path == '/log':
                    self._json(200, {'ok': True, 'lines': manager.log_lines(
                        self._run_key(), self._query_int('tail', 200))})
                else:
                    self._json(404, {'ok': False, 'error': 'unknown path ' + path})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {'ok': False, 'error': str(exc)})
            except Exception as exc:  # noqa: BLE001 - keep the API alive
                self._json(500, {'ok': False, 'error': str(exc)})

        def do_POST(self) -> None:
            if not self._authorised():
                return
            path = self._path()
            try:
                body = self._body()
                if path == '/run':
                    self._json(200, {'ok': True, **manager.run(body)})
                elif path == '/pause':
                    key = self._run_key(body)
                    if key is None:
                        raise ValueError('"run" is required (select one run; there is no pause-all)')
                    self._json(200, {'ok': True, **manager.pause(key)})
                elif path == '/resume':
                    key = self._run_key(body)
                    if key is None:
                        raise ValueError('"run" is required')
                    self._json(200, {'ok': True, **manager.resume(key)})
                elif path == '/stop':
                    self._json(200, {'ok': True, **manager.stop(self._run_key(body))})
                elif path == '/chat':
                    self._json(200, {'ok': True, 'reply': manager.chat(body)})
                else:
                    self._json(404, {'ok': False, 'error': 'unknown path ' + path})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {'ok': False, 'error': str(exc)})
            except Exception as exc:  # noqa: BLE001 - keep the API alive
                self._json(500, {'ok': False, 'error': str(exc)})

        def log_message(self, fmt: str, *args) -> None:  # quiet
            return

    return Handler


class ApiServer:
    """Start/stop the local REST API from the window."""

    def __init__(self, root: Path | None = None):
        self.manager = Manager(root)
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port: int = 0
        self.token: str = ''

    def start(self, port: int = 8765, token: str = '') -> str:
        if self.httpd is not None:
            return self.url()
        self.port = int(port)
        self.token = token or ''
        handler = _make_handler(self.manager, self.token)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', self.port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self.url()

    def stop(self) -> None:
        if self.httpd is None:
            return
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        finally:
            self.httpd = None
            self.thread = None

    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    @property
    def running(self) -> bool:
        return self.httpd is not None


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description='AutoSim local REST API')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--token', default='')
    ap.add_argument('--root', default=str(ROOT))
    args = ap.parse_args(argv)
    srv = ApiServer(Path(args.root))
    url = srv.start(args.port, args.token)
    print(f'AutoSim API listening on {url}  (Ctrl+C to stop)')
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        srv.stop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
