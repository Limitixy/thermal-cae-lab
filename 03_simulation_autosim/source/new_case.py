"""Scaffold a new case folder: cases/<id>/{case.yaml,input/geom.ntop}.

The case folder is the run directory.  Every path inside it is ASCII: nTop, Fluent
and the review tooling all read these paths, and Windows locales mangle non-ASCII
ones.  Only the *files you drop in* may start from a Chinese path; they are copied
to ``input/geom.ntop`` (or kept by an explicit name you pass).

    python run.py --case v2 --new --notebook "D:\\some\\new_geometry.ntop"
    python run.py --case v3 --new --template-case v1      # same settings, new geometry
"""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASE_ROOT = ROOT / 'cases'
DEFAULT_CHAIN = ROOT / 'templates' / 'mesh_chain.ntop'

TEMPLATE = """\
# case: {case_id}
# One case = one folder.  Sub folders are the pipeline stages (ASCII on purpose):
#   01_params 02_ntop 03_mesh 04_review 05_fluent 06_result
case_id: {case_id}

input:
  # bodies-only notebook (implicit bodies; geometry AND the unit cell/lattice
  # live in the notebook itself - the params table has no cell section).
  # Relative paths resolve against this case folder.
  template: input/geom.ntop
  # downstream mesh + export chain grafted into the bodies-only notebook
  chain_template: ../../templates/mesh_chain.ntop

mesh:
  tolerance_mm: 0.05
  min_mm: 0.01
  min_edge_mm: 0.01
  size_mm: 0.05
  growth: 1.5
  remesh_edge_mm: 0.2
  remesh_growth: 1.2
  volume_edge_mm: 0.2
  volume_growth: 1.2

export:
  # auto = write the meshes into this case (03_mesh); an absolute path also works
  dir: auto
  output_node: 356
  output_nodes: [356, 397]
  bodies:
    fluid: Flow-domain
    solid: Cold-Plate
  # false (default) = no boundaries are added automatically.  During review the
  # operator draws CFD Boundary blocks on the FE meshes (block name = Fluent zone
  # name, e.g. inlet / outlet1..4 / fluid-wall / solid-wall / heat; names are free),
  # connects them to the export_cfd_mesh boundary lists, computes the two export
  # nodes right in nTop (the .msh paths are already in the export blocks; no Ctrl+S,
  # saving would drop nTop's mesh cache) and then clicks 确认继续; the pipeline only
  # reads the refreshed .msh and the Fluent half starts automatically.
  # true = graft the template's boundary boxes during build.  Only suitable for the
  # 9x9x1 template-like geometry; a different geometry or a coarse mesh fails with
  # "No mesh Faces were found within the given tolerance".
  inject_boundaries: false
  # true (default) = you do the boundary wiring and the export yourself in nTop
  # (see above); export_bv only reads the .msh zone table and records the result, so
  # nTop never recomputes the mesh chain.  false = after review the pipeline
  # re-exports automatically (this re-runs the mesh chain for about 8 min at 8
  # threads because saving the notebook invalidates nTop's cache).
  manual_export: true

ui:
  dir_labels: en          # en | zh (folder names)
  mode: dialog            # dialog | console | auto
  progress_window: true
  open_ntop: true
  topmost: true
  operator_name: operator
  stale_after_h: 72

run:
  timeout_s: 14400
"""


def _write_case(case_dir: Path, text: str, case_id: str) -> Path:
    cfg = case_dir / 'case.yaml'
    cfg.write_text(text.format(case_id=case_id), encoding='utf-8')
    return cfg


def describe_bodies(notebook: Path) -> list[str]:
    """Body names an operator can put into ``export.bodies`` for this notebook.

    A node is bindable when its declared type is an implicit body (``implicit``)
    or a lattice body (``lattice_body``).  ``core.var<...>`` nodes carry the
    readable names (``Flow-domain``, ``Cold-Plate``) and are what ``splice``
    matches on, so they are listed first.
    """
    from core import ntopio, ntopsplice

    nb = ntopio.Notebook.load(notebook)
    nodes = ntopsplice._nodes(nb.fn())
    rows = []
    for nid, node in nodes.items():
        typ = str(node.get('type') or '')
        if typ not in ('implicit', 'lattice_body', 'implicit_body'):
            continue
        func = str(node.get('func') or '')
        name = str(node.get('name') or nid)
        rows.append((func.startswith('core.var'), nid, name, func))
    rows.sort(key=lambda r: (not r[0], r[1]))
    named = [r for r in rows if r[0]]
    inner = [r for r in rows if not r[0]]
    lines = []
    for _w, nid, name, func in named or inner:
        lines.append(f'{name:24s} id={nid:>4}  {func[:58]}')
    if inner and named:
        lines.append(f'+ {len(inner)} internal body nodes (boolean/lattice results) are '
                     'also bindable by name')
    if not rows:
        lines.append('(no implicit bodies found - is this a bodies-only notebook?)')
    exports = [f'{n.get("name")}(id {i})' for i, n in nodes.items()
               if str(n.get('func') or '').startswith('export_cfd_mesh')]
    lines.append('')
    lines.append('export blocks already in this notebook: '
                 + (', '.join(exports) if exports
                    else 'none (the mesh/export chain is grafted during build)'))
    return lines


def scaffold(case_dir: Path, notebook=None, template_case=None, params=None) -> int:
    case_dir = Path(case_dir).resolve()
    case_id = case_dir.name
    if (case_dir / 'case.yaml').exists():
        print(f'case already exists: {case_dir} (delete it first or pick another id)')
        return 2

    source_cfg = None
    if template_case:
        source_cfg = (Path(template_case) if Path(template_case).is_absolute()
                      else CASE_ROOT / str(template_case)) / 'case.yaml'
        if not source_cfg.exists():
            print(f'template case has no case.yaml: {source_cfg}')
            return 2
    elif params:
        source_cfg = Path(params)
        if not source_cfg.exists():
            print(f'params file not found: {source_cfg}')
            return 2

    (case_dir / 'input').mkdir(parents=True, exist_ok=True)
    if source_cfg:
        text = source_cfg.read_text(encoding='utf-8')
        if 'case_id:' in text:
            import re
            text = re.sub(r'^case_id:.*$', f'case_id: {case_id}', text, count=1, flags=re.M)
        else:
            text = f'case_id: {case_id}\n' + text
        cfg = case_dir / 'case.yaml'
        cfg.write_text(text, encoding='utf-8')
    else:
        cfg = _write_case(case_dir, TEMPLATE, case_id)

    target = case_dir / 'input' / 'geom.ntop'
    source_nb = Path(notebook) if notebook else None
    if source_nb is not None:
        if not source_nb.exists():
            print(f'notebook not found: {source_nb}')
            return 2
        shutil.copy2(source_nb, target)
        print(f'notebook  : {target}  ({source_nb.name})')
    elif template_case:
        old = (Path(template_case) if Path(template_case).is_absolute()
               else CASE_ROOT / str(template_case)) / 'input' / 'geom.ntop'
        if old.exists():
            shutil.copy2(old, target)
            print(f'notebook  : {target}  (copied from {old.parent.parent.name})')
    elif target.exists():
        print(f'notebook  : {target}  (already there)')
    else:
        print('notebook  : put your bodies-only .ntop at', target)
    print('params    :', cfg)
    if not DEFAULT_CHAIN.exists():
        print('warning   : missing', DEFAULT_CHAIN)
    try:
        shown = case_dir.name if case_dir.parent == CASE_ROOT else case_dir
    except (ValueError, AttributeError):
        shown = case_dir
    print('\nnext: python run.py --case', shown)
    return 0
