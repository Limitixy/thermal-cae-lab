"""Stage implementations.  A stage gets (ctx, stage_decl) and returns artifacts.

Nothing here knows about the CLI or the GUI; the engine only sees dicts.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import ntopio, ntopsplice, paths
from .engine import PendingReview, sha256

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
LOAD_OK_MARK = 'Output of function not set'
# The GUI starts run.py without a console; without this flag every ntopcl/ntop
# child (and the progress window's interpreter) would pop up a black console.
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def ntopcl_exe() -> str:
    """Resolved late so a missing nTop gives a useful error, not an import error."""
    return str(paths.ntopcl())


def resolve_path(ctx, value) -> Path:
    """Relative notebook paths are resolved against the case directory."""
    q = Path(str(value))
    return q if q.is_absolute() else (ctx.run_dir / q).resolve()


def export_dir_of(ctx) -> Path:
    """Where the two .msh files land.

    ``export.dir: auto`` (the default) keeps them inside the case directory so a case
    is one self-contained folder:  cases/v1/03_mesh/fluid.msh.  nTop needs an absolute
    path and an existing directory, hence the mkdir.
    """
    raw = (ctx.params.get('export') or {}).get('dir') or 'auto'
    if str(raw).strip().lower() in ('auto', 'case', 'relative'):
        p = ctx.path('20_mesh')
    else:
        p = Path(str(raw))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _run(cmd, cwd=None, timeout=None, log_path=None):
    t0 = time.time()
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                       encoding='utf-8', errors='replace', creationflags=_NO_WINDOW)
    if log_path:
        Path(log_path).write_text((p.stdout or '') + (p.stderr or ''), encoding='utf-8')
    return p.returncode, (p.stdout or '') + (p.stderr or ''), round(time.time() - t0, 1)


_STEP = re.compile(r'\[I\]: (?P<name>.+?) (?P<kind>start|complete)(?: (?P<ms>\d+)ms)?')


def _progress_win_cmd(progress, case: str, stage: str) -> list[str]:
    """Command that opens the nTop progress window (source *and* frozen build).

    In the packaged EXE ``sys.executable`` is AutoSim.exe, which accepts
    ``--progress`` via ``app/main.py``; in source mode the tiny launcher script
    runs on the same interpreter.
    """
    args = [str(progress), '--case', case, '--stage', stage]
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--progress', *args]
    return [sys.executable, str(TOOLS / 'progress_win.py'), *args]


def _run_stream(cmd, cwd=None, timeout=None, progress=None, window=True,
                total_steps=14, logfile=None, case='', stage=''):
    """Run ntopcl, tee its output and keep ``progress.json`` up to date.

    ntopcl buffers stdout when it is a pipe, so step lines can lag by minutes on a
    long mesh. ``--logfile`` is flushed line by line, so the progress window tails
    that file when we ask for one.
    """
    import threading
    from . import progress as prog

    def write_progress(detail, idx, done=False, el=None):
        if not progress:
            return
        prog.write(Path(progress), detail=detail, index=idx, total=total_steps,
                   pct=100.0 if done else min(99.0, 100.0 * idx / max(total_steps, 1)),
                   elapsed=int(el if el is not None else time.time() - t0), done=done,
                   case=case, stage=stage)

    t0 = time.time()
    popen_kw = dict(cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding='utf-8', errors='replace', bufsize=1,
                    creationflags=_NO_WINDOW)
    if logfile:
        Path(logfile).parent.mkdir(parents=True, exist_ok=True)
        Path(logfile).write_text('', encoding='utf-8')
        cmd = list(cmd) + [f'--logfile={Path(logfile).as_posix()}']
        popen_kw.pop('bufsize')
    proc = subprocess.Popen(cmd, **popen_kw)
    # Reset progress before the window attaches: otherwise a re-opened window can
    # see the previous stage's done=true and close itself immediately.
    if progress:
        write_progress('启动', 0)
    win = None
    if progress and window:
        try:
            win = subprocess.Popen(_progress_win_cmd(progress, case, stage),
                                   cwd=str(TOOLS.parent), creationflags=_NO_WINDOW)
        except Exception:
            win = None
    lines: list[str] = []
    state = {'idx': 0, 'detail': '启动', 'written': 0.0}

    def pump_stdout():
        for ln in proc.stdout:  # type: ignore[union-attr]
            lines.append(ln)

    def tail_logfile():
        """Follow the ntopcl log and turn it into progress updates.

        ntopcl logs one ``<node> complete`` line per evaluation step but no
        ``start`` line, so completed steps drive the counter.  The file is
        flushed per line, unlike stdout, which is block buffered under a pipe.
        """
        pos, buf = 0, ''
        while not stop.is_set():
            chunk = ''
            try:
                with open(logfile, 'r', encoding='utf-8', errors='replace') as fh:
                    fh.seek(pos)
                    chunk = fh.read()
                    pos = fh.tell()
            except OSError:
                chunk = ''
            if chunk:
                buf += chunk
                *done_lines, buf = buf.split('\n')
                for ln in done_lines:
                    m = _STEP.search(ln)
                    if not m:
                        continue
                    if m.group('kind') == 'complete':
                        state['idx'] += 1
                    state['detail'] = f"{m.group('name')} {m.group('kind')}"
                    write_progress(state['detail'], state['idx'])
                    state['written'] = time.time()
            now = time.time()
            if now - state['written'] >= 2.0:      # keep the elapsed clock alive
                write_progress(state['detail'], state['idx'])
                state['written'] = now
                time.sleep(0.5)
            elif not chunk:
                time.sleep(0.3)

    stop = threading.Event()
    threads = []
    if logfile:
        threads = [threading.Thread(target=pump_stdout, daemon=True),
                   threading.Thread(target=tail_logfile, daemon=True)]
        for t in threads:
            t.start()
    try:
        if threads:
            code = proc.wait(timeout=timeout)
        else:
            for ln in proc.stdout:  # type: ignore[union-attr]
                lines.append(ln)
                m = _STEP.search(ln)
                if m:
                    if m.group('kind') == 'start':
                        state['idx'] += 1
                    write_progress(f"{m.group('name')} {m.group('kind')}", state['idx'])
                elif progress and lines and len(lines) % 5 == 0:
                    write_progress(lines[-1].strip()[:120], state['idx'])
            code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        code = -9
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=2)
        el = round(time.time() - t0, 1)
        write_progress('完成' if code == 0 else '失败', state['idx'], done=True, el=el)
        time.sleep(1.2)
        if win:
            try:
                win.terminate()
            except Exception:
                pass
    return code, ''.join(lines), el


# ---------------------------------------------------------------- intake
def intake(ctx, st):
    p = ctx.params
    raw = (p.get('input') or {}).get('template')
    if not raw:
        raise SystemExit('input.template is required (path to the bodies-only notebook)')
    template = resolve_path(ctx, raw)
    if not template.exists():
        raise FileNotFoundError(f'template notebook not found: {template}')
    resolved = ctx.path('00_input', 'resolved.json')
    resolved.write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding='utf-8')
    for w in (p.get('_warnings') or []):
        ctx.note(w)
    ctx.log('template ok', template=str(template), sha256=sha256(template))
    return {'template': str(template), 'template_sha256': sha256(template),
            'mesh': p['mesh']}


# ---------------------------------------------------------------- build
def mesh_params(p):
    """Millimetre mesh settings for the spliced chain."""
    m = p['mesh']
    size = float(m['size_mm'])
    growth = float(m.get('growth') or 1.5)
    out = {
        'tolerance_mm': float(m.get('tolerance_mm') or size),
        'min_mm': float(m.get('min_mm') or size * 0.2),
        'edge_length_mm': size,
        'growth': growth,
        'min_edge_mm': float(m.get('min_edge_mm') or m.get('min_mm') or size * 0.2),
        # Remesh Surface and Volume Mesh can be tuned independently of the
        # surface triangulation; both fall back to edge_length/growth.
        'remesh_edge_mm': float(m.get('remesh_edge_mm') or size),
        'remesh_growth': float(m.get('remesh_growth') or growth),
        'volume_edge_mm': float(m.get('volume_edge_mm') or size),
        'volume_growth': float(m.get('volume_growth') or growth),
    }
    # per-body overrides: mesh.solid / mesh.fluid replace the global numbers
    for role in ('fluid', 'solid'):
        sub = m.get(role)
        if isinstance(sub, dict):
            out[role] = dict(sub)
    return out


def mesh_names(p) -> dict:
    """Export file names derived from the input notebook.

    ``input/geom.ntop`` -> ``geom-fluidmesh.msh`` / ``geom-solidmesh.msh``.
    """
    stem = Path(str((p.get('input') or {}).get('template') or 'geom')).stem or 'geom'
    return {'fluid': f'{stem}-fluidmesh.msh', 'solid': f'{stem}-solidmesh.msh'}


def role_meshes(ctx) -> dict:
    """Map role -> exported ``.msh`` path.

    Uses the names recorded by ``build`` (``10_ntop/build.json``), then the role
    map in ``20_mesh/mesh_report.json``, then the derived names and finally the
    legacy ``fluid.msh`` / ``solid.msh``.
    """
    export_dir = export_dir_of(ctx)
    found = {}
    b = ctx.path('10_ntop', 'build.json')
    if b.exists():
        try:
            info = json.loads(b.read_text(encoding='utf-8'))
        except Exception:
            info = {}
        for e in info.get('exports') or []:
            name = e.get('name')
            role = str(e.get('role') or '').lower()
            if name and role in ('fluid', 'solid') and (export_dir / name).exists():
                found.setdefault(role, export_dir / name)
    rep_path = ctx.path('20_mesh', 'mesh_report.json')
    if rep_path.exists():
        try:
            roles = (json.loads(rep_path.read_text(encoding='utf-8')) or {}).get('roles') or {}
        except Exception:
            roles = {}
        for role, name in roles.items():
            if role in ('fluid', 'solid') and role not in found and name \
                    and (export_dir / name).exists():
                found[role] = export_dir / name
    for role, name in mesh_names(ctx.params).items():
        if role not in found and (export_dir / name).exists():
            found[role] = export_dir / name
    for role, name in (('fluid', 'fluid.msh'), ('solid', 'solid.msh')):
        if role not in found and (export_dir / name).exists():
            found[role] = export_dir / name
    return found


def notebook_stem(ctx) -> str:
    """Input-notebook basename without extension; all nTop artefacts use it.

    ``input/m3.ntop`` -> ``m3.ntop`` (build), ``m3_out356.ntop`` (ntop_run),
    ``m3_export.ntop`` (export_bv) in ``10_ntop``.
    """
    src = str((ctx.params.get('input') or {}).get('template') or '')
    return Path(src).stem or 'case'


def _case_name(ctx) -> str:
    return str((ctx.params or {}).get('case_id') or Path(str(ctx.run_dir)).name)


def build(ctx, st):
    p = ctx.params
    template = resolve_path(ctx, p['input']['template'])
    chain = p['input'].get('chain_template')
    chain = resolve_path(ctx, chain) if chain else None
    out = ctx.path('10_ntop', f'{notebook_stem(ctx)}.ntop')
    exdir = export_dir_of(ctx)
    # Input notebooks are always bodies-only: the geometry lives in the notebook
    # itself, the mesh/export chain is grafted in from the chain template.
    if not chain:
        raise SystemExit(
            'input.chain_template is required: the input notebook is bodies-only '
            '(no lattice/mesh/export chain), so the chain template is spliced in')
    bodies = p['export'].get('bodies') or {}
    ctx.log('splicing bodies-only notebook', template=str(template), chain=str(chain))
    inames = mesh_names(p)
    info = ntopsplice.splice(
        template, chain, out, mesh=mesh_params(p),
        export_dir=str(exdir),
        fluid_body=bodies.get('fluid'), solid_body=bodies.get('solid'),
        export_names=inames)
    ctx.log('splice ok', nodes=info.get('nodes'), imported=len(info.get('imported_nodes') or []),
            bindings=[(b['role'], b['target_body']) for b in info.get('bindings') or []])
    ctx.log('export names', fluid=inames['fluid'], solid=inames['solid'])
    # CFD boundary blocks are the operator's job: the gate opens on a notebook that
    # has the geometry + mesh chain only, and the boundaries he creates in the GUI are
    # wired into the export lists after approval (export_bv).  Opting in with
    # export.inject_boundaries=true grafts the template's boxes instead.
    if chain and p['export'].get('inject_boundaries', False):
        tmp = ctx.path('10_ntop', f'{notebook_stem(ctx)}_bv.ntop')
        bv = ntopsplice.add_boundary_chain(out, chain, tmp)
        tmp.replace(out)
        info['boundaries'] = bv.get('boundaries')
        info['boundary_groups'] = bv.get('boundary_groups')
        info['unassigned_boundaries'] = bv.get('unassigned_boundaries')
        info['boundary_nodes'] = len(bv.get('imported_nodes') or [])
        info['eval_nodes'] = ntopsplice.eval_node_count(ntopio.Notebook.load(out).fn())
        ctx.log('boundary blocks', added=info['boundary_nodes'],
                groups=[(g['name'], [b['name'] for b in g['boundaries']])
                        for g in info['boundary_groups'] or []],
                unassigned=[b['name'] for b in info['unassigned_boundaries'] or []])
    else:
        info['boundary_nodes'] = 0        # boundaries come from the review session
        info['boundaries'] = []
        info['boundary_groups'] = []
    ctx.path('10_ntop', 'build.json').write_text(
        json.dumps(info, indent=2, ensure_ascii=False), encoding='utf-8')
    code, text, secs = _run([ntopcl_exe(), str(out), '-t', '-o', str(ctx.path('10_ntop', 'template.json'))],
                            timeout=600)
    loaded = LOAD_OK_MARK in text
    ctx.log('load check', exit=code, loaded=loaded, seconds=secs)
    if not loaded:
        raise RuntimeError(f'notebook failed to load: {text.strip()[-400:]}')
    return {'notebook': str(out), 'sha256': sha256(out), 'nodes': info.get('nodes'),
            'bytes': info.get('bytes'), 'spliced': True,
            'exports': info.get('exports')}


# ---------------------------------------------------------------- ntop run
def ntop_run(ctx, st):
    p = ctx.params
    stem = notebook_stem(ctx)
    nb = ctx.path('10_ntop', f'{stem}.ntop')
    export_dir = export_dir_of(ctx)   # nTop does not create it: 'Invalid path'
    nodes = (p.get('export', {}).get('output_nodes')
             or st.get('with', {}).get('output_nodes')
             or [int(p['export']['output_node'])])
    threads = str(st.get('with', {}).get('threads') or 8)
    build_info = {}
    b = ctx.path('10_ntop', 'build.json')
    if b.exists():
        build_info = json.loads(b.read_text(encoding='utf-8'))
    expected = {str(e['name']) for e in build_info.get('exports') or []}
    total_steps = int(build_info.get('eval_nodes') or 14)
    results = []
    for node in nodes:
        variant = ctx.path('10_ntop', f'{stem}_out{node}.ntop')
        ntopio.set_output(nb, variant, node)
        log = ctx.path('10_ntop', f'{stem}_out{node}.log')
        # -s caches the computed results inside the notebook copy, so the review
        # step can open that notebook in the nTop GUI without re-meshing it.
        extra = ['-s'] if p['run'].get('save_notebook', True) else []
        code, text, secs = _run_stream(
            [ntopcl_exe(), str(variant), '-v', '2', '-m', threads] + extra + [
             '-o', str(ctx.path('10_ntop', f'{stem}_out{node}.json'))],
            cwd=str(variant.parent), timeout=int(p['run'].get('timeout_s', 7200)),
            progress=ctx.path('10_ntop', 'progress.json'),
            window=bool((p.get('ui') or {}).get('progress_window', True)),
            logfile=ctx.path('10_ntop', f'{stem}_out{node}.stream.log'),
            total_steps=total_steps, case=_case_name(ctx), stage='ntop_run')
        Path(log).write_text(text, encoding='utf-8')
        errs = [ln for ln in text.splitlines() if '[E]' in ln]
        results.append({'node': node, 'exit': code, 'seconds': secs,
                        'errors': errs[:5], 'log': str(log),
                        'completed': text.count('complete')})
        ctx.log('ntop run', node=node, exit=code, seconds=secs, errors=len(errs))
        if code != 0 and not errs:
            raise RuntimeError(f'ntopcl failed on node {node} (exit {code})')
        # one evaluation already walks every export branch wired into the root
        meshes = {x.name for x in export_dir.glob('*.msh')}
        if expected and expected <= meshes:
            ctx.log('all meshes exported, skipping remaining output nodes',
                    exported=sorted(meshes))
            break
    meshes = sorted(str(x.name) for x in export_dir.glob('*.msh')) if export_dir.exists() else []
    ctx.log('meshes', found=meshes)
    # Remember which notebook was actually evaluated (with its -s cache): the review
    # step opens exactly this file, and export_bv reuses the meshes when it is
    # byte-identical (i.e. the operator did not edit the boundary boxes).
    last = ctx.path('10_ntop', f"{stem}_out{results[-1]['node']}.ntop") if results else nb
    ctx.path('10_ntop', 'ntop_run.json').write_text(json.dumps({
        'notebook': str(last), 'sha256': sha256(last) if last.exists() else None,
        'eval_nodes': total_steps,
        'exit': results[-1]['exit'] if results else None,
        'meshes': {m: {'bytes': (export_dir / m).stat().st_size} for m in meshes},
    }, indent=2, ensure_ascii=False), encoding='utf-8')
    if not meshes:
        raise RuntimeError(f'no .msh exported to {export_dir}; check export node + path literal')
    missing = sorted(expected - set(meshes))
    if missing:
        raise RuntimeError(f'exports missing after ntop run: {missing} (have {meshes})')
    return {'runs': results, 'export_dir': str(export_dir), 'meshes': meshes}


def _retarget_output(src: Path, dst: Path, node_id: int):
    """Rewrite json/fn so the notebook declares node_id as its output (forces eval)."""
    ntopio.set_output(src, dst, int(node_id))


# ---------------------------------------------------------------- screen
# VKI/Fluent .msh header carries the totals in zone 0:
#   (12 (0 1 3c4115 0))  cells   (13 (0 1 819475 0)) faces   (10 (0 1 e5e8b 0 3)) nodes
# all indices are HEXADECIMAL, so the numbers must be read with base 16.
HDR = re.compile(r'\((12|13|10) \(0 1 ([0-9a-f]+) ')
# zone records repeat the header line with the zone id (0 = totals, 1 = interior,
# 2.. = boundary zones for faces; 1.. = cell zones for cells)
ZONE = re.compile(r'\((12|13|10) \((\d+) (\d+) ([0-9a-f]+)')
KIND_NAME = {'12': 'cells', '13': 'faces', '10': 'nodes'}
# nTop closes the file with a zone table:  (45 (6 velocity-inlet inlet)())
ZONE_TABLE = re.compile(r'^\(45 \((\d+) ([a-z][a-z-]*) (.+?)\)\(\)\)', re.M)


def _zone_table(path: Path) -> list[dict]:
    """Read the trailing ``(0 "Zones:")`` table: ids, Fluent types and zone names."""
    size = path.stat().st_size
    with open(path, 'rb') as fh:
        fh.seek(max(0, size - 65536))
        tail = fh.read().decode('latin-1')
    cut = tail.rfind('(0 "Zones:")')
    if cut < 0:
        return []
    return [{'id': int(zid), 'type': ztype, 'name': name.strip()}
            for zid, ztype, name in ZONE_TABLE.findall(tail[cut:])]


def _parse_msh(path: Path) -> dict:
    with open(path, 'rb') as fh:
        head = fh.read(65536).decode('latin-1')
    totals, zones = {}, {}
    for kind, zid, _ztype, val in ZONE.findall(head):
        zid, count = int(zid), int(val, 16)
        if zid == 0:
            totals.setdefault(kind, count)
            continue
        # A zone may repeat the header once per element type: keep the largest count
        slot = zones.setdefault(KIND_NAME[kind], {})
        slot[zid] = max(slot.get(zid, 0), count)
    table = _zone_table(path)
    boundary = [z for z in table if z['type'] not in ('fluid', 'solid', 'interior')]
    out = {
        'bytes': path.stat().st_size,
        'cell_count': totals.get('12', 0),
        'face_count': totals.get('13', 0),
        'node_count': totals.get('10', 0),
        'format': 'vki-hex',
        'zones': {k: [{'id': i, 'count': c} for i, c in sorted(v.items())]
                  for k, v in zones.items()},
        'cell_zones': len([z for z in table if z['type'] in ('fluid', 'solid')]) or 1,
        'face_zones': len([z for z in table if z['type'] != 'interior']),
        'boundary_zones': len(boundary),
        'zone_table': table,
        'boundary_names': [z['name'] for z in boundary],
        'boundary_types': {z['name']: z['type'] for z in boundary},
    }
    return out


def screen(ctx, st):
    paths = role_meshes(ctx)
    report = {'files': {}, 'roles': {}}
    for role in ('fluid', 'solid'):
        f = paths.get(role)
        if f is not None and f.exists():
            report['files'][f.name] = _parse_msh(f)
            report['roles'][role] = f.name
    if not report['files']:
        raise RuntimeError('no mesh files to screen')
    fluid_name = report['roles'].get('fluid', '')
    fluid = report['files'].get(fluid_name, {})
    cells = fluid.get('cell_count', 0)
    islands = {'checked': True, 'cell_zones': 1,
               'policy': ctx.params.get('screening', {}).get('policy', 'quarantine'),
               'flags': ['cell zones are counted by Fluent probe, not by screen']}
    if cells == 0:
        islands['flags'].append('fluid mesh has no cells')
    islands['cell_zones'] = fluid.get('cell_zones', 0)
    islands['boundary_zones'] = fluid.get('boundary_zones', 0)
    if fluid and not fluid.get('boundary_zones'):
        islands['flags'].append(f'{fluid_name} has no boundary zones (exported bare cells)')
    solid_name = report['roles'].get('solid', '')
    solid = report['files'].get(solid_name, {})
    if solid:
        islands['solid_boundary_zones'] = solid.get('boundary_zones', 0)
    max_mb = float(ctx.params.get('gates', {}).get('max_step_mb', 50))
    zb = fluid.get('bytes', 0) / 1e6
    if zb > max_mb:
        islands['flags'].append(f'{fluid_name} {zb:.1f} MB > gate {max_mb} MB')
    report['screening'] = islands
    ctx.path('20_mesh', 'mesh_report.json').write_text(
        json.dumps(report, indent=2), encoding='utf-8')
    ctx.log('screen', cells=cells, faces=fluid.get('face_count', 0), mb=round(zb, 1),
            meshes=report['roles'])
    return {'fluid_cells': cells, 'faces': fluid.get('face_count', 0),
            'flags': islands['flags'],
            'report': str(ctx.path('20_mesh', 'mesh_report.json'))}


# ---------------------------------------------------------------- report
def report(ctx, st):
    st_state = json.loads(ctx.path('60_result', 'state.json').read_text(encoding='utf-8'))['stages']
    summary = {k: v.get('status') for k, v in st_state.items()}
    kpi = {}
    for name, key in (('20_mesh/mesh_report.json', 'mesh'),
                      ('20_mesh/zones.json', 'zones'),
                      ('60_result/solve.json', 'solve')):
        f = ctx.run_dir / name
        if f.exists():
            kpi[key] = json.loads(f.read_text(encoding='utf-8'))
    out = ctx.path('60_result', 'report.json')
    out.write_text(json.dumps({'stages': summary, 'kpi': kpi, 'params': ctx.params},
                              indent=2, ensure_ascii=False), encoding='utf-8')
    solve = kpi.get('solve', {})
    from . import plot as _plot
    resid = (solve.get('residuals') or {})
    imgs = kpi.get('images') or []
    try:
        _plot.report_html(ctx.path('60_result', 'report.html'), ctx.params.get('case_id', 'case'),
                          kpi.get('mesh', {}), kpi.get('zones', {}),
                          solve, resid, [str(i) for i in imgs])
    except Exception as exc:  # chart is cosmetic - never fail the run for it
        ctx.log('report html skipped:', str(exc))
    ctx.log('report', stages=len(summary), iterations=solve.get('iterations'))
    return {'summary': summary, 'iterations': solve.get('iterations'),
            'case': solve.get('case'), 'report': str(out)}


# ---------------------------------------------------------------- review
def mesh_summary(ctx) -> list[str]:
    """One human-readable line per exported mesh (paths come from the artifacts list)."""
    rep = ctx.path('20_mesh', 'mesh_report.json')
    if not rep.exists():
        return []
    data = json.loads(rep.read_text(encoding='utf-8'))
    lines = []
    for name, f in (data.get('files') or {}).items():
        lines.append(f"{name}: {f.get('cell_count', 0):,} cells  "
                     f"{f.get('face_count', 0):,} faces  "
                     f"{f.get('node_count', 0):,} nodes  "
                     f"{f.get('cell_zones', 0)} cell zone(s)  "
                     f"{f.get('boundary_zones', 0)} boundary zone(s)  "
                     f"{f.get('bytes', 0) / 1e6:,.1f} MB")
        names = f.get('boundary_names') or []
        if names:
            types = f.get('boundary_types') or {}
            lines.append('     zones: ' + ', '.join(
                f'{n}({types.get(n, "")})' if types.get(n) else n for n in names))
    return lines


def boundary_groups(ctx) -> list[dict]:
    """Boundary list per export block, as wired in the notebook by ``build``."""
    b = ctx.path('10_ntop', 'build.json')
    if not b.exists():
        return []
    try:
        info = json.loads(b.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return []
    return info.get('boundary_groups') or []


def _review_nb_path(ctx) -> Path:
    """Notebook to review / export from: the operator may have saved their own copy."""
    p = ctx.params
    stem = notebook_stem(ctx)
    pinned = (p.get('export') or {}).get('reviewed_notebook')
    if pinned:
        cand = Path(pinned)
        return cand if cand.exists() else ctx.path('10_ntop', f'{stem}.ntop')
    nb = ctx.path('10_ntop', f'{stem}_out356.ntop')
    if not nb.exists():
        cars = sorted(ctx.path('10_ntop').glob('*_out*.ntop'),
                      key=lambda q: q.stat().st_mtime)
        nb = cars[-1] if cars else ctx.path('10_ntop', f'{stem}.ntop')
    return nb


def _export_targets(ctx) -> list[dict]:
    """The two .msh paths that build already wrote into the notebook export blocks.

    Read from ``build.json`` so a reviewed/re-saved notebook is not needed: the
    export literal is authoritative only for the file name, while the folder is
    whatever ``export.dir`` resolves to for this run.
    """
    p = ctx.params
    exdir = export_dir_of(ctx)
    names = mesh_names(p)

    def role_of(name: str) -> str:
        low = name.lower()
        return 'fluid' if ('fluid' in low or 'liquid' in low) else 'solid'

    targets: list[dict] = []
    b = ctx.path('10_ntop', 'build.json')
    if b.exists():
        try:
            info = json.loads(b.read_text(encoding='utf-8'))
        except json.JSONDecodeError:
            info = {}
        for e in info.get('exports') or []:
            name = str(e.get('name') or '')
            if not name:
                continue
            role = str(e.get('role') or '').lower()
            if role not in ('fluid', 'solid'):
                role = role_of(name)
            targets.append({'name': name, 'role': role, 'path': exdir / name,
                            'export_node': e.get('export_node'),
                            'fe_mesh': e.get('fe_mesh')})
    if not targets:
        for role in ('fluid', 'solid'):
            targets.append({'name': names[role], 'role': role,
                            'path': exdir / names[role],
                            'export_node': None, 'fe_mesh': None})
    return targets


_KIND_BY_TYPE = {'velocity-inlet': 'inlet', 'mass-flow-inlet': 'inlet',
                 'pressure-inlet': 'inlet', 'pressure-outlet': 'outlet',
                 'outflow': 'outlet', 'wall': 'wall', 'symmetry': 'wall'}
# A heating face is just another wall as far as the mesh is concerned; the only
# portable signal is its name.  Geometry changes between runs, so names and
# counts are never fixed -- this pattern (and the params table's heat_face.zone)
# is the fallback used by the review and Fluent setup below.
_HEAT_HINT = re.compile(r'heat|hot|heater|热|加热', re.I)


def _classify_boundaries(zone_table) -> dict:
    """Sort boundary zones into physical roles.

    Zone *types* are authoritative for inlets/outlets (nTop writes the CFD
    Boundary block kind into the .msh zone table); a wall counts as the heating
    face only when its name looks like one.  Nothing here depends on a fixed
    outlet count or a fixed block name.
    """
    roles = {'inlets': [], 'outlets': [], 'heat': [], 'walls': [], 'other': []}
    for z in zone_table or []:
        if not isinstance(z, dict):
            continue
        typ = str(z.get('type') or '').lower()
        name = str(z.get('name') or '')
        if not name or typ in ('fluid', 'solid', 'interior'):
            continue
        low = name.lower()
        if typ in ('velocity-inlet', 'pressure-inlet', 'mass-flow-inlet') or \
                ('inlet' in typ and typ != 'interior'):
            roles['inlets'].append(name)
        elif typ in ('pressure-outlet', 'outflow') or 'outlet' in typ:
            roles['outlets'].append(name)
        elif typ in ('wall', 'symmetry') or 'wall' in typ:
            if _HEAT_HINT.search(name) or _HEAT_HINT.search(low):
                roles['heat'].append(name)
            else:
                roles['walls'].append(name)
        else:
            roles['other'].append(name)
    return roles


def _boundary_inventory(ctx) -> dict:
    """Cheap role-aware inventory of the .msh files the operator exported.

    Only the 64 KB head + zone-table tail of each .msh is read, so this is cheap
    enough to run on every click of ``确认继续``.  The result is independent of
    the number of inlets/outlets and of the exact boundary block names.
    """
    from . import fluent

    targets = _export_targets(ctx)
    per: list[dict] = []
    roles = {'inlets': [], 'outlets': [], 'heat': [], 'walls': [], 'other': []}
    missing_files, bare = [], []
    for t in targets:
        path = Path(t['path'])
        if not path.exists():
            missing_files.append(t)
            continue
        info = _parse_msh(path)
        boundaries = [z for z in info.get('zone_table') or []
                      if isinstance(z, dict)
                      and str(z.get('type')) not in ('fluid', 'solid', 'interior')]
        r = _classify_boundaries(boundaries)
        if not boundaries:
            bare.append(t['name'])
        per.append({'name': t['name'], 'role': t['role'], 'path': str(path),
                    'boundaries': boundaries, 'roles': r})
        for key in roles:
            roles[key] += r[key]
    # The heating face may carry an arbitrary name; fall back to the params
    # table's role name (heat-face normalises to heat, so this covers
    # 'heat-face'/'heat_wall' style names as well).
    if not roles['heat']:
        want = str((((_fluent_cfg(ctx)).get('boundaries') or {})
                    .get('heat_face') or {}).get('zone') or '')
        if want:
            for n in roles['walls']:
                if fluent.norm_zone_name(n) == fluent.norm_zone_name(want):
                    roles['walls'].remove(n)
                    roles['heat'].append(n)
                    break
    missing = []
    if not roles['inlets']:
        missing.append('入口（velocity-inlet 类型的 CFD Boundary）')
    if not roles['outlets']:
        missing.append('出口（pressure-outlet 类型的 CFD Boundary）')
    if not roles['heat']:
        missing.append('加热面（名字含 heat/hot/加热 的 wall，或参数表 heat_face.zone 指向的 zone）')

    def names(xs):
        return '、'.join(xs) if xs else '无'

    detail = []
    for p in per:
        r = p['roles']
        detail.append(
            f"{p['name']}：入口 {len(r['inlets'])}（{names(r['inlets'])}）；"
            f"出口 {len(r['outlets'])}（{names(r['outlets'])}）；"
            f"加热面 {len(r['heat'])}（{names(r['heat'])}）；"
            f"其他壁面 {len(r['walls'])}（{names(r['walls'])}）")
    return {'targets': targets, 'per': per, 'roles': roles,
            'missing': missing, 'missing_files': missing_files, 'bare': bare,
            'detail': detail}


def _check_manual_export(ctx, strict: bool = False,
                         inv: dict | None = None) -> tuple[bool, list[str]]:
    """Inspect the .msh files the operator exported by hand.

    Returns ``(ok, lines)``.  A bare mesh (only default_exterior) is always
    rejected; missing inlet/outlet zones are rejected because Fluent cannot run
    without them.  A missing *heating face* is only a reminder -- its name is
    free-form, so ``strict`` (the review dialog) asks for confirmation while
    ``export_bv`` keeps going and the Fluent setup skips the heat-flux BC.
    """
    inv = inv or _boundary_inventory(ctx)
    if inv['missing_files']:
        return False, ['缺少导出文件：' + '；'.join(
            f"{t['name']}（{t['path']}）" for t in inv['missing_files'])]
    if inv['bare']:
        return False, inv['detail'] + [
            f'{n}：仍是裸网格（只有 default_exterior）—— 请在 nTop 里计算导出节点后再试。'
            for n in inv['bare']]
    lines = list(inv['detail'])
    hard = [m for m in inv['missing'] if not m.startswith('加热面')]
    heat = [m for m in inv['missing'] if m.startswith('加热面')]
    if hard:
        lines.append('缺少基本边界条件：' + '；'.join(hard) + '。')
        return False, lines + [
            '请在 nTop 里给对应 FE Mesh 新建 CFD Boundary 块并接到 export_cfd_mesh 的 '
            'boundary 列表，重新计算导出节点后再点「确认继续」。']
    if heat:
        lines.append('提醒：没有检测到加热面（不影响入口/出口检查）。')
        if strict:
            return False, lines + [
                '如果没有加热面请忽略；如果有，请确认它的块名含 heat/hot/加热 '
                '（或把参数表 heat_face.zone 改成实际 zone 名）后重新计算导出节点，'
                '再点「确认继续」。']
    return True, lines


def _export_manual(ctx, st) -> dict:
    """``export.manual_export``: trust the operator's .msh, never call nTop.

    This is what avoids the full mesh-chain re-evaluation: nTop already wrote the
    meshes with boundaries when the operator pressed "evaluate" on the export
    nodes, so the stage only re-reads the zone table and refreshes the report.
    """
    targets = _export_targets(ctx)
    inv = _boundary_inventory(ctx)
    ok, detail = _check_manual_export(ctx, inv=inv)
    if not ok:
        raise RuntimeError(
            '手动导出尚未完成（export.manual_export=true）：\n  '
            + '\n  '.join(detail)
            + '\n请在 nTop 里计算这两个导出节点（导出路径已写入导出块，就是 '
              '03_mesh 下的这两个 .msh），刷新后回审阅窗口点「确认继续」；'
              '本阶段只读 .msh，不会调用 nTop，也不会重算网格链。')
    rep_path = ctx.path('20_mesh', 'mesh_report.json')
    rep = {}
    if rep_path.exists():
        rep = json.loads(rep_path.read_text(encoding='utf-8'))
    rep.setdefault('files', {})
    roles = rep.setdefault('roles', {})
    by_name = {p['name']: p['roles'] for p in inv['per']}
    groups = []
    for t in targets:
        info = _parse_msh(t['path'])
        info['boundary_roles'] = by_name.get(t['name'], {})
        rep['files'][t['name']] = info
        roles[t['role']] = t['name']
        boundaries = [{'name': z['name'],
                       'kind': _KIND_BY_TYPE.get(z['type'], 'wall'),
                       'zone_type': z['type']}
                      for z in info.get('zone_table') or []
                      if z['type'] not in ('fluid', 'solid', 'interior')]
        groups.append({'export_node': t.get('export_node'), 'role': t['role'],
                       'name': t['name'], 'path': str(t['path']),
                       'fe_mesh': t.get('fe_mesh'), 'boundaries': boundaries})
    rep['boundary_roles'] = {k: v for k, v in inv['roles'].items() if v}
    rep_path.write_text(json.dumps(rep, indent=2, ensure_ascii=False),
                        encoding='utf-8')
    zones = {g['name']: [b['name'] for b in g['boundaries']] for g in groups}
    reminders = list(inv['missing'])
    out = ctx.path('10_ntop', 'export_bv.json')
    out.write_text(json.dumps({
        'notebook': str(_review_nb_path(ctx)), 'mode': 'manual', 'manual': True,
        'rerun': None, 'groups': groups, 'unassigned': [],
        'meshes': {g['name']: rep['files'][g['name']] for g in groups},
        'boundary_roles': rep['boundary_roles'],
        'reminders': reminders,
    }, indent=2, ensure_ascii=False), encoding='utf-8')
    ctx.log('manual export verified; reading .msh only (nTop not called)',
            zones=zones, reminders=reminders)
    return {'report': str(out), 'manual': True, 'rerun': False,
            'zones': {g['name']: len(g['boundaries']) for g in groups},
            'groups': zones}


def review_geom(ctx, st):
    from . import review as rv
    ui = ctx.params.get('ui', {})
    mode = ui.get('mode', 'dialog')
    nb = _review_nb_path(ctx)
    export_dir = export_dir_of(ctx)
    targets = _export_targets(ctx)
    exported = [str(t['path']) for t in targets]
    meshes = sorted(export_dir.glob('*.msh')) if export_dir.is_dir() else []
    arts = [nb, *meshes, ctx.path('20_mesh', 'mesh_report.json')]
    req = rv.build_request(ctx, 'geom', arts, ui)
    summary = mesh_summary(ctx)
    inames = mesh_names(ctx.params)
    export_cfg = ctx.params.get('export') or {}
    injected = bool(export_cfg.get('inject_boundaries', False))
    manual = bool(export_cfg.get('manual_export', True))
    if injected:
        summary += [
            '边界已由 build 自动注入（块名 = Fluent zone 名），审阅时一般无需手工添加。',
            '程序会先比对 03_mesh 下 .msh 的 zone 表：已经一致就直接使用，不再调用 nTop。',
            '如需调整边界，在 nTop 里改块后重新计算这两个导出节点；',
            '不要按 Ctrl+S（保存会让 nTop 丢掉网格缓存），改完回本窗口点「确认继续」。',
        ]
    elif manual:
        summary += [
            '边界和导出都由你手动完成（程序不会调用 nTop 导出，也不会重算网格链）：',
            '1) 在 nTop 里给每个 FE Mesh 新建 CFD Boundary 块，块名随意（示例：流体侧',
            '   inlet / outlet1..N / fluid-wall，固体侧 heat / solid-wall）；',
            '   程序按类型/名字识别，不限数量：入口=velocity-inlet，出口=pressure-outlet，',
            '   加热面=名字含 heat/hot/加热 的 wall（也认参数表 heat_face.zone）；',
            '2) 把边界块接到对应 export_cfd_mesh 块的 boundary 列表；',
            '3) 直接在 nTop 里计算这两个导出节点，刷新下面列出的 .msh —— 导出路径已',
            '   由 build 写进导出块，无需另选；不要按 Ctrl+S（保存会丢网格缓存）；',
            '4) 回到本窗口点「确认继续」：程序按类型核对入口/出口/加热面，缺什么会提示；',
            '   确认后只读 .msh，随后自动导入 Fluent 并开始仿真。',
        ]
    else:
        summary += [
            '边界由你在 nTop 里新建 CFD Boundary 块（块名 = Fluent zone 名），流体侧挂到',
            '流体 FE Mesh，固体侧挂到固体 FE Mesh；改完按 Ctrl+S 保存，程序会在 export_bv',
            '阶段自动重新导出（会重算网格链，约 8 分钟），再自动进入 Fluent。',
            '若想避免重算，把参数表 export.manual_export 改成 true，并手动计算导出节点。',
        ]
    summary.append(
        f'确认后检查 {inames["fluid"]} / {inames["solid"]} 的 zone 表，'
        '随后自动开始 Fluent 半程。')
    check = None
    if injected or manual:
        def check():
            ok, detail = _check_manual_export(ctx, strict=True)
            if ok:
                return True, detail
            return False, (['导出检查未通过：'] + detail + [
                '',
                '请先在 nTop 里计算这两个导出节点，刷新 .msh 后重新点「确认继续」。',
            ])
    if mode == 'dialog':
        # 先把结果在 nTop 里打开，人看过之后再在弹窗里点“确认继续”
        if ui.get('open_ntop', True):
            # a re-opened gate must not stack a second nTop window on the same file
            if rv.ntop_window_open(nb.name):
                ctx.log('nTop already open', notebook=nb.name)
            else:
                rv.open_ntop(nb)
        decision = rv.dialog(req, nb, ui, summary=summary,
                             export_paths=exported, check=check)
    elif mode == 'auto':
        decision = {'approved': True, 'reviewer': 'auto'}
    else:
        decision = rv.load_approval(ctx, 'geom', req) or {'approved': False,
                                                         'reason': 'no approval file'}
    if not decision.get('approved'):
        raise PendingReview('geom', decision.get('reason', ''))
    # The operator may have edited (and re-saved) the notebook while reviewing, so
    # bind the approval to what is on disk *now* and remember that it changed.
    current, edited = {}, []
    for a in req['artifacts']:
        path = Path(a['path'])
        if not path.exists():
            current[a['path']] = None
            edited.append(a['path'])
            continue
        digest = sha256(path)
        current[a['path']] = digest
        if digest != a['sha256']:
            edited.append(a['path'])
    out = ctx.path('30_review', 'approval_geom.json')
    out.write_text(json.dumps({
        'approved': True, 'reviewer': decision.get('reviewer'),
        'ts': decision.get('ts') or time.strftime('%Y-%m-%dT%H:%M:%S'),
        'notebook': str(nb), 'notebook_sha256': current.get(str(nb)),
        'artifacts': current,
        'edited_during_review': edited,
    }, indent=2, ensure_ascii=False), encoding='utf-8')
    ctx.log('geom approved', reviewer=decision.get('reviewer'),
            edited=[Path(e).name for e in edited])
    return {'approval': str(out), 'reviewer': decision.get('reviewer'),
            'notebook': str(nb), 'edited': [Path(e).name for e in edited]}


# ---------------------------------------------------------------- export w/ boundaries
def export_bv(ctx, st):
    """Finish the export step.

    Two modes:

    * ``export.manual_export: true`` (default) — the operator already evaluated
      the export nodes in the nTop GUI, so this stage only reads the .msh files
      (their zone table proves the boundaries are in the mesh), refreshes the
      mesh report and writes ``export_bv.json``.  nTop is never called, which is
      what keeps the cached mesh chain from being recomputed.
    * ``false`` — the boundaries live in the reviewed notebook; this stage wires
      them into the export lists and re-evaluates the export nodes.  That is the
      step that can take ~8 minutes after a GUI save.
    """
    p = ctx.params
    export_dir = export_dir_of(ctx)
    approval = ctx.path('30_review', 'approval_geom.json')
    manual_export = bool((p.get('export') or {}).get('manual_export', True))
    if manual_export:
        if not approval.exists():
            raise RuntimeError(
                '手动导出模式需要先通过审阅（缺少 04_review/approval_geom.json）；'
                '请从 review_geom 阶段开始运行。')
        appr = json.loads(approval.read_text(encoding='utf-8'))
        if not appr.get('approved'):
            raise RuntimeError('审阅未通过（approval_geom.json: approved=false）')
        return _export_manual(ctx, st)
    nb_path = _review_nb_path(ctx)
    if approval.exists():
        info = json.loads(approval.read_text(encoding='utf-8'))
        want = info.get('notebook_sha256')
        if want and sha256(nb_path) != want:
            raise RuntimeError('reviewed notebook changed after approval; review it again')
    nb = ntopio.Notebook.load(nb_path)
    fn, lits = nb.fn(), nb.literals()
    chain = ntopsplice.Chain(fn)
    lists_before = {}
    for node in chain.export:
        lists_before[int(node['id'])] = _list_ids(fn, chain._arg(node, 3))
    plan = ntopsplice.auto_wire_boundaries(fn, lits)
    groups = plan['exports']
    if not groups:
        raise RuntimeError(f'no export_cfd_mesh block in {nb_path.name}')
    empty = [g['name'] for g in groups if not g['boundaries']]
    bare = False
    if empty and len(empty) == len(groups):
        # Nothing was authored in nTop before approval: export the bare cell zones and
        # stop here.  This keeps the mesh work already done without inventing zones.
        bare = True
        ctx.log('no CFD Boundary blocks in the reviewed notebook; exporting bare cell zones',
                meshes=[g['name'] for g in groups])
        ctx.note('boundaries were not defined during review, so the exported .msh files '
                 'only carry the default exterior zone. Create CFD Boundary blocks on the '
                 'FE mesh in nTop, evaluate the export nodes, then confirm again to get '
                 'named inlet/outlet/wall zones; the mesh itself will not be re-meshed.')
    elif empty:
        raise RuntimeError(
            'no CFD boundary is attached to the FE mesh of ' + ', '.join(empty)
            + ' — create CFD Boundary blocks on that FE mesh in nTop, evaluate the '
              'export nodes, then confirm again (the boundary block name becomes the '
              'Fluent zone name)')
    for b in plan['unassigned']:
        ctx.note(f"boundary not attached to an exported FE mesh: {b['name']}")
    wired_now = {int(g['export_node']): [b['block'] for b in g['boundaries']] for g in groups}
    lists_changed = [k for k, v in wired_now.items() if lists_before.get(k) != v]
    meshes = [(export_dir / g['name'], g) for g in groups]
    missing = [p.name for p, _ in meshes if not p.exists()]
    if missing:
        raise RuntimeError('exported mesh missing: ' + ', '.join(missing))
    # The .msh tail carries the authoritative zone table: when it already lists
    # exactly the boundaries we just wired, the files on disk are the export we want
    # and nTop does not need to be asked again (mesh parameters never changed here).
    zones_ok, zone_seen = {}, {}
    for path, g in meshes:
        seen = sorted(_parse_msh(path).get('boundary_names') or [])
        zone_seen[g['name']] = seen
        zones_ok[g['name']] = bare or seen == sorted(b['name'] for b in g['boundaries'])
    run_info = {}
    run_json = ctx.path('10_ntop', 'ntop_run.json')
    if run_json.exists():
        run_info = json.loads(run_json.read_text(encoding='utf-8'))

    if all(zones_ok.values()):
        ctx.log('existing .msh already carries these boundary zones, reusing (no mesh re-run)',
                meshes=[p.name for p, _ in meshes], zones=zone_seen, relinked=lists_changed)
        rerun = None
    else:
        ctx.log('msh zones differ from the reviewed boundaries', 
                want={g['name']: [b['name'] for b in g['boundaries']] for _, g in meshes},
                have=zone_seen)
        ctx.log('re-exporting the meshes with the wired boundaries (manual_export=false)',
                stage='export_bv')
        if str(fn.get('output') or -1) in ('-1', 0):
            fn['output'] = int(groups[0]['export_node'])
        nb.set_fn(fn)
        nb.set_literals(lits)
        target = ctx.path('10_ntop', f'{notebook_stem(ctx)}_export.ntop')
        nb.save(target)
        threads = str(st.get('with', {}).get('threads') or 8)
        ctx.log('nTop invalidated its cached mesh after the notebook edit; re-evaluating '
                'the mesh chain for the export (this is the export stage, earlier stages '
                'are not re-run)', stage='export_bv', estimate='~8 min at 8 threads')
        log = ctx.path('10_ntop', f'{notebook_stem(ctx)}_export_bv.log')
        code, text, secs = _run_stream(
            [ntopcl_exe(), str(target), '-v', '2', '-m', threads, '-o',
             str(ctx.path('10_ntop', f'{notebook_stem(ctx)}_export_out.json'))],
            cwd=str(target.parent), timeout=int(p['run'].get('timeout_s', 7200)),
            progress=ctx.path('10_ntop', 'progress.json'),
            window=bool((p.get('ui') or {}).get('progress_window', True)),
            logfile=ctx.path('10_ntop', f'{notebook_stem(ctx)}_export_bv.stream.log'),
            total_steps=int(run_info.get('eval_nodes') or 14),
            case=_case_name(ctx), stage='export_bv')
        Path(log).write_text(text, encoding='utf-8')
        errs = [ln for ln in text.splitlines() if '[E]' in ln]
        if code != 0 or errs:
            raise RuntimeError(f'export with boundaries failed (exit {code}): {errs[:4]}')
        rebuilt = [ln.split('complete')[-1].strip() for ln in text.splitlines()
                   if any(k in ln for k in ('Mesh_0', 'Mesh_1', 'Volume Mesh'))]
        ctx.log('export with boundaries done', seconds=secs, notebook=target.name)
        if rebuilt and any(int(x[:-2] or 0) > 5000 for x in rebuilt if x.endswith('ms')):
            ctx.note('nTop recomputed part of the mesh chain after the notebook edit '
                     f'({rebuilt}); mesh parameters were unchanged')
        rerun = {'notebook': str(target), 'exit': code, 'seconds': secs}
        for path, g in meshes:
            seen = sorted(_parse_msh(path).get('boundary_names') or [])
            if seen != sorted(b['name'] for b in g['boundaries']):
                raise RuntimeError(f'{g["name"]} was exported with zones {seen}, '
                                   f'expected {[b["name"] for b in g["boundaries"]]}')

    # Refresh the mesh report: the boundary zones must be visible in the .msh
    rep = json.loads(ctx.path('20_mesh', 'mesh_report.json').read_text(encoding='utf-8'))
    roles = rep.setdefault('roles', {})
    for g in groups:
        f = export_dir / g['name']
        if not f.exists():
            raise RuntimeError(f'{f} was not written by the export')
        rep['files'][g['name']] = _parse_msh(f)
        rep['files'][g['name']]['boundary_names'] = [b['name'] for b in g['boundaries']]
        role = str(g.get('role') or '').lower()
        if role not in ('fluid', 'solid'):
            low = g['name'].lower()
            role = 'fluid' if ('fluid' in low or 'liquid' in low) else 'solid'
        roles[role] = g['name']
    ctx.path('20_mesh', 'mesh_report.json').write_text(
        json.dumps(rep, indent=2, ensure_ascii=False), encoding='utf-8')
    out = ctx.path('10_ntop', 'export_bv.json')
    payload = {'notebook': str(nb_path), 'mode': 'bare' if bare else 'boundaries',
               'rerun': rerun, 'groups': groups,
               'unassigned': plan['unassigned'],
               'meshes': {g['name']: rep['files'][g['name']] for g in groups}}
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding='utf-8')
    zone_count = {g['name']: rep['files'][g['name']].get('boundary_zones', 0) for g in groups}
    ctx.log('export_bv', zones=zone_count,
            groups={g['name']: [b['name'] for b in g['boundaries']] for g in groups})
    return {'report': str(out), 'zones': zone_count,
            'groups': {g['name']: [b['name'] for b in g['boundaries']] for g in groups},
            'rerun': bool(rerun)}


def _list_ids(fn: dict, nid) -> list[int]:
    """Boundary ids currently wired into an export block's list node."""
    if not nid:
        return []
    for node in fn.get('code') or []:
        if int(node['id']) == int(nid):
            return [int(i['instanceId']) for i in node.get('inputs') or []
                    if isinstance(i.get('instanceId'), int) and int(i['instanceId']) > 0]
    return []


# ---------------------------------------------------------------- fluent half
def _fluent_cfg(ctx) -> dict:
    p = ctx.params
    fl = dict(p.get('fluent') or {})
    run = p.get('run') or {}
    if 'threads' not in fl:
        fl['threads'] = int(run.get('fluent_threads', 8))
    return fl


def _stage_threads(st, fl) -> int:
    """Workflow ``with.threads`` wins if present; otherwise the params table.

    Fluent stages intentionally do not set ``with.threads`` in the shipped
    workflow, so ``fluent.threads`` from the case/params table is what actually
    launches ``-tN``.  Bad values fall back to 8 instead of producing ``-t0``.
    """
    raw = (st.get('with') or {}).get('threads', (fl or {}).get('threads', 8))
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return 8
    return n if n > 0 else 8


def _fluent_limits(ctx):
    fl = _fluent_cfg(ctx)
    lim = fl.get('limits') or {}
    return (int(lim.get('max_iterations', 2000)),
            int(lim.get('timeout_s', 14400)))


def _fluent_zones(ctx) -> dict:
    """Resolve the real boundary roles of the exported meshes.

    Geometry changes from case to case, so nothing here relies on a fixed number
    of outlets/inlets or on a fixed block name: inlet/outlet come from the zone
    types written by nTop, the heating face from its name (or the params table
    fallback).  The returned ``fluent_cfg`` is a patched copy of the params table
    whose boundary/report zone lists name the zones that actually exist.
    """
    from . import fluent

    rep_path = ctx.path('20_mesh', 'mesh_report.json')
    rep = {}
    if rep_path.exists():
        rep = json.loads(rep_path.read_text(encoding='utf-8'))
    files = rep.get('files') or {}
    roles = rep.get('roles') or {}

    def entry(role):
        name = roles.get(role)
        if name and name in files:
            return files[name]
        for key, val in files.items():
            if role in str(key).lower():
                return val
        return {}

    def cell_zone(role):
        for row in entry(role).get('zone_table') or []:
            if isinstance(row, dict):
                ztype, zname = row.get('type'), row.get('name')
            elif len(row) >= 3:
                ztype, zname = row[1], row[2]
            else:
                continue
            if ztype in ('fluid', 'solid'):
                return zname
        return None

    inv = _boundary_inventory(ctx)
    inlets = list(inv['roles']['inlets'])
    outlets = list(inv['roles']['outlets'])
    heat = inv['roles']['heat'][0] if inv['roles']['heat'] else None

    if not inlets:
        raise SystemExit(
            '没有检测到入口边界：导出的 .msh 里没有 velocity-inlet 类型的 zone。'
            '请在 nTop 里给流体侧 FE Mesh 建 CFD Boundary 块（kind=inlet，块名随意），'
            '接到对应 export_cfd_mesh 的 boundary 列表，重新计算两个导出节点刷新 '
            '03_mesh 的 .msh，再点「确认继续」重跑。')
    if not outlets:
        raise SystemExit(
            '没有检测到出口边界：导出的 .msh 里没有 pressure-outlet 类型的 zone。'
            '同样在 nTop 里建 kind=outlet 的 CFD Boundary 块、接到 boundary 列表，'
            '重新计算导出节点刷新 03_mesh 的 .msh 后重跑。')
    if not heat:
        ctx.log('no heating face detected; heat-flux BC and its report will be skipped')

    fluid_msh = role_meshes(ctx).get('fluid')
    areas = {}
    for z in inlets:
        a = None
        if fluid_msh is not None and fluid_msh.exists():
            try:
                a = fluent.inlet_area_m2(fluid_msh, z)
            except Exception as exc:  # non fatal: setup journal falls back
                ctx.log('fluent inlet area failed', zone=z, error=str(exc))
        if a:
            areas[z] = a
    first_area = areas.get(inlets[0]) or next(iter(areas.values()), None)
    if not first_area:
        raise SystemExit('无法从 ' + str(fluid_msh) + ' 计算入口面积: zone '
                         + inlets[0] + '（检查该 zone 是否在 VKI 网格里）')

    fl = json.loads(json.dumps(_fluent_cfg(ctx)))  # detached copy
    bcs = fl.setdefault('boundaries', {})
    bcs.setdefault('inlet', {})['zones'] = inlets
    bcs.setdefault('outlets', {})['zones'] = outlets
    if heat:
        bcs.setdefault('heat_face', {})['zone'] = heat
    else:
        bcs.pop('heat_face', None)

    all_zones = inlets + outlets + ([heat] if heat else []) + list(inv['roles']['walls'])

    def map_def_zone(z) -> list[str]:
        low = str(z).lower()
        if 'inlet' in low or '入口' in str(z):
            return list(inlets)
        if 'outlet' in low or '出口' in str(z):
            return list(outlets)
        if 'heat' in low or '热' in str(z):
            return [heat] if heat else []
        for n in all_zones:
            if n == str(z) or fluent.norm_zone_name(n) == fluent.norm_zone_name(z):
                return [n]
        return []

    defs = []
    for d in (fl.get('reports') or {}).get('definitions') or []:
        d = dict(d)
        zs: list[str] = []
        for z in d.get('zones') or []:
            for n in map_def_zone(z):
                if n not in zs:
                    zs.append(n)
        if not zs:
            ctx.log('report definition skipped (no matching surface)',
                    definition=d.get('name'), zones=d.get('zones'))
            continue
        d['zones'] = zs
        defs.append(d)
    (fl.setdefault('reports', {}))['definitions'] = defs

    return {'fluid_cell': cell_zone('fluid') or 'solid-7',
            'solid_cell': cell_zone('solid') or 'solid-3',
            'fluid_cells': entry('fluid').get('cell_count'),
            'solid_cells': entry('solid').get('cell_count'),
            'inlet_area_m2': first_area,
            'inlet_areas': areas,
            'inlets': inlets,
            'outlets': outlets,
            'heat_face': heat,
            'required_boundaries': inlets + outlets + ([heat] if heat else []),
            'boundary_names': sorted({z for r in inv['roles'].values() for z in r}),
            'fluent_cfg': fl}

def fluent_mesh(ctx, st):
    """03_mesh .msh -> native H5 -> combined.msh.h5 (meshing mode, no re-mesh)."""
    from . import fluent
    fl = _fluent_cfg(ctx)
    _, timeout = _fluent_limits(ctx)
    meshes = role_meshes(ctx)
    fluid_msh, solid_msh = meshes.get('fluid'), meshes.get('solid')
    for f in (fluid_msh, solid_msh):
        if f is None or not f.exists():
            raise FileNotFoundError(f'{f} missing: run ntop_run/screen first')
    threads = _stage_threads(st, fl)
    work = ctx.path('50_fluent')
    info = fluent.prepare_h5(ctx.params, fluid_msh, solid_msh, work,
                             threads=threads, timeout=timeout)
    out = ctx.path('50_fluent', 'fluent_mesh.json')
    out.write_text(json.dumps(info, indent=2, ensure_ascii=False),
                   encoding='utf-8')
    ctx.log('fluent mesh', combined=info['combined_h5'], seconds=info['seconds'])
    return {'combined': info['combined_h5'], 'report': str(out)}


def fluent_setup(ctx, st):
    """combined.msh.h5 -> scale -> polyhedra -> models/BCs/reports -> case.cas.h5."""
    from . import fluent
    fl = _fluent_cfg(ctx)
    _, timeout = _fluent_limits(ctx)
    work = ctx.path('50_fluent')
    combined = Path(work) / 'combined.msh.h5'
    if not combined.exists():
        raise FileNotFoundError(f'{combined} missing: run fluent_mesh first')
    zones = _fluent_zones(ctx)
    threads = _stage_threads(st, fl)
    params = dict(ctx.params, fluent=zones.get('fluent_cfg') or fl)
    info = fluent.prepare_case(params, zones, combined, work,
                               threads=threads, timeout=timeout)
    out = ctx.path('50_fluent', 'fluent_setup.json')
    zlog = {k: v for k, v in zones.items() if k != 'fluent_cfg'}
    payload = dict(info, zones=dict(zlog, **(info.get('zones') or {})))
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                   encoding='utf-8')
    ctx.log('fluent setup', case=info['case'], seconds=info['seconds'],
            inlets=zones.get('inlets'), outlets=zones.get('outlets'),
            heat_face=zones.get('heat_face'))
    return {'case': info['case'], 'report': str(out)}


def fluent_run(ctx, st):
    """Open Fluent GUI, show the report-plot curves, iterate and save case/data."""
    from . import fluent
    fl = _fluent_cfg(ctx)
    max_iter, timeout = _fluent_limits(ctx)
    work = ctx.path('50_fluent')
    case = Path(work) / 'case.cas.h5'
    if not case.exists():
        raise FileNotFoundError(f'{case} missing: run fluent_setup first')
    app = ctx.path('60_result', 'solve.json')
    if app.exists():
        old = json.loads(app.read_text(encoding='utf-8'))
        if old.get('converged'):
            ctx.log('fluent solve already converged; skipped')
            return {'iterations': old.get('iterations'), 'converged': True,
                    'case': old.get('case'), 'report': str(app)}
    reports = fl.get('reports') or {}
    plots = [str(d.get('name')) for d in (reports.get('definitions') or [])]
    iters = min(int((fl.get('solver') or {}).get('iterations', 100)), max_iter)
    threads = _stage_threads(st, fl)
    prefix = Path(work) / 'case_solved'
    start = time.time()
    # never let stale artefacts from an earlier run satisfy the wait below;
    # existing report files would also make Fluent ask "file already exists"
    for ext in ('.cas.h5', '.dat.h5'):
        try:
            Path(str(prefix) + ext).unlink()
        except OSError:
            pass
    for name in plots:
        try:
            (Path(work) / f'{name}.out').unlink()
        except OSError:
            pass
    info = fluent.start_gui_solve(ctx.params, case, prefix,
                                  iterations=iters, plots=plots,
                                  threads=threads)
    trn = None
    ok_case = fluent.wait_for(Path(str(prefix) + '.cas.h5'),
                              timeout=timeout, poll=5.0)
    ok_data = fluent.wait_for(Path(str(prefix) + '.dat.h5'),
                              timeout=timeout, poll=5.0)
    trn = fluent.latest_trn(work)
    res = fluent.parse_residuals(trn) if trn else {'iterations': 0,
                                                   'rows': 0, 'series': {},
                                                   'converged': False,
                                                   'last': {}}
    payload = {
        'iterations': res['iterations'],
        'converged': bool(res['converged']),
        'seconds': round(time.time() - start, 1),
        'series': res['series'],
        'last': res['last'],
        'reports': fluent.read_report_values(work, plots),
        'case': str(prefix) + '.cas.h5',
        'data': str(prefix) + '.dat.h5',
        'transcript': str(trn) if trn else '',
        'log': info.get('log'),
    }
    app.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                   encoding='utf-8')
    ctx.log('fluent solve', iterations=payload['iterations'],
            converged=payload['converged'], seconds=payload['seconds'])
    if not ok_case or not ok_data:
        raise RuntimeError(
            f'Fluent did not write case/data within {timeout}s; see {info.get("log")}')
    return {'iterations': payload['iterations'],
            'converged': payload['converged'],
            'case': payload['case'], 'data': payload['data'],
            'report': str(app)}


REGISTRY = {
    'stages.intake': intake,
    'stages.build': build,
    'stages.ntop_run': ntop_run,
    'stages.screen': screen,
    'stages.review_geom': review_geom,
    'stages.export_bv': export_bv,
    'stages.fluent_mesh': fluent_mesh,
    'stages.fluent_setup': fluent_setup,
    'stages.fluent_run': fluent_run,
    'stages.report': report,
}
