# Scope: what is here, what is not, and why

> A portfolio is defined as much by what it leaves out. This page is the explicit boundary, so that reviewers (and future me) can see what is missing and where it went.

## Included in this repository

| # | Content | Location | Form |
|---|---|---|---|
| 1 | Cold-plate / local-heat-source topology optimization method + review figures | `01_thermal_topology/` | README + figures + runnable 2D demo |
| 2 | TPMS lattice screening method + comparison figure | `02_lattice_screening/` | README + figure + runnable SDF demo |
| 3 | AutoSim: 9-stage nTop → Fluent automation pipeline | `03_simulation_autosim/` | full source (56 files); portable build on Releases |
| 4 | 5 MPa internal-pressure check | `04_pressure_fea/` | method notes + 3 result figures |
| 5 | Multi-LLM workflow and session statistics | `05_ai_workflow/` | notes + chart |
| 6 | Reusable verification skills | `skills/` | instruction templates |
| 7 | Engineering lessons | `notes/thermal-design-lessons.md` | notes |

## Deliberately excluded

| Content | Size | Why it is not here |
|---|---|---|
| Production 3D cold-plate project (CAD, meshes, 200+ iteration artifacts) | ~93 GB | Proprietary geometry; Git is the wrong store; contains customer context |
| Production mesh archives and solver scratch | ~27 GB | Same; no reusable method beyond what is documented |
| Customer lattice geometry (hundreds of STLs) | ~14 GB | Customer-owned geometry; only the method is published |
| AutoSim installer `.exe` | 11.2 MB | Unsigned binary triggers AV warnings; the portable zip ships as a GitHub Release asset, not in git |
| Customer pressure-check report (DOCX/PDF) | 1.3 MB | Contains customer part numbers |
| AI session logs | 66 MB | Paths, parameters and trial-and-error; not a method |

## The three kinds of "missing"

1. **Too large** — meshes, STLs, binaries. Method + figures stay public; bulk data stays local.
2. **Third-party / confidential** — customer geometry and part numbers. Published as desensitized figures and conclusions only.
3. **Personal** — reports, financial models, resumes. Kept out of every remote repository, including this one.

## How to use what is here

- Run the two demos first (`README.md` → Quick start). They are the fastest way to judge whether the code is real.
- Each directory README has a "Reproduce" section with exact commands and expected numbers.
- If a link is broken or a number does not reproduce, open an issue — that is a bug, not a nuance.
