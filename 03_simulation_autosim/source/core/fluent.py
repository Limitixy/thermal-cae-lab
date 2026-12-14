"""Fluent driver for the auto-sim workflow.

Pipeline (all steps are plain Fluent TUI journals so they are reproducible and
can be re-run head-less or in the GUI):

    nTop VKI .msh  --(meshing mode)-->  native .msh.h5
    fluid.h5 + solid.h5 --(/file/append-mesh)--> combined.msh.h5
    combined.msh.h5 --(solver: scale mm->m, /mesh/polyhedra/convert-domain)-->
        tets -> polyhedra, then models / materials / BCs / reports / monitors
        --> case.cas.h5
    case.cas.h5 --(GUI mode journal)--> shows the 4 report-plot curves,
        iterates, writes case_solved.cas.h5 + .dat.h5, leaves the GUI open.

The prompt sequences below were probed against Fluent 2025 R2 (v252); the
comments document which prompt each answer belongs to.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import paths

SCALE = 0.001  # nTop VKI coordinates are mm, Fluent works in m
# Head-less Fluent (meshing / journal mode) is a console program; hide its console
# when AutoSim itself has no console (GUI started from pythonw).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def exe_of(params: dict) -> str:
    """Resolve the Fluent executable, tolerating a template path from another PC."""
    try:
        hint = (params.get("fluent") or {}).get("exe") or ""
    except AttributeError:
        hint = ""
    return str(paths.fluent(str(hint)))


def latest_trn(work) -> Path | None:
    files = sorted(Path(work).glob("fluent-*.trn"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def _write_journal(path: Path, lines) -> None:
    text = "\n".join(str(x) for x in lines) + "\n"
    path.write_text(text, encoding="ascii", errors="replace")


def run_journal(exe: str, lines, work, threads: int = 8, gui: bool = False,
                meshing: bool = False, timeout: float = 7200,
                name: str = "run") -> dict:
    """Run one Fluent journal and return timing/log/transcript paths."""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    jou = work / f"{name}.jou"
    _write_journal(jou, lines)
    log = work / f"{name}.log"
    cmd = [exe, "3ddp"]
    if meshing:
        cmd.append("-meshing")
    if not gui:
        cmd.append("-g")
    cmd.append(f"-t{int(threads)}")
    cmd += ["-i", str(jou)]
    t0 = time.time()
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        proc = subprocess.Popen(cmd, cwd=str(work), stdout=fh,
                                stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = -9
    trn = latest_trn(work)
    return {
        "seconds": round(time.time() - t0, 1),
        "exit": code,
        "journal": str(jou),
        "log": str(log),
        "transcript": str(trn) if trn else "",
    }


def _read(path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _popen_gui(exe: str, lines, work, threads: int = 8,
               name: str = "solve") -> dict:
    """Start a GUI Fluent journal and return immediately (no waiting)."""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    jou = work / f"{name}.jou"
    _write_journal(jou, lines)
    log = work / f"{name}.log"
    cmd = [exe, "3ddp", f"-t{int(threads)}", "-i", str(jou)]
    fh = open(log, "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(cmd, cwd=str(work), stdout=fh,
                            stderr=subprocess.STDOUT)
    return {"proc": proc, "log": str(log), "journal": str(jou), "work": work}


# --------------------------------------------------------------------------- #
# nTop VKI helpers
# --------------------------------------------------------------------------- #
_VKI_SECTION = re.compile(
    r"^\((13|10) \((\d+) ([0-9a-fA-F]+) ([0-9a-fA-F]+) ([0-9a-fA-F]+) "
    r"([0-9a-fA-F]+)\)\(")


def vki_parse(msh):
    """Stream one VKI ASCII .msh and return (zone_ids, face_areas_mm2).

    zone_ids: {zone_name: (zone_id, type)} from the trailing zone table.
    face_areas_mm2: {zone_id: summed triangle area (mm^2)}.
    Faces are 3 node ids in hex, 1-based into the node section.
    """
    zone_ids = {}
    faces = {}
    nodes = []
    cur = None
    with open(msh, "r", encoding="ascii", errors="replace") as fh:
        for raw in fh:
            if raw.startswith("("):
                s = raw.rstrip()
                m = _VKI_SECTION.match(s)
                if m:
                    if m.group(1) == "13":
                        cur = ("face", int(m.group(2)))
                        faces.setdefault(cur[1], [])
                    else:
                        cur = ("node", int(m.group(2)))
                    continue
                if s.startswith("(45 ("):
                    parts = s[5:].split(")")[0].split()
                    if len(parts) >= 3:
                        zone_ids[parts[-1]] = (int(parts[0]), parts[1])
                cur = None
                continue
            if cur is None:
                continue
            parts = raw.replace(")", " ").split()
            if not parts:
                continue
            if cur[0] == "node":
                nodes.append((float(parts[0]), float(parts[1]),
                              float(parts[2])))
            else:
                faces[cur[1]].append((int(parts[0], 16), int(parts[1], 16),
                                      int(parts[2], 16)))
    areas = {}
    for zid, tris in faces.items():
        total = 0.0
        for n1, n2, n3 in tris:
            try:
                p1, p2, p3 = nodes[n1 - 1], nodes[n2 - 1], nodes[n3 - 1]
            except IndexError:
                continue
            ux, uy, uz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
            vx, vy, vz = p3[0] - p1[0], p3[1] - p1[1], p3[2] - p1[2]
            cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            total += 0.5 * (cx * cx + cy * cy + cz * cz) ** 0.5
        areas[zid] = total
    return zone_ids, areas


def vki_zone_ids(msh) -> dict:
    return vki_parse(msh)[0]


def vki_zone_area_mm2(msh, zone_id: int) -> float:
    return vki_parse(msh)[1].get(int(zone_id), 0.0)


def inlet_area_m2(fluid_msh, zone_name="inlet") -> float | None:
    ids, areas = vki_parse(fluid_msh)
    if zone_name not in ids:
        return None
    return areas.get(ids[zone_name][0], 0.0) * 1e-6


# --------------------------------------------------------------------------- #
# meshing mode: VKI -> native H5 -> append
# --------------------------------------------------------------------------- #
def mesh_to_h5(exe: str, msh, h5, work, threads=8, timeout=1800) -> dict:
    lines = [
        f'/file/read-mesh "{Path(msh).as_posix()}"',
        f'/file/write-mesh "{Path(h5).with_suffix("").as_posix()}"',
        "/exit", "yes",
    ]
    res = run_journal(exe, lines, work, threads=threads, meshing=True,
                      timeout=timeout, name="mesh_h5_" + Path(msh).stem)
    res["h5"] = str(h5)
    return res


def append_h5(exe: str, fluid_h5, solid_h5, out_h5, work, threads=8,
              timeout=1800) -> dict:
    lines = [
        f'/file/read-mesh "{Path(fluid_h5).as_posix()}"',
        "/file/append-mesh",
        f'"{Path(solid_h5).as_posix()}"',
        "",  # answer "yes" to further files? no: empty ends the filename list
        f'/file/write-mesh "{Path(out_h5).with_suffix("").as_posix()}"',
        "/exit", "yes",
    ]
    res = run_journal(exe, lines, work, threads=threads, meshing=True,
                      timeout=timeout, name="mesh_append")
    res["h5"] = str(out_h5)
    return res


# --------------------------------------------------------------------------- #
# solver journal: polyhedra + setup
# --------------------------------------------------------------------------- #
def _blanks(n: int):
    return [""] * n


_CELL_COUNT = re.compile(
    r"^\s*(\d+)\s+\S*\s*cells?,\s+zone id:\s*(\d+)\s*$", re.M)
_ZONE_ROW = re.compile(
    r"^\s*(\d+)\s+(\S+)\s+(\S+)\s+(.+?)\s+(cell|face)\s*$")


def probe_zones(exe: str, mesh_h5, work, threads: int = 8,
                timeout: float = 3600) -> dict:
    """Read a mesh in Fluent and list its zones (ids, names, types, counts).

    Needed because the appended mesh may rename duplicate cell zones
    (e.g. both nTop FE meshes called 'solid-2' -> 'solid-2' and 'solid-2.15'),
    so the FE names from mesh_report.json are not enough to address them;
    cell counts (equal to the source .msh counts before polyhedra conversion)
    are used to tell the fluid cell zone from the solid one.
    """
    work = Path(work)
    lines = [f'/file/read-case "{Path(mesh_h5).as_posix()}"',
             "/define/boundary-conditions/list",
             "/exit", "yes"]
    info = run_journal(exe, lines, work, threads=threads, timeout=timeout,
                       name="zone_probe")
    text = _read(info.get("log", ""))
    counts = {int(zid): int(n) for n, zid in _CELL_COUNT.findall(text)}
    zones = []
    for ln in text.splitlines():
        m = _ZONE_ROW.match(ln)
        if not m:
            continue
        zid, name, ztype, _rest, kind = m.groups()
        zones.append({"id": int(zid), "name": name, "type": ztype,
                      "kind": kind, "count": counts.get(int(zid))})
    return {"seconds": info.get("seconds"), "exit": info.get("exit"),
            "log": info.get("log"), "transcript": info.get("transcript"),
            "zones": zones}


def setup_journal(cfg: dict, zones: dict, in_mesh_h5, case_out) -> list:
    """Build the solver journal: scale, polyhedra, models/BCs, reports, save."""
    fl = cfg.get("fluent") or {}
    mats = fl.get("materials") or {}
    fluid = mats.get("fluid") or {}
    solid = mats.get("solid") or {}
    bcs = fl.get("boundaries") or {}
    inlet = bcs.get("inlet") or {}
    outlets = bcs.get("outlets") or {}
    heat = bcs.get("heat_face") or {}
    reports = fl.get("reports") or {}
    solver = fl.get("solver") or {}

    # temperature_units: 'C' makes Fluent display/report temperature in °C (the
    # dialogs then ask for °C too, so the values below are fed converted).
    temp_units = str(fl.get("temperature_units") or "C").strip().upper()
    use_celsius = temp_units.startswith("C")

    fluid_db = "water-liquid"
    fluid_name = str(fluid.get("name") or fluid_db)
    solid_db = str(solid.get("name") or "copper")

    inlet_zones = list(inlet.get("zones") or [])
    outlet_zones = list(outlets.get("zones") or [])
    heat_zone = str(heat.get("zone") or "")

    # Inlet/outlet counts change with the geometry, so the volumetric flow is
    # split evenly over all inlets and every inlet/outlet zone gets its own BC.
    inlet_areas = zones.get("inlet_areas") or {}
    q_m3s = float(inlet.get("flow_l_min") or 0.0) / 60000.0
    q_each = q_m3s / max(1, len(inlet_zones))
    area_fallback = zones.get("inlet_area_m2") or 1.0e-4
    t_in_val = float(inlet.get("t_in_c") or 40.0) + (0.0 if use_celsius else 273.15)
    t_out_val = float(outlets.get("backflow_t_c") or 40.0) + (0.0 if use_celsius else 273.15)

    fluid_cell = zones["fluid_cell"]
    solid_cell = zones["solid_cell"]
    # Zone ids resolved by probe_zones(): ids survive duplicate nTop names and
    # make every dialog reference unambiguous.
    fluid_ref = zones.get("fluid_cell_id", fluid_cell)
    solid_ref = zones.get("solid_cell_id", solid_cell)
    zone_ids = zones.get("zone_ids") or {}

    def ref(name):
        return zone_ids.get(name, name)

    lines = []
    a = lines.append
    a(f'/file/read-case "{Path(in_mesh_h5).as_posix()}"')

    # display/report units: °C when temperature_units says so (all report files,
    # plots and dialogs then use °C)
    if use_celsius:
        a("/define/units/temperature c")

    # units: the combined VKI mesh is in mm -> scale to m
    a(f"/mesh/scale {SCALE} {SCALE} {SCALE}")
    a("/mesh/polyhedra/convert-domain")
    a("/mesh/check")

    # solid cell zone type + materials
    a(f"/mesh/modify-zones/zone-type {solid_ref} solid")
    a(f"/define/materials/copy solid {solid_db}")
    a(f"/define/materials/copy fluid {fluid_db}")
    a("/define/materials/change-create")
    a(fluid_db)
    a("" if fluid_name == fluid_db else fluid_name)  # rename prompt
    a("yes")                                     # change Density?
    a("constant")                                # new method
    a(str(float(fluid.get("density_kg_m3") or 1024.0)))
    a("yes")                                     # change Cp?
    a("constant")
    a(str(float(fluid.get("cp_j_kg_k") or 3960.0)))
    a("yes")                                     # change Thermal Conductivity?
    a("constant")
    a(str(float(fluid.get("thermal_conductivity_w_m_k") or 0.478)))
    a("yes")                                     # change Viscosity?
    a("constant")
    a(str(float(fluid.get("viscosity_kg_m_s") or 2.75e-3)))
    a("no")                                      # Molecular Weight
    a("no")                                      # Thermal Expansion Coefficient
    a("no")                                      # Speed of Sound
    if fluid_name != fluid_db:
        a("yes")  # 'Change/Create material and Overwrite <name>?' (rename only)

    # models
    a("/define/models/energy")
    a("yes")   # Enable energy model?
    a("no")    # Compute viscous energy work?
    a("no")    # Include pressure work?
    a("no")    # Include kinetic energy?
    a("yes")   # Include diffusion at inlets?
    a("/define/models/viscous/laminar")
    a("yes")

    # cell zones: solid -> copper, fluid -> pg25
    a(f"/define/boundary-conditions/solid {solid_ref}")
    a("yes")   # change material?
    a(solid_db)
    a("")
    lines.extend(_blanks(20))
    a(f"/define/boundary-conditions/fluid {fluid_ref}")
    a("yes")   # change material?
    a(fluid_name)
    lines.extend(_blanks(26))

    # velocity inlets (laminar + energy): defaults except v and T
    for z in inlet_zones:
        area = inlet_areas.get(z) or area_fallback
        v = q_each / area if area else q_each / area_fallback
        a(f"/define/boundary-conditions/velocity-inlet {ref(z)}")
        lines.extend(_blanks(5))
        a(f"{v:.6g}")     # Velocity Magnitude [m/s]
        lines.extend(_blanks(3))
        a(f"{t_in_val:.4f}")   # Temperature (in the active temperature unit)

    # pressure outlets: defaults except backflow temperature
    for z in outlet_zones:
        a(f"/define/boundary-conditions/pressure-outlet {ref(z)}")
        lines.extend(_blanks(4))
        a(f"{t_out_val:.4f}")   # Backflow Total Temperature (active unit)
        lines.extend(_blanks(6))

    # heat face: constant heat flux (skipped when no heating wall was detected)
    if heat_zone:
        a(f"/define/boundary-conditions/wall {ref(heat_zone)}")
        lines.extend(_blanks(7))
        a(f"{float(heat.get('heat_flux_w_m2') or 2e6):.6g}")  # Heat Flux [W/m^2]
        lines.extend(_blanks(10))

    # fluid/solid interface (auto pairing creates a coupled wall + shadow)
    if (fl.get("interface") or {}).get("auto_create", True):
        a("/define/mesh-interfaces/create")
        a("intf")
        a("")   # automatic pairing? [yes]

    # report definitions / files / plots (the report-file curves).  Definition
    # zones were already mapped to real zone names by _fluent_zones(); a
    # definition with no matching surface (e.g. heating face missing) is skipped.
    zmap = zones.get("zone_names") or {}
    allowed = set(zones.get("boundary_names") or [])
    defs = reports.get("definitions") or []
    resolved_defs = []
    for d in defs:
        name = str(d.get("name") or "report")
        field = str(d.get("field") or "pressure")
        if field == "static-pressure":
            field = "pressure"
        zs = []
        for z in (d.get("zones") or []):
            nz = zmap.get(str(z), str(z))
            if allowed and nz not in allowed:
                continue  # zone not present in this mesh (e.g. no heating face)
            if nz not in zs:
                zs.append(nz)
        if not zs:
            continue
        resolved_defs.append((name, field, zs))
    for name, field, zs in resolved_defs:
        a(f"/solve/report-definitions/add {name} surface-areaavg")
        a("surface-names")
        for z in zs:
            a(z)
        a("()")
        a("field")
        a(field)
        a("q")
    for name, _field, _zs in resolved_defs:
        a(f"/solve/report-plots/add {name}")
        a("report-defs")
        a(name)
        a("()")
        a("q")
        a(f"/solve/report-files/add {name}")
        a("report-defs")
        a(name)
        a("()")
        a("q")

    # residual monitors 1e-6 (continuity, x, y, z, energy for laminar+energy)
    rc = float(solver.get("residual_convergence") or 1.0e-6)
    a("/solve/monitors/residual/convergence-criteria")
    for _ in range(5):
        a(f"{rc:.1e}")

    a(f'/file/write-case "{Path(case_out).as_posix()}"')
    a("/exit")
    a("yes")
    return lines


def prepare_h5(cfg: dict, fluid_msh, solid_msh, out_dir, threads=8,
               timeout=7200) -> dict:
    """Meshing-mode step: VKI -> native H5 -> append -> combined.msh.h5."""
    exe = exe_of(cfg)
    work = Path(out_dir)
    work.mkdir(parents=True, exist_ok=True)
    fluid_h5 = work / "fluid.msh.h5"
    solid_h5 = work / "solid.msh.h5"
    combined = work / "combined.msh.h5"

    if not fluid_h5.exists() or fluid_h5.stat().st_size < 1024:
        r1 = mesh_to_h5(exe, fluid_msh, fluid_h5, work, threads, timeout)
    else:
        r1 = {"cached": True}
    if not solid_h5.exists() or solid_h5.stat().st_size < 1024:
        r2 = mesh_to_h5(exe, solid_msh, solid_h5, work, threads, timeout)
    else:
        r2 = {"cached": True}
    if not combined.exists() or combined.stat().st_size < 1024:
        r3 = append_h5(exe, fluid_h5, solid_h5, combined, work, threads, timeout)
    else:
        r3 = {"cached": True}
    return {
        "fluid_h5": str(fluid_h5), "solid_h5": str(solid_h5),
        "combined_h5": str(combined),
        "seconds": [r1.get("seconds"), r2.get("seconds"), r3.get("seconds")],
        "logs": [r1.get("log"), r2.get("log"), r3.get("log")],
    }


def norm_zone_name(name) -> str:
    """Normalise a zone name to its role for matching between the nTop review
    (which may name blocks 'inlet-face', 'outlet-face1', ...) and the Fluent
    params table (which uses 'inlet', 'outlet1', ...)."""
    s = re.sub(r"[^0-9a-z]", "", str(name or "").lower())
    return re.sub(r"face(?=\d|$)", "", s)


def match_zone_names(face_zones, required):
    """Map required zone names (from the params table) to actual mesh zones.

    Returns (name_to_id, zone_names, missing); zone_names maps the params name
    to the zone name that actually exists in the mesh (used for report
    definitions, whose zones must be real surface names).
    """
    by_exact = {}
    by_norm = {}
    for z in face_zones:
        by_exact.setdefault(str(z["name"]), z)
        by_norm.setdefault(norm_zone_name(z["name"]), []).append(z)
    name_to_id, zone_names, missing = {}, {}, []
    for n in required:
        zone = by_exact.get(str(n))
        if zone is None:
            cand = by_norm.get(norm_zone_name(n)) or []
            zone = cand[0] if len(cand) == 1 else None
        if zone is None:
            missing.append(n)
            continue
        name_to_id[n] = zone["id"]
        zone_names[n] = zone["name"]
    return name_to_id, zone_names, missing


def prepare_case(cfg: dict, zones: dict, combined_h5, out_dir, threads=8,
                 timeout=7200) -> dict:
    """Solver step: scale mm->m, tets->polyhedra, models/BCs/reports -> case."""
    exe = exe_of(cfg)
    work = Path(out_dir)
    work.mkdir(parents=True, exist_ok=True)
    case = work / "case.cas.h5"
    try:  # never let a stale case from an earlier run satisfy the check
        case.unlink()
    except OSError:
        pass

    # Probe the real zone table first: nTop's duplicate FE names are renamed by
    # the append (both meshes may call the cell zone 'solid-2'), so address the
    # zones by id.  Cell counts (equal to the source .msh counts, before the
    # polyhedra conversion) tell the fluid cell zone from the solid one.
    probe = probe_zones(exe, combined_h5, work, threads=threads,
                        timeout=min(timeout, 3600))
    cells = [z for z in probe["zones"] if z["kind"] == "cell"]
    faces = [z for z in probe["zones"] if z["kind"] == "face"]
    fluid = next((z for z in cells if zones.get("fluid_cells")
                  and z.get("count") == zones["fluid_cells"]), None)
    solid = next((z for z in cells if zones.get("solid_cells")
                  and z.get("count") == zones["solid_cells"]), None)
    if fluid is None:
        fluid = next((z for z in cells if z["name"] == zones.get("fluid_cell")), None)
    if solid is None:
        solid = next((z for z in cells if z["name"] == zones.get("solid_cell")), None)
    if fluid is None or solid is None or fluid["id"] == solid["id"]:
        raise RuntimeError(
            "cannot tell the fluid cell zone from the solid one in "
            + str(combined_h5) + ": "
            + ", ".join("%s(id %s, %s cells)" % (z["name"], z["id"], z.get("count"))
                        for z in cells))
    required = list(zones.get("required_boundaries") or [])
    name_to_id, zone_names, missing = match_zone_names(faces, required)
    if missing:
        raise RuntimeError(
            "the combined mesh has no boundary zone(s): "
            + ", ".join(missing)
            + ". Detected boundary zones: "
            + (", ".join(sorted(z["name"] for z in faces)) or "none")
            + ". Inlet/outlet/heating face are detected by zone type and name, "
              "so no fixed names or counts are required: add CFD Boundary blocks "
              "on the FE meshes in the nTop review window, evaluate the two "
              "export nodes to refresh the .msh files, then confirm in the "
              "review dialog and re-run; or set export.inject_boundaries: true "
              "in the nTop params table.")

    resolved = dict(zones)
    resolved["fluid_cell"] = fluid["name"]
    resolved["solid_cell"] = solid["name"]
    resolved["fluid_cell_id"] = fluid["id"]
    resolved["solid_cell_id"] = solid["id"]
    resolved["zone_ids"] = name_to_id
    resolved["zone_names"] = zone_names

    lines = setup_journal(cfg, resolved, combined_h5, case)
    r = run_journal(exe, lines, work, threads=threads, gui=False,
                    timeout=timeout, name="setup")
    if not case.exists() or case.stat().st_size < 1024:
        trn = _read(r.get("transcript", ""))
        tail = "\n".join(trn.splitlines()[-40:])
        raise RuntimeError("Fluent setup did not write the case:\n" + tail)
    return {"case": str(case), "bytes": case.stat().st_size,
            "seconds": r.get("seconds"),
            "transcript": r.get("transcript"), "log": r.get("log"),
            "zones": {"fluid_cell": fluid["name"],
                      "solid_cell": solid["name"],
                      "fluid_cell_id": fluid["id"],
                      "solid_cell_id": solid["id"],
                      "boundaries": {n: name_to_id[n] for n in required}}}


# --------------------------------------------------------------------------- #
# GUI solve
# --------------------------------------------------------------------------- #
def solve_journal(case_in, out_prefix, iterations=100, show_plots=True,
                  plots=()) -> list:
    """GUI solve journal.  Report plots are opened *after* a warm-up
    iteration: Fluent refuses to plot before any monitor data exists
    ('There is no data available for <plot>.'), and once created the
    plot windows keep updating while the solver iterates."""
    iters = max(int(iterations), 0)
    lines = [f'/file/read-case "{Path(case_in).as_posix()}"']
    lines.append("/solve/initialize/hyb-initialization")
    if iters > 0:
        lines.append("/solve/iterate 1")
        if show_plots and plots:
            lines.append("/solve/report-plots/plot")
            lines += list(plots)
            lines.append("()")
        if show_plots:
            lines.append("/solve/monitors/residual/plot")
            lines.append("yes")
    if iters > 1:
        lines.append(f"/solve/iterate {iters - 1}")
    lines.append(f'/file/write-case-data "{Path(out_prefix).as_posix()}"')
    return lines


def start_gui_solve(cfg: dict, case_in, out_prefix, iterations=100,
                    plots=(), threads=8) -> dict:
    exe = exe_of(cfg)
    work = Path(case_in).parent
    lines = solve_journal(case_in, out_prefix, iterations, plots=plots)
    return _popen_gui(exe, lines, work, threads=threads, name="solve_gui")


def wait_for(path, timeout=7200, poll=5.0) -> bool:
    path = Path(path)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if path.exists() and path.stat().st_size > 1024:
            return True
        time.sleep(poll)
    return False


# --------------------------------------------------------------------------- #
# residual parsing / report values
# --------------------------------------------------------------------------- #
def parse_residuals(transcript) -> dict:
    """Parse the iteration/residual table out of a Fluent transcript.

    Iteration lines look like ``  100  3.2e-02  3.6e-05 ... 0:00:56  100``.
    A plain token split is used on purpose: the original regex backtracked
    catastrophically on some transcript lines (the parser hung for minutes).
    """
    rows = []
    names = ["continuity", "x-velocity", "y-velocity", "z-velocity",
             "energy", "k", "omega", "time/iter"]
    for line in _read(transcript).splitlines():
        toks = line.split()
        if len(toks) < 3 or not toks[0].isdigit():
            continue
        vals = []
        for tok in toks[1:]:
            if not _is_float(tok):
                break
            vals.append(float(tok))
        if len(vals) < 2:
            continue
        rows.append((int(toks[0]), vals))
    series = {}
    for i, v in rows:
        for j, val in enumerate(v[:7]):
            series.setdefault(names[j], []).append(val)
    converged = "solution is converged" in _read(transcript).lower()
    return {
        "iterations": rows[-1][0] if rows else 0,
        "rows": len(rows),
        "series": series,
        "converged": converged,
        "last": dict(zip(names, rows[-1][1])) if rows else {},
    }


def read_report_values(work, names=()) -> dict:
    """Read Fluent report files (*.out) written during the solve."""
    out = {}
    for name in names:
        f = Path(work) / f"{name}.out"
        if not f.exists():
            continue
        vals = []
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            nums = [float(t) for t in line.replace(",", " ").split()
                    if _is_float(t)]
            if len(nums) == 2:  # "iteration value" rows only
                vals.append(nums[1])
        out[name] = vals
    return out


def _is_float(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False
