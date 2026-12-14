# thermal-cae-lab

**Runnable thermal / CFD / topology-optimization examples for metal additively manufactured cold plates.**

No license-locked software is required to run the demos. Clone, `pip install -r requirements.txt`, and you get a topology-optimized heat sink, a TPMS lattice generator, and a full simulation-automation codebase in under two minutes.

[![CI](https://github.com/Limitixy/thermal-cae-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/Limitixy/thermal-cae-lab/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

[中文说明](README.zh-CN.md) · [Index](INDEX.md) · [What is *not* here](INVENTORY.md)

<p align="center">
  <img src="topopt_result.png" width="420" alt="2D topology-optimised heat sink">
  <img src="03_simulation_autosim/figures/01_pipeline.png" width="420" alt="AutoSim 9-stage pipeline">
</p>

---

## Why this repo

Designing a copper cold plate for a 700 W-class chip means iterating geometry, mesh, and boundary conditions hundreds of times. Most of that work is invisible and unreproducible. This repo packages the **reusable core** of a real industrial workflow into small, inspectable pieces:

- a **2D SIMP + optimality-criteria topology optimizer** you can read in one sitting (density filter, adjoint sensitivity, volume constraint);
- a **TPMS lattice generator** (gyroid / diamond via SDF) with mid-plane visualization and porosity control;
- the **complete source of AutoSim**, a 9-stage nTop → Fluent automation pipeline, plus a prebuilt Windows portable build on [Releases](https://github.com/Limitixy/thermal-cae-lab/releases/tag/v1.1.0);
- **verification checklists** (geometry gates, numerical gates) distilled from production runs;
- a **5 MPa pressure-check** example with method notes and result figures.

Everything here is either runnable or directly reusable. Nothing here contains customer names, proprietary geometry, or personal data.

## What's inside

| Directory | What you get | Runtime |
|---|---|---|
| [`01_thermal_topology/`](01_thermal_topology/) | SIMP + OC heat-sink optimizer (80×40 Q4 elements, 100 iterations), density filter and adjoint sensitivity | <1 min |
| [`02_lattice_screening/`](02_lattice_screening/) | Gyroid/diamond SDF generator, porosity + area/volume metrics, mid-plane slice comparison | ~2 s |
| [`03_simulation_autosim/`](03_simulation_autosim/) | Full AutoSim source (56 files, 7.6k lines); Windows build on [Releases](https://github.com/Limitixy/thermal-cae-lab/releases/tag/v1.1.0) | GUI starts without nTop/Fluent |
| [`04_pressure_fea/`](04_pressure_fea/) | 5 MPa internal-pressure linear-elastic check: stress, displacement, fillet detail | figures |
| [`05_ai_workflow/`](05_ai_workflow/) | Multi-LLM orchestration notes, session statistics, reusable verification skills | docs |
| [`notes/`](notes/) | Engineering lessons: why geometry gates come before meshing, printability constraints | docs |

## Quick start

```bash
git clone https://github.com/Limitixy/thermal-cae-lab.git
cd thermal-cae-lab
pip install -r requirements.txt

# 1) topology optimization (writes topopt_result.png)
python 01_thermal_topology/topopt/simP_heat.py

# 2) TPMS lattice (writes slices.png + prints porosity / area ratio)
python 02_lattice_screening/gyroid_sdf.py
```

Both scripts are self-contained, deterministic, and run on CPU.

## Results you can reproduce

| Case | Setting | Result |
|---|---|---|
| 2D heat-sink topology | 3200 Q4 elements, 40 % volume fraction, 100 OC iterations | compliance **4.266e8 → 1.333e8 (−68.8 %)** |
| Gyroid lattice | 1 unit cell, 96³ samples, threshold for 50 % porosity | porosity **0.500**, area/volume **1.168** |
| Diamond lattice | same sampling | porosity **0.500**, area/volume **1.181** |

The optimizer uses SIMP interpolation, a density filter with radius 4 elements, and an optimality-criteria update. The production pipeline adds MMA, a p-norm objective and 3D geometry; this file keeps only what fits on one screen.

## Repository layout

```
thermal-cae-lab/
├── 01_thermal_topology/     # topology optimizer + figures + method notes
├── 02_lattice_screening/    # TPMS SDF generator + comparison figure
├── 03_simulation_autosim/   # AutoSim source (56 files); build on Releases
├── 04_pressure_fea/         # 5 MPa pressure check: figures + method
├── 05_ai_workflow/          # LLM orchestration + reusable skills
├── notes/                   # engineering lessons
├── INDEX.md                 # find anything in one minute
├── INVENTORY.md             # what is intentionally absent, and why
└── .github/workflows/ci.yml # runs both demos on every push
```

## Engineering notes

- **Gates before meshing.** A 0.18 mm gap error shows up as a diverging Fluent case two days later; as a geometry gate it is a one-line error in two seconds. See [`notes/thermal-design-lessons.md`](notes/thermal-design-lessons.md).
- **One human checkpoint.** In AutoSim only `review_geom` is manual; everything after it is automatic, with `state.json` giving resumability.
- **Printability is a constraint, not a post-process.** Wall/gap limits (0.20–0.50 mm for laser-PBF copper) are enforced in the optimizer's move limits, not fixed afterwards.

## Roadmap / good first issues

- [ ] Extend the 2D optimizer to 3D with a coarse grid (issue-friendly)
- [ ] Add an OpenFOAM case exporter for the optimized density field
- [ ] Add a GPU (CuPy) backend behind a flag
- [ ] Add pytest coverage for the SDF and MMA modules
- [ ] Translate `notes/` into English

Issues and PRs are welcome. If this saves you a week of setup, a star helps others find it.

## Scope and privacy

This is a **methods portfolio**, not a dump of a company's work. It contains no personal information, no customer names, no proprietary CAD or mesh files, and no production parameter files. See [`INVENTORY.md`](INVENTORY.md) for the explicit list of what was left out and why.

## License

MIT — see [LICENSE](LICENSE).
