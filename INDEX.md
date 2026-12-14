# Index — find it in one minute

> Start here if you know *what you want to do* but not *where it lives*. Each directory also has its own README.

## By intent

| I want to… | Go to |
|---|---|
| Run a topology-optimization example | [`01_thermal_topology/topopt/simP_heat.py`](01_thermal_topology/topopt/simP_heat.py) |
| See the method and the production numbers | [`01_thermal_topology/README.md`](01_thermal_topology/README.md) |
| Look at temperature / streamline / density figures | [`01_thermal_topology/figures/`](01_thermal_topology/figures/) |
| Generate and screen TPMS lattices | [`02_lattice_screening/`](02_lattice_screening/) · [`gyroid_sdf.py`](02_lattice_screening/gyroid_sdf.py) |
| Understand the 9-stage AutoSim pipeline | [`03_simulation_autosim/README.md`](03_simulation_autosim/README.md) · [`figures/01_pipeline.png`](03_simulation_autosim/figures/01_pipeline.png) |
| Read the AutoSim source | [`03_simulation_autosim/source/`](03_simulation_autosim/source/) |
| See the 5 MPa pressure check | [`04_pressure_fea/`](04_pressure_fea/) |
| Steal a verification checklist | [`skills/`](skills/) |
| Learn the engineering lessons | [`notes/thermal-design-lessons.md`](notes/thermal-design-lessons.md) |
| Know what is *not* here, and why | [`INVENTORY.md`](INVENTORY.md) |

## Directory map

| Directory | One line | Files |
|---|---|---|
| `01_thermal_topology/` | SIMP + OC optimizer, method notes, review figures | 8 |
| `02_lattice_screening/` | TPMS SDF generator, screening logic, figures | 5 |
| `03_simulation_autosim/` | Full AutoSim source + portable release | 59 |
| `04_pressure_fea/` | 5 MPa linear-elastic check | 4 |
| `05_ai_workflow/` | Multi-LLM orchestration and stats | 2 |
| `06_brand_content/` | Company site, 2-min film, WeChat account | 1 |
| `skills/` | Three reusable verification skills | 4 |
| `notes/` | Engineering lessons | 1 |

## Three reading paths

1. **Reviewer, 5 minutes** — root `README.md` → `01_thermal_topology/README.md` → `figures/01_domain_overview.png`.
2. **Peer, 30 minutes** — run `simP_heat.py` → run `gyroid_sdf.py` → read `03_simulation_autosim/README.md`.
3. **Maintainer** — this page → `INVENTORY.md` (gaps) → `PUSH_GUIDE.md` (publish).
