# `comsol-mcp`

[![CI](https://img.shields.io/badge/CI-Unit%20%26%20Mock%20E2E-blue)](#testing)
[![COMSOL](https://img.shields.io/badge/COMSOL-6.4%20Verified-brightgreen)](#comsol-64-compatibility--guardrails)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md) | [中文文档](README_ZH.md)

**A production-grade Model Context Protocol (MCP) server for COMSOL Multiphysics 6.0–6.4**, engineered for OpenAI Codex CLI, Claude Code, Cursor, and research agents.

It combines real `mph` + COMSOL Java API execution with **deterministic Java API guardrails**, **COMSOL 6.4 `client-server` defaults**, **an offline Dry-Run / Mock backend**, and **standalone Python script export**.

---

## Why `comsol-mcp`?

Existing COMSOL MCP prototypes break frequently when driven by LLM agents because COMSOL's client Java API has sharp, undocumented traps. `comsol-mcp` fixes them at the protocol layer:

- **Spatial Boundary Introspection (No More Blind Entity-ID Guessing)**: `geom_build` automatically measures every boundary via `geom.measureFinal()` and returns a semantic **Spatial Boundary Catalog** (`id`, `bbox`, `centroid`, `measure`, and labels such as `x_min`, `x_max`, `z_min`, `z_max`, `planar_*`). Likewise, `selection_create` immediately reports `matched_entities` and warns if 0 entities match.
- **COMSOL 6.4 `HeatTransfer` Crash Protection**: Live testing on COMSOL `6.4.0.293` revealed that `HeatTransfer` crashes in `mph` `stand-alone` mode (`FlException: Failed_to_initialize_physics_interface` triggered by ASHRAE SQLite + SLF4J in the embedded JVM). `comsol-mcp` defaults to `client-server` mode (`comsolmphserver`), with live tests for 3D heat transfer, cantilever solid mechanics, electrostatics, and coupled thermal expansion.
- **Anti-Hallucination Java API Guardrails**:
  - Auto-corrects/guides common LLM mistakes (`HeatTransferInSolids` -> `HeatTransfer`, `StructuralMechanics` -> `SolidMechanics`, `HeatFlux` -> `BoundaryHeatSource`, `BoxSelection` -> `Box`, `Ball` `radius` -> `r`, integer `entitydim` -> string `"2"`/`"3"`).
  - Enforces `mat.propertyGroup("def").set(...)` instead of failing `mat.set(...)`.
  - Wraps entity IDs in `jpype.JArray(jpype.JInt, 1)` and named selections with `.named(...)`.
  - Routes `ThermalExpansion` through the Solid Mechanics `lemm1` sub-feature with explicit user-defined temperature and strain reference temperature inputs.
  - Detects `exp()` underflow risks and client-API-broken `max()`/`min()`/`if()` boundary expressions.
- **Dry-Run / Mock Backend (`--backend mock`)**: Run the entire 18-tool workflow, generate realistic synthetic 3D fields, export real `matplotlib` PNG slice plots and CSVs, and verify CI pipelines without a COMSOL license.
- **Reproducible Codegen**: Every model built through MCP tools can be exported at any time as a standalone runnable Python (`mph`) script (`model_manage(action="export_script")` or `comsol://model/{model_id}/script`).
- **Dual Transport**: `stdio` for local CLI agents, `streamable-http` for remote simulation workstations.

---

## Quick Start

### 1. Install from GitHub

```bash
git clone https://github.com/lesong521-cell/comsol-mcp.git
cd comsol-mcp
python -m pip install -e .
comsol-mcp doctor --backend mock
python examples/01_heat_conduction_3d.py --backend mock --output-dir outputs/mock-heat
```

Mock mode runs without COMSOL and produces synthetic results. To use the live backend, install the optional dependencies with `python -m pip install -e ".[comsol]"` and run `comsol-mcp doctor --check-live` on a machine with a licensed COMSOL installation.

### 2. Connect to OpenAI Codex CLI

```bash
# Offline
codex mcp add comsol-mock -- comsol-mcp serve --backend mock

# Live, on a COMSOL workstation
codex mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

Or add to `~/.codex/config.toml` (see [integrations/codex/config.toml.example](integrations/codex/config.toml.example)):

```toml
[mcp_servers.comsol]
command = "comsol-mcp"
args = ["serve", "--session", "client-server", "--cores", "4"]
```

Pair with [integrations/codex/SKILL.md](integrations/codex/SKILL.md) to give Codex the recommended modeling sequence (`doctor -> create -> geom -> material -> physics -> boundary -> mesh -> preflight -> solve -> evaluate`).

### 3. Remote Workstation Mode (`streamable-http` with Auth & Workspace Jail)

On the machine with COMSOL installed:

```bash
export COMSOL_MCP_AUTH_TOKEN="replace-with-strong-secret"
comsol-mcp serve --transport streamable-http --host 0.0.0.0 --port 8000 --cores 8 \
  --workspace-dir /path/to/simulations
```

Non-loopback HTTP binds require `--auth-token` / `COMSOL_MCP_AUTH_TOKEN` by default (see [SECURITY.md](SECURITY.md)).

---

## 18 MCP Tools Overview

| Category | Tools |
| :--- | :--- |
| **Diagnostics & Model** | `comsol_doctor`, `model_create`, `model_manage` (`open`/`save`/`close`/`list`/`inspect`/`export_script`) |
| **Parameters & Geometry** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **Physics & Materials** | `selection_create`, `material_define` (6 built-in presets), `physics_add`, `boundary_add`, `multiphysics_add` |
| **Mesh & Solve** | `mesh_build`, `model_preflight_check`, `study_solve` (sync/async), `job_status` |
| **Post-Processing** | `field_evaluate` (global stats + nearest-node point probes), `result_export` (PNG slice & CSV) |

### MCP Resources & Prompts
- `comsol://api/verified-tags/6.4` — Verified physics, boundary, material, and study tag registry.
- `comsol://model/{model_id}/tree` — Live structured model tree JSON.
- `comsol://model/{model_id}/script` — Live standalone Python (`mph`) script.
- `guided_simulation_workflow` — Guided simulation prompt template.

---

## Live COMSOL 6.4 Coupled Benchmark Results

Generated directly on **COMSOL Multiphysics `6.4.0.293`** via `examples/04_coupled_thermal_expansion_3d.py --live` (0.1 m Aluminum bar fixed at `x_min` = 300 K, heated to `x_max` = 400 K, boundaries auto-discovered by the spatial boundary catalog):

| Temperature Field (`T`, 300.000 K – 399.993 K) | Coupled Thermal Displacement (`solid.disp`, max `118.139 um` vs 1D analytical `115.000 um`) |
| :---: | :---: |
| ![Coupled Temperature Slice](docs/images/coupled_temperature.png) | ![Coupled Displacement Slice](docs/images/coupled_displacement.png) |

---

## Testing & Benchmarks

```bash
# Offline unit + full 18-tool Mock E2E tests (runs in GitHub Actions CI)
pytest tests/unit tests/integration_mock -v

# Live COMSOL 6.4 E2E tests (Heat Transfer, Solid Mechanics, Electrostatics, Coupled Thermal Expansion)
pytest -m live_comsol tests/integration_live -v

# Runnable analytical benchmarks (use --backend mock for instant preview or --live for COMSOL 6.4)
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

---

## License

MIT License — see [LICENSE](LICENSE).
