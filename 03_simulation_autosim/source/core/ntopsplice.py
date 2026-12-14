"""Graft the downstream CFD chain of the full template onto a geometry-only notebook.

``模型案例.ntop`` is the complete pipeline (232 blocks): implicit bodies ->
surface mesh -> remesh -> volume mesh -> FE mesh -> CFD export.  ``模型案例2.ntop``
is a *bodies only* notebook (86 blocks) built in the nTop GUI.

The user edits geometry in nTop and re-exports the bodies notebook; this module
copies the missing downstream blocks (with their literal values) from the donor
notebook into the target one, rewires the root group and injects the mesh
parameters.  Nothing else is touched: the notebook still loads in nTop and can
be reviewed by hand.

Block ids are global inside a notebook and ``模型案例2`` was derived from
``模型案例`` by deleting blocks, so the donor ids never collide with the target
ids that remained.

The CFD *boundary* branch (inlet/outlet/wall/heat-face selectors) is
deliberately not imported: this project defines all boundary conditions in
Fluent (see README), so the export blocks get an empty boundary list.
"""
from __future__ import annotations

import json
from pathlib import Path

from .ntopio import Notebook

ROOT_ID_CANDIDATES = (100,)


# --------------------------------------------------------------- graph utils
def _nodes(fn: dict) -> dict[int, dict]:
    return {int(n['id']): n for n in fn['code']}


def _inputs(node: dict) -> list[int]:
    out = []
    for inp in node.get('inputs') or []:
        iid = inp.get('instanceId')
        if isinstance(iid, int) and iid > 0:
            out.append(iid)
    return out


def closure(fn: dict, starts, stop_ids=(), skip_children=()) -> list[int]:
    """Nodes reachable from ``starts`` (donor order preserved, deps first)."""
    nodes = _nodes(fn)
    order: list[int] = []
    seen: set[int] = set()

    def walk(nid: int):
        if nid in seen or nid in stop_ids or nid not in nodes:
            return
        seen.add(nid)
        if nid in skip_children:      # imported, but its inputs stay behind
            order.append(nid)
            return
        for dep in _inputs(nodes[nid]):
            walk(dep)
        order.append(nid)

    for s in starts:
        walk(int(s))
    return order


def _root(fn: dict) -> dict:
    nodes = _nodes(fn)
    for cand in ROOT_ID_CANDIDATES:
        if cand in nodes:
            return nodes[cand]
    for node in fn['code']:
        if str(node.get('func', '')).startswith('core.group'):
            return node
    raise KeyError('root group block not found')


def _name_set(fn: dict) -> set[str]:
    return {n.get('name', '') for n in fn['code']}


def eval_node_count(fn: dict) -> int:
    """How many *blocks* (not literals) a full evaluation has to run.

    Used only to size the progress bar in the nTop stage: ntopcl logs one
    ``<block> complete`` line per evaluated block.
    """
    nodes = _nodes(fn)
    starts = [i.get('instanceId') for i in _root(fn).get('inputs') or []
              if isinstance(i.get('instanceId'), int)]
    return sum(1 for nid in closure(fn, starts) if str(nodes.get(nid, {}).get('func') or ''))


# ------------------------------------------------------------ parameter wiring
class Chain:
    """Locate mesh parameters from the chain structure (never by hardcoded id)."""

    def __init__(self, fn: dict):
        self.nodes = _nodes(fn)
        self.implicit_mesh = self._by_func('implicit_to_mesh')
        self.remesh = self._by_func('vki_remesh_surfmesh')
        self.volume = self._by_func('vki_volume_mesh')
        self.fe = self._by_func('fe_volume_mesh')
        self.export = self._by_func('export_cfd_mesh')

    def _by_func(self, prefix: str) -> list[dict]:
        return [n for n in self.nodes.values()
                if str(n.get('func', '')).startswith(prefix)]

    # -- input id helpers -------------------------------------------------
    def _arg(self, node: dict, idx: int) -> int | None:
        inputs = node.get('inputs') or []
        if idx >= len(inputs):
            return None
        iid = inputs[idx].get('instanceId')
        return int(iid) if isinstance(iid, int) and iid > 0 else None

    def _link(self, node: dict, idx: int, new_id: int) -> None:
        inputs = node['inputs']
        while len(inputs) <= idx:
            inputs.append({'instanceId': 0,
                           'meta': {'expression': '', 'is_default': False, 'name': ''},
                           'modelInputIdx': -1, 'propchain': []})
        inputs[idx]['instanceId'] = int(new_id)

    # -- parameter slots --------------------------------------------------
    def tolerance_slots(self) -> list[tuple[dict, int]]:
        return [(n, 1) for n in self.implicit_mesh]

    def min_feature_slots(self) -> list[tuple[dict, int]]:
        return [(n, 2) for n in self.implicit_mesh]

    def remesh_edge_slots(self) -> list[tuple[dict, int]]:
        return [(n, 1) for n in self.remesh]

    def remesh_growth_slots(self) -> list[tuple[dict, int]]:
        return [(n, 4) for n in self.remesh]

    def remesh_min_edge_slots(self) -> list[tuple[dict, int]]:
        return [(n, 6) for n in self.remesh]

    def remesh_min_feature_slots(self) -> list[tuple[dict, int]]:
        return [(n, 8) for n in self.remesh]

    def volume_edge_slots(self) -> list[tuple[dict, int]]:
        return [(n, 1) for n in self.volume]

    def volume_growth_slots(self) -> list[tuple[dict, int]]:
        return [(n, 2) for n in self.volume]

    def export_path_slots(self) -> list[tuple[dict, int]]:
        return [(n, 0) for n in self.export]

    def export_unit_slots(self) -> list[tuple[dict, int]]:
        return [(n, 2) for n in self.export]

    def export_boundary_slots(self) -> list[tuple[dict, int]]:
        return [(n, 3) for n in self.export]


def _set_real(literals: dict[int, dict], nid: int, metres: float | None = None,
              value: float | None = None) -> None:
    ent = literals.get(nid)
    if ent is None:
        raise KeyError(f'literal {nid} missing from notebook')
    if ent['type'] != 'real':
        raise TypeError(f'literal {nid} is {ent["type"]}, expected real')
    if metres is not None:
        ent['value']['val'] = float(metres)
    if value is not None:
        ent['value']['val'] = float(value)


def apply_mesh_params(fn: dict, literals: list[dict], params: dict,
                      node_filter=None) -> dict:
    """Inject mesh parameters; every length in ``params`` is millimetres.

    ``node_filter`` restricts the update to one branch of the notebook so the
    solid and fluid chains can carry different sizes.
    """
    to_m = 1e-3
    by_id = {int(e['id']): e for e in literals if str(e.get('id', '')).isdigit()}
    chain = Chain(fn)
    tol = float(params['tolerance_mm'])
    min_mm = float(params.get('min_mm', tol * 0.2))
    edge = float(params.get('edge_length_mm', tol))
    growth = float(params.get('growth', 1.5))
    remesh_edge = float(params.get('remesh_edge_mm', edge))
    remesh_growth = float(params.get('remesh_growth', growth))
    volume_edge = float(params.get('volume_edge_mm', edge))
    volume_growth = float(params.get('volume_growth', growth))
    min_edge = params.get('min_edge_mm', min_mm)
    min_mesh_feature = params.get('min_feature_mm', min_mm)

    touched = []

    def put(slots, val_m=None, val=None):
        for node, idx in slots:
            if node_filter is not None and int(node['id']) not in node_filter:
                continue
            nid = chain._arg(node, idx)
            if nid is None:
                continue
            _set_real(by_id, nid, metres=val_m, value=val)
            touched.append(nid)

    put(chain.tolerance_slots(), tol * to_m)                 # Mesh from Implicit: Tolerance
    put(chain.min_feature_slots(), min_mesh_feature * to_m)  # Mesh from Implicit: Min feature size
    put(chain.remesh_edge_slots(), remesh_edge * to_m)       # Remesh Surface: edge length
    put(chain.remesh_growth_slots(), val=remesh_growth)      # Remesh Surface: growth rate
    if min_edge is not None:
        put(chain.remesh_min_edge_slots(), min_edge * to_m)  # Remesh Surface: min edge length
    if min_mesh_feature is not None:
        put(chain.remesh_min_feature_slots(), min_mesh_feature * to_m)
    put(chain.volume_edge_slots(), volume_edge * to_m)       # Volume Mesh: edge length
    put(chain.volume_growth_slots(), val=volume_growth)      # Volume Mesh: growth rate

    # unit enums -> millimetres
    for node, idx in chain.export_unit_slots():
        if node_filter is not None and int(node['id']) not in node_filter:
            continue
        nid = chain._arg(node, idx)
        if nid and nid in by_id:
            by_id[nid]['value'] = {'id': 'mm'}
            touched.append(nid)

    return {'touched': sorted(set(touched)),
            'values': {'tolerance_mm': tol, 'min_mm': min_mm,
                       'remesh_edge_mm': remesh_edge, 'remesh_growth': remesh_growth,
                       'volume_edge_mm': volume_edge, 'volume_growth': volume_growth},
            'chains': {'implicit_mesh': len(chain.implicit_mesh),
                       'remesh': len(chain.remesh),
                       'volume': len(chain.volume),
                       'fe': len(chain.fe),
                       'export': len(chain.export)}}


def set_cell_size(fn: dict, literals: list[dict], size_mm) -> list[int]:
    """Set the unit-cell size of every rectangular lattice (vector literal, metres)."""
    size = [float(v) for v in (size_mm if isinstance(size_mm, (list, tuple)) else [size_mm] * 3)]
    if len(size) == 1:
        size = size * 3
    by_id = {int(e['id']): e for e in literals if str(e.get('id', '')).isdigit()}
    nodes = _nodes(fn)
    touched = []
    for nid, node in nodes.items():
        if not str(node.get('func') or '').startswith('rectangular_volume_lattice'):
            continue
        for inp in node.get('inputs') or []:
            iid = inp.get('instanceId')
            ent = by_id.get(iid) if isinstance(iid, int) else None
            if ent is None or ent.get('type') != 'vector':
                continue
            ent['value'].setdefault('units', {'length': 1})
            ent['value']['value'] = [{'isFinite': True, 'val': v * 1e-3} for v in size]
            touched.append(int(iid))
    return sorted(set(touched))


def set_export_paths(fn: dict, literals: list[dict], out_dir: str,
                     names: dict | None = None) -> list[dict]:
    """Point every export block at ``out_dir``.

    ``names`` optionally maps the export role (``fluid``/``solid``) or the donor
    file name to the name that should be written (e.g. ``m3-fluidmesh.msh``).
    """
    to = Path(out_dir)
    by_id = {int(e['id']): e for e in literals if str(e.get('id', '')).isdigit()}
    chain = Chain(fn)
    out = []
    for node, idx in chain.export_path_slots():
        nid = chain._arg(node, idx)
        if not nid or nid not in by_id:
            continue
        current = str(by_id[nid]['value'].get('val') or '')
        name = Path(current.replace('\\', '/')).name or f'export{node["id"]}.msh'
        if not name.lower().endswith('.msh'):
            name = f'{name}.msh'
        override = (names or {}).get(_role_of(name)) or (names or {}).get(name)
        if override:
            name = str(override)
        target = to / name
        by_id[nid]['value'] = {'val': str(target).replace('\\', '/')}
        out.append({'export_node': int(node['id']), 'path_literal': nid, 'name': name,
                    'role': _role_of(name), 'fe_mesh': chain._arg(node, 1), 'path': str(target)})
    return out


def clear_boundaries(fn: dict, literals: list[dict]) -> list[int]:
    """Drop CFD boundary lists so the mesh exports bare cell zones only."""
    chain = Chain(fn)
    nodes = _nodes(fn)
    dropped = []
    for node, idx in chain.export_boundary_slots():
        nid = chain._arg(node, idx)
        if not nid or nid not in nodes:
            continue
        lst = nodes[nid]
        if lst.get('inputs'):
            dropped.append(nid)
        lst['inputs'] = []
    return dropped


# ------------------------------------------------------------------ boundaries
BOUNDARY_FUNC = 'cfd_boundary_on_fe_mesh'
BOUNDARY_KIND = {1: 'wall', 3: 'outlet', 7: 'inlet'}


def _lit_by_id(literals) -> dict[int, dict]:
    return {int(e['id']): e for e in literals if str(e.get('id', '')).isdigit()}


def _input_id(node: dict, idx: int):
    inputs = node.get('inputs') or []
    if idx >= len(inputs):
        return None
    iid = inputs[idx].get('instanceId')
    return int(iid) if isinstance(iid, int) and iid > 0 else None


def _lit_val(lits: dict, nid, key):
    ent = lits.get(nid) if isinstance(nid, int) else None
    if not ent:
        return None
    val = ent.get('value')
    return val.get(key) if isinstance(val, dict) else None


def _walk_up(nodes: dict, start, pred, limit: int = 16):
    """Follow input 0 until ``pred(node)`` matches; returns that node id or None."""
    nid, seen = start, set()
    while isinstance(nid, int) and nid > 0 and nid in nodes and nid not in seen:
        seen.add(nid)
        if pred(nodes[nid]):
            return nid
        nid = _input_id(nodes[nid], 0)
        if len(seen) > limit:
            break
    return None


def _upstream_ids(nodes: dict, start, limit: int = 12) -> list[int]:
    """``start`` plus everything its input 0 chain reaches (data dependencies)."""
    out, nid, seen = [], start, set()
    while isinstance(nid, int) and nid > 0 and nid in nodes and nid not in seen:
        seen.add(nid)
        out.append(nid)
        if len(out) > limit:
            break
        nid = _input_id(nodes[nid], 0)
    return out


def _is_var(node: dict) -> bool:
    return str(node.get('func') or '').startswith('core.var')


def _is_fe_mesh_var(node: dict) -> bool:
    return str(node.get('func') or '').startswith('core.var<fe_mesh')


def _is_fe_mesh_node(node: dict) -> bool:
    """A FE mesh producer: either the ``core.var<fe_mesh>`` wrapper or the block."""
    return _is_fe_mesh_var(node) or str(node.get('func') or '').startswith('fe_volume_mesh')


def _is_boundary_var(node: dict) -> bool:
    return str(node.get('func') or '').startswith('core.var<cfd_boundary')


def boundary_entries(fn: dict, literals) -> list[dict]:
    """Every CFD boundary in the notebook, with owner FE mesh and zone name."""
    nodes = _nodes(fn)
    lits = _lit_by_id(literals)
    var_by_block = {}
    for node in nodes.values():
        if _is_boundary_var(node):
            bid = _input_id(node, 0)
            if bid:
                var_by_block[bid] = node
    out = []
    for nid, node in sorted(nodes.items()):
        if not str(node.get('func') or '').startswith(BOUNDARY_FUNC):
            continue
        kind = _lit_val(lits, _input_id(node, 1), 'enum')
        name = _lit_val(lits, _input_id(node, 2), 'string') or f'boundary_{nid}'
        var = var_by_block.get(nid)
        # ids between the boundary and the FE mesh it reads, so a boundary wired
        # straight into the FE mesh block (no core.var in between) still groups right
        up, nid_up, seen = [], _input_id(node, 0), set()
        while isinstance(nid_up, int) and nid_up > 0 and nid_up in nodes and nid_up not in seen:
            seen.add(nid_up)
            up.append(nid_up)
            if _is_fe_mesh_node(nodes[nid_up]):
                break
            nid_up = _input_id(nodes[nid_up], 0)
            if len(up) > 12:
                break
        out.append({'block': nid, 'var': int(var['id']) if var else None,
                    'var_name': str((var or {}).get('name') or ''),
                    'name': str(name), 'kind': kind,
                    'kind_name': BOUNDARY_KIND.get(kind, 'wall'),
                    'fe_mesh': _walk_up(nodes, _input_id(node, 0), _is_fe_mesh_node),
                    'upstream': up,
                    'text_literal': _input_id(node, 2),
                    'enum_literal': _input_id(node, 1)})
    return out


def rename_boundaries(literals, entries, rename: dict | None = None) -> list[str]:
    """Give every boundary a short zone name (default: its core.var name)."""
    lits = _lit_by_id(literals)
    done = []
    for e in entries:
        new = (rename or {}).get(e['name']) or e.get('var_name') or e['name']
        ent = lits.get(e.get('text_literal'))
        if not ent or not new:
            continue
        ent['value'] = {'string': new}
        done.append(f"{e['name']} -> {new}")
    return done


def add_boundary_chain(target, donor, out, rename: dict | None = None,
                       wire: bool = True) -> dict:
    """Copy the donor CFD boundary blocks into ``target`` (cached mesh untouched).

    The user reviews/adjusts these blocks in the nTop GUI; ids of the notebook
    already present in ``target`` (FE meshes, bodies) are reused, never copied.
    With ``wire`` (default) the boundary lists of the export blocks are filled in
    right away, so a single evaluation exports fluid+solid with their zones.
    """
    tgt, don = Notebook.load(target), Notebook.load(donor)
    tfn, tlits = tgt.fn(), tgt.literals()
    dfn, dlits = don.fn(), don.literals()
    entries = boundary_entries(dfn, dlits)
    if not entries:
        raise ValueError(f'no {BOUNDARY_FUNC} blocks in {Path(donor).name}')
    starts = [e['var'] or e['block'] for e in entries]
    t_ids = {int(n['id']) for n in tfn['code']}
    order = [nid for nid in closure(dfn, starts, stop_ids=t_ids) if nid not in t_ids]

    dn = _nodes(dfn)
    names = _name_set(tfn)
    for nid in order:
        node = json.loads(json.dumps(dn[nid]))
        name = node.get('name', '')
        if name in names:
            base, k = f'{name}_bv', 2
            name = base
            while name in names:
                name, k = f'{base}{k}', k + 1
        names.add(name)
        node['name'] = name
        tfn['code'].append(node)

    d_lits, t_lit_ids = _lit_by_id(dlits), {int(e['id']) for e in tlits
                                          if str(e.get('id', '')).isdigit()}
    added_lits = []
    for nid in order:
        ent = d_lits.get(nid)
        if ent is None or nid in t_lit_ids:
            continue
        tlits.append(json.loads(json.dumps(ent)))
        added_lits.append(nid)

    t_nodes = _nodes(tfn)
    t_entries = [e for e in boundary_entries(tfn, tlits)
                 if e['block'] in order or e['var'] in order]
    renamed = rename_boundaries(tlits, t_entries, rename)
    plan = auto_wire_boundaries(tfn, tlits) if wire else {'exports': [], 'unassigned': [],
                                                          'wired': []}

    troot = _root(tfn)
    have = {int(i['instanceId']) for i in troot.get('inputs') or []
            if isinstance(i.get('instanceId'), int)}
    added_root = []
    for sid in starts:                       # vars first: they show up by name in the GUI
        if isinstance(sid, int) and sid in order and sid not in have:
            troot['inputs'].append({'instanceId': sid,
                                    'meta': {'expression': '', 'is_default': False, 'name': ''},
                                    'modelInputIdx': -1, 'propchain': []})
            have.add(sid)
            added_root.append(sid)

    tgt.set_fn(tfn)
    tgt.set_literals(tlits)
    tgt.save(out)
    info = {'target': str(target), 'donor': str(donor),
            'imported_nodes': order, 'added_literals': added_lits,
            'added_root': added_root, 'renamed': renamed,
            'nodes': len(tfn['code'])}
    info['boundaries'] = [{'name': e['name'], 'kind': e['kind_name'],
                           'block': e['block'], 'var': e['var'],
                           'fe_mesh': e['fe_mesh']} for e in t_entries]
    info['boundary_groups'] = plan['exports']
    info['boundaries_wired'] = [w['export_node'] for w in plan['wired']]
    info['unassigned_boundaries'] = plan['unassigned']
    info['bytes'] = Path(out).stat().st_size
    return info


def wire_boundary_lists(fn: dict, exports: dict) -> list[dict]:
    """Attach boundary lists to export blocks: ``{export_node_id: [boundary ids]}``."""
    nodes = _nodes(fn)
    chain = Chain(fn)
    wired = []
    for node in chain.export:
        nid = int(node['id'])
        if nid not in exports:
            continue
        lst_id = chain._arg(node, 3)
        if not lst_id or lst_id not in nodes:
            continue
        ids = [int(x) for x in exports[nid] if int(x) in nodes]
        nodes[lst_id]['inputs'] = [
            {'instanceId': i, 'meta': {'expression': '', 'is_default': False, 'name': ''},
             'modelInputIdx': -1, 'propchain': []} for i in ids]
        wired.append({'export_node': nid, 'list': lst_id, 'boundaries': ids})
    return wired


def assign_boundaries(fn: dict, literals) -> dict:
    """Group every CFD boundary onto the export block whose FE mesh it belongs to.

    This mirrors how the reviewer thinks about the setup: the zones attached to the
    liquid FE mesh (inlet / outlets / fluid-wall) are exported with the fluid mesh,
    the ones attached to the solid FE mesh (heat / solid-wall) with the solid mesh.
    """
    nodes = _nodes(fn)
    lits = _lit_by_id(literals)
    chain = Chain(fn)
    entries = boundary_entries(fn, literals)
    exports, assigned = [], set()
    for node in chain.export:
        eid = int(node['id'])
        path = str(_lit_val(lits, chain._arg(node, 0), 'val') or '').replace('\\', '/')
        name = Path(path).name or f'export_{eid}.msh'
        role = _role_of(name) or _role_of(str(node.get('name') or ''))
        fe_mesh = chain._arg(node, 1)
        owner = set(_upstream_ids(nodes, fe_mesh))
        members = [e for e in entries
                   if owner & set(e.get('upstream') or []) or e.get('fe_mesh') in owner]
        if not members:                      # unknown owner: fall back to zone names
            solidish = ('heat', 'solid-wall')
            members = [e for e in entries
                       if (e['name'] in solidish) == (role == 'solid')]
        for e in members:
            assigned.add(e['block'])
        exports.append({'export_node': eid, 'role': role, 'name': name, 'path': path,
                        'fe_mesh': fe_mesh,
                        'boundaries': [{'block': e['block'], 'var': e['var'],
                                        'name': e['name'], 'kind': e['kind_name']}
                                       for e in members]})
    unassigned = [{'block': e['block'], 'name': e['name'], 'kind': e['kind_name']}
                  for e in entries if e['block'] not in assigned]
    return {'exports': exports, 'unassigned': unassigned}


def auto_wire_boundaries(fn: dict, literals) -> dict:
    """``assign_boundaries`` + attach the resulting lists to the export blocks."""
    plan = assign_boundaries(fn, literals)
    plan['wired'] = wire_boundary_lists(
        fn, {e['export_node']: [b['block'] for b in e['boundaries']] for e in plan['exports']})
    return plan


# --------------------------------------------------------------------- splice
def _upstream_implicit(nodes: dict, start: int, lit_ids: set) -> tuple:
    """Follow data inputs upstream from an export block to its implicit_to_mesh.

    Returns ``(implicit_node_id, geometry_node_id)`` or ``(None, None)``.
    """
    nid, seen = int(start), set()
    while nid in nodes and nid not in seen:
        seen.add(nid)
        node = nodes[nid]
        func = str(node.get('func') or '')
        ins = [i.get('instanceId') for i in node.get('inputs') or []
               if isinstance(i.get('instanceId'), int)]
        if func.startswith('implicit_to_mesh'):
            return nid, (ins[0] if ins else None)
        nxt = next((i for i in ins if i > 0 and i not in lit_ids), None)
        if nxt is None:
            return None, None
        nid = nxt
    return None, None


def _role_of(name: str) -> str:
    low = str(name).lower()
    if 'fluid' in low or 'liquid' in low:
        return 'fluid'
    if 'solid' in low:
        return 'solid'
    return 'other'


def _body_candidates(nodes: dict) -> list:
    out = []
    for node in nodes.values():
        if str(node.get('type') or '') in ('implicit_body', 'lattice_body') or \
                str(node.get('func') or '').startswith(
                    ('boolean_', 'rectangular_volume_lattice', 'periodic_lattice_body')):
            out.append(str(node.get('name') or node.get('id')))
    return sorted(set(out))


def _role_params(mesh: dict | None, role: str) -> dict:
    """Global mesh settings with an optional ``mesh.<role>`` override block."""
    out = {k: v for k, v in (mesh or {}).items() if k not in ('fluid', 'solid')}
    sub = (mesh or {}).get(role)
    if isinstance(sub, dict):
        out.update(sub)
    return out


def _chain_members(nodes: dict, export_node: int, implicit_id: int,
                   lit_ids: set, skip_ids) -> set:
    """Node ids on the path export -> ... -> implicit_to_mesh (inclusive)."""
    seen, stack, out = set(), [int(export_node)], set()
    while stack:
        nid = stack.pop()
        if nid in seen or nid not in nodes or nid in lit_ids or nid in skip_ids:
            continue
        seen.add(nid)
        out.add(nid)
        if nid == int(implicit_id):
            continue                     # stop: do not walk into the geometry
        for inp in nodes[nid].get('inputs') or []:
            iid = inp.get('instanceId')
            if isinstance(iid, int) and iid > 0:
                stack.append(iid)
    return out


def splice(target: str | Path, donor: str | Path, out: str | Path,
           mesh: dict | None = None, export_dir: str | None = None,
           export_nodes=None, cell_size_mm=None,
           fluid_body: str | None = None, solid_body: str | None = None,
           export_names: dict | None = None) -> dict:
    """Write ``out`` = target geometry + donor mesh/export chain.

    The mesh chain is rebound onto implicit bodies *of the target notebook*, so
    the same donor chain works for any body layout: ``fluid_body``/``solid_body``
    name the target bodies explicitly, otherwise the block is matched by name
    and finally by node id.
    """
    tgt = Notebook.load(target)
    don = Notebook.load(donor)
    tfn, tlits = tgt.fn(), tgt.literals()
    dfn, dlits = don.fn(), don.literals()

    t_ids = {int(n['id']) for n in tfn['code']}
    t_lit_ids = {int(e['id']) for e in tlits if str(e.get('id', '')).isdigit()}
    t_orig_code = _nodes(tfn)
    t_orig_lits = {int(e['id']): e for e in tlits if str(e.get('id', '')).isdigit()}
    d_lit_ids = {int(e['id']) for e in dlits if str(e.get('id', '')).isdigit()}

    # Nodes whose inputs must NOT be followed: the boundary list blocks.
    don_chain = Chain(dfn)
    don_nodes = _nodes(dfn)
    d_lits = {int(e['id']): e for e in dlits if str(e.get('id', '')).isdigit()}
    list_ids = {don_chain._arg(n, 3) for n in don_chain.export}
    if export_nodes is None:
        droot_ids = {int(i['instanceId']) for i in _root(dfn).get('inputs') or []
                     if isinstance(i.get('instanceId'), int)}
        export_nodes = sorted(int(n['id']) for n in don_chain.export
                              if int(n['id']) in droot_ids)

    # ---- bind every export chain to a body of the *target* notebook ---------
    t_by_name = {str(n.get('name') or ''): int(n['id']) for n in tfn['code']}
    wanted = {'fluid': fluid_body, 'solid': solid_body}
    bindings, stop_ids = [], set(t_ids)
    for node in sorted(int(n['id']) for n in don_chain.export):
        if node not in export_nodes:
            continue
        ent = don_chain._arg(don_nodes[node], 0)
        lit = d_lits.get(ent if isinstance(ent, int) else -1)
        fname = Path(str(lit['value'].get('val') or '').replace('\\', '/')).name if lit else ''
        role = _role_of(fname or f'export{node}')
        impl, geo = _upstream_implicit(don_nodes, node, d_lit_ids)
        if impl is None or geo is None:
            continue
        donor_body = str(don_nodes.get(int(geo), {}).get('name') or '')
        want = wanted.get(role) or donor_body
        tid = t_by_name.get(want)
        if tid is None and int(geo) in t_ids:
            tid = int(geo)                       # same notebook family: ids still line up
        if tid is None:
            raise ValueError(
                f'export {node} ({fname or role}) needs body {want!r} in '
                f'{Path(target).name}; available bodies: {_body_candidates(_nodes(tfn))}')
        stop_ids.add(tid)
        bindings.append({'export_node': node, 'role': role, 'file': fname,
                         'explicit': bool(wanted.get(role)), 'donor_implicit': impl,
                         'donor_body': donor_body, 'target_body': want,
                         'target_node': tid})

    # ---- mesh sizes: global defaults, optionally overridden per body ----------
    mesh_reports = {}
    if mesh:
        if bindings:
            for b in bindings:
                members = _chain_members(don_nodes, b['export_node'],
                                         b['donor_implicit'], d_lit_ids, list_ids)
                p_role = _role_params(mesh, b['role'])
                rep = apply_mesh_params(dfn, dlits, p_role, node_filter=members)
                rep['branch_nodes'] = sorted(members)
                mesh_reports[b['role']] = rep
        else:
            mesh_reports['all'] = apply_mesh_params(dfn, dlits, _role_params(mesh, ''))

    order = closure(dfn, export_nodes, stop_ids=stop_ids, skip_children=list_ids)
    order = [nid for nid in order if nid not in t_ids]

    names = _name_set(tfn)
    imported = []
    for nid in order:
        node = json.loads(json.dumps(don_nodes[nid]))
        name = node.get('name', '')
        if name in names:
            base = f'{name}_chain'
            name, k = base, 2
            while name in names:
                name, k = f'{base}{k}', k + 1
        names.add(name)
        node['name'] = name
        tfn['code'].append(node)
        imported.append(nid)

    # rebind the imported mesh chain onto the *target* bodies
    t_nodes = _nodes(tfn)
    for b in bindings:
        impl = t_nodes.get(b['donor_implicit'])
        if impl is None:
            continue
        inputs = impl.setdefault('inputs', [])
        if not inputs:
            continue
        inputs[0]['instanceId'] = int(b['target_node'])
        inputs[0].setdefault('meta', {})['name'] = b['target_body']
        b['rebound'] = True

    # literal values for the imported ids
    added_lits, conflicts = [], []
    for nid in imported:
        ent = d_lits.get(nid)
        if ent is None:
            continue
        if nid in t_lit_ids:
            mine = next(e for e in tlits if str(e.get('id', '')) == str(nid))
            if mine.get('value') != ent.get('value'):
                conflicts.append(nid)
            continue
        tlits.append(json.loads(json.dumps(ent)))
        added_lits.append(nid)

    # A donor literal whose id already exists in the target notebook is filtered
    # out above (it is in t_ids), so imported nodes keep pointing at that id.
    # When the target instance has a different value/type this silently corrupts
    # the imported inputs (e.g. a real literal reaching a permutation_enum input).
    # Clone the donor literal under a fresh id and redirect the imported inputs.
    t_imported = _nodes(tfn)
    used_ids = ({int(n['id']) for n in tfn['code']} |
                {int(e['id']) for e in tlits if str(e.get('id', '')).isdigit()})
    next_id = (max(used_ids) + 1) if used_ids else 1
    remaps: dict[int, int] = {}
    for nid in imported:
        node = t_imported.get(int(nid))
        if node is None:
            continue
        for inp in node.get('inputs') or []:
            iid = inp.get('instanceId')
            if not isinstance(iid, int) or iid <= 0 or iid not in d_lits:
                continue
            if iid not in t_orig_code:
                continue
            leaf = t_orig_lits.get(iid)
            donor_leaf = d_lits[iid]
            if (leaf is not None
                    and leaf.get('type') == donor_leaf.get('type')
                    and leaf.get('value') == donor_leaf.get('value')):
                continue
            new = remaps.get(iid)
            if new is None:
                new = next_id
                next_id += 1
                remaps[iid] = new
                clone = json.loads(json.dumps(don_nodes[iid]))
                clone['id'] = new
                tfn['code'].append(clone)
                leaf_clone = json.loads(json.dumps(donor_leaf))
                leaf_clone['id'] = str(new)
                tlits.append(leaf_clone)
                added_lits.append(new)
            inp['instanceId'] = new

    # root group: donor order, only the imported ids
    droot = _root(dfn)
    troot = _root(tfn)
    have = {int(i['instanceId']) for i in troot.get('inputs') or []
            if isinstance(i.get('instanceId'), int)}
    added_root = []
    for inp in droot.get('inputs') or []:
        iid = inp.get('instanceId')
        if isinstance(iid, int) and iid in imported and iid not in have:
            troot['inputs'].append(json.loads(json.dumps(inp)))
            have.add(iid)
            added_root.append(iid)
    for node in export_nodes:                    # safety: exports always evaluate
        if node not in have:
            troot['inputs'].append({'instanceId': int(node),
                                    'meta': {'expression': '', 'is_default': False, 'name': ''},
                                    'modelInputIdx': -1, 'propchain': []})
            have.add(node)
            added_root.append(int(node))

    dropped = clear_boundaries(tfn, tlits)

    info = {'target': str(target), 'donor': str(donor),
            'imported_nodes': imported, 'added_literals': added_lits,
            'added_root': added_root, 'cleared_boundary_lists': dropped,
            'literal_conflicts': conflicts,
            'literal_remaps': {str(k): v for k, v in remaps.items()},
            'bindings': bindings,
            'eval_nodes': eval_node_count(tfn),
            'nodes': len(tfn['code'])}
    if cell_size_mm:
        info['cell_size_literals'] = set_cell_size(tfn, tlits, cell_size_mm)
    if mesh:
        info['mesh_params'] = mesh_reports
    if export_dir:
        info['exports'] = set_export_paths(tfn, tlits, export_dir, names=export_names)

    tgt.set_fn(tfn)
    tgt.set_literals(tlits)
    tgt.save(out)
    info['bytes'] = Path(out).stat().st_size
    info['sha256'] = _sha256(out)
    return info


def _sha256(path: str | Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()
