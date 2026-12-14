"""Workflow engine: declaration (workflows/*.yaml) -> ordered stages -> artifacts.

A stage is a function ``fn(ctx) -> dict`` registered in core.stages.REGISTRY.
The engine owns: run directory layout, state.json, stage logs, timeouts,
retries and the artifact digest used by the review gate.
"""
from __future__ import annotations

import hashlib
import json
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cfg

DIRS = ['00_input', '10_ntop', '20_mesh', '30_review', '50_fluent', '60_result']
# On-disk folder names.  ``en`` (default) keeps every sub folder ASCII so a case can
# be moved between machines and referenced from scripts; ``zh`` is kept for the
# original Chinese-labelled runs.
DIR_LABELS_EN = {
    '00_input': '01_params',
    '10_ntop': '02_ntop',
    '20_mesh': '03_mesh',
    '30_review': '04_review',
    '50_fluent': '05_fluent',
    '60_result': '06_result',
}
DIR_LABELS_ZH = {
    '00_input': '01_参数',
    '10_ntop': '02_ntop工程',
    '20_mesh': '03_网格',
    '30_review': '04_审阅',
    '50_fluent': '05_fluent',
    '60_result': '06_结果',
}
# Mutable on purpose: the engine flips it from params.ui.dir_labels at start-up.
DIR_LABELS = dict(DIR_LABELS_EN)
TERMINAL_OK = {'done', 'skipped'}


def set_dir_lang(lang) -> None:
    """Pick the on-disk sub folder language: ``en`` (default) or ``zh``."""
    global DIR_LABELS
    DIR_LABELS = dict(DIR_LABELS_ZH if str(lang or 'en').lower().startswith('zh')
                      else DIR_LABELS_EN)



def dir_label(name: str) -> str:
    """Map a symbolic stage dir (``10_ntop``) to its on-disk folder name."""
    return DIR_LABELS.get(str(name), str(name))


class PendingReview(Exception):
    """Raised by a review stage when no valid approval exists yet."""

    def __init__(self, kind: str, reason: str = ''):
        super().__init__(f'{kind}: {reason or "waiting for approval"}')
        self.kind = kind
        self.reason = reason


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


@dataclass
class Ctx:
    run_dir: Path
    params: dict
    wf: dict
    stage_id: str
    log_path: Path
    notes: list = field(default_factory=list)

    def path(self, *parts) -> Path:
        parts = tuple([dir_label(parts[0])] + list(parts[1:])) if parts else parts
        p = self.run_dir.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def log(self, msg: str, **kv):
        rec = {'ts': datetime.now().isoformat(timespec='seconds'), 'stage': self.stage_id,
               'msg': msg, **kv}
        with open(self.log_path, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')

    def note(self, msg: str):
        self.notes.append(msg)


class Engine:
    def __init__(self, workflow_path, params_path, run_dir):
        self.workflow_path = Path(workflow_path)
        self.params_path = Path(params_path)
        self.run_dir = Path(run_dir).resolve()
        self.wf = cfg.parse(self.workflow_path.read_text(encoding='utf-8'))
        # the params file decides the on-disk folder language before any path is built
        set_dir_lang((cfg.load_params(self.params_path).get('ui') or {}).get('dir_labels'))
        self.state_path = self.run_dir / dir_label('60_result') / 'state.json'
        self.state = self._load_state()

    # ---------- state ----------
    def _load_state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text(encoding='utf-8'))
        return {'workflow': self.wf.get('name'), 'created': datetime.now().isoformat(timespec='seconds'),
                'stages': {}}

    def _save_state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state['updated'] = datetime.now().isoformat(timespec='seconds')
        self.state_path.write_text(json.dumps(self.state, indent=2, ensure_ascii=False), encoding='utf-8')

    # ---------- run ----------
    def stages(self) -> list[dict]:
        return list(self.wf.get('stages') or [])

    def run(self, only=None, force=False):
        from . import stages as stage_mod

        for d in DIRS:
            (self.run_dir / dir_label(d)).mkdir(parents=True, exist_ok=True)
        params, errs, warns = cfg.validate(cfg.load_params(self.params_path))
        if errs:
            raise SystemExit('params invalid:\n  - ' + '\n  - '.join(errs))
        params['_warnings'] = warns
        (self.run_dir / dir_label('00_input') / 'resolved.json').write_text(
            json.dumps(params, indent=2, ensure_ascii=False), encoding='utf-8')

        results = {}
        for st in self.stages():
            sid = st['id']
            if only and sid not in only:
                continue
            prev = self.state['stages'].get(sid, {})
            if prev.get('status') == 'done' and not force and not only:
                results[sid] = prev
                continue
            needs = st.get('needs') or []
            missing = [n for n in needs if self.state['stages'].get(n, {}).get('status') not in TERMINAL_OK]
            if missing:
                results[sid] = {'status': 'blocked', 'error': f'missing upstream: {missing}'}
                self.state['stages'][sid] = results[sid]
                self._save_state()
                break

            fn = stage_mod.REGISTRY.get(st.get('uses'))
            if fn is None:
                raise SystemExit(f"unknown stage impl: {st.get('uses')}")
            ctx = Ctx(self.run_dir, params, self.wf, sid,
                      self.run_dir / dir_label('60_result') / 'events.jsonl')
            t0 = time.time()
            ctx.log('stage start', uses=st.get('uses'))
            print(f'[{sid}] start', flush=True)
            try:
                outs = fn(ctx, st) or {}
                status = 'done'
            except PendingReview as exc:
                outs, status = {'review': exc.kind, 'reason': exc.reason}, 'pending'
            except Exception as exc:  # noqa: BLE001 - stage boundary
                traceback.print_exc()
                outs, status = {'error': str(exc)}, 'failed'
            rec = {'status': status, 'seconds': round(time.time() - t0, 1),
                   'outputs': outs, 'notes': ctx.notes}
            self.state['stages'][sid] = rec
            self._save_state()
            ctx.log('stage end', status=status, seconds=rec['seconds'])
            results[sid] = rec
            print(f'[{sid}] {status} ({rec["seconds"]}s)', flush=True)
            if status in ('failed', 'pending'):
                break
        return results
