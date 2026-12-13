---
name: comsol-mcp-workflow
description: >
  Guide Codex CLI to build, validate, solve, and post-process COMSOL Multiphysics
  models through comsol-mcp. Target releases 6.1–6.4. Live benchmarks cover 6.4.
---

# COMSOL MCP Simulation Workflow

Always follow this sequence when using the `comsol` MCP server:

1. **Diagnose Environment First**
   - Call `comsol_doctor(check_live=False)` (or `check_live=True` when running real solves).
   - Read `comsol://api/capabilities`. Check the requested release against the live runtime. Start a new process to change releases.
   - Confirm session mode is `client-server` on COMSOL 6.4 (especially if using `HeatTransfer`, which crashes in `stand-alone` mode).

2. **Initialize Model & Parameters**
   - Call `model_create(name=..., dim=3)`.
   - Set physical parameters via `param_set` using explicit COMSOL unit brackets such as `"0.1 [m]"`, `"293.15 [K]"`.

3. **Build & Inspect Geometry**
   - Add primitives with `geom_add_primitive` and booleans/transforms/CAD imports with `geom_operation`.
   - Call `geom_build`, then `boundary_inspect`. Pass its `inspection_id` for numbered boundary calls and explicitly specify `selection` on `boundary_add`. Use position and expected count or measure for split ends. Read the returned `boundaries` spatial catalog (`id`, `centroid`, `measure`, `labels` such as `x_min`, `x_max`, `z_min`, `z_max`) so you never guess boundary entity IDs blindly.

4. **Define Selections, Materials, Physics & BCs**
   - If using geometric filters, create selections with `selection_create` (note: `"Box"`, `"Ball"`, `"Explicit"` — never `*Selection`, and `Ball` uses `"r"`) and verify `matched_entities` is non-empty.
   - Define materials with `material_define` (use built-in presets like `"aluminum"`, `"steel"`, `"copper"`, `"water"`, `"air"`, `"silicon"` or explicit SI properties).
   - Add physics with `physics_add` (read `comsol://api/verified-tags/6.4` if unsure of exact COMSOL 6.4 interface tags).
   - Apply boundary conditions via `boundary_add`. Avoid `max()`, `min()`, `if()` in boundary expressions over the client API.
   - For Joule heating, use `ElectricCurrents` and `HeatTransfer` with `JouleHeating`. For fluid-only heat transport, use `HeatTransferInFluids` and `LaminarFlow` with `NonIsothermalFlow`. Check bindings and the selected entity count before solving.
   - For thermal expansion coupling, use `multiphysics_add(coupling="ThermalExpansion", ...)` so the server attaches `ThermalExpansion` under Solid Mechanics `lemm1`.

5. **Mesh & Preflight Check**
   - Run `mesh_build` (`FreeTet` for 3D, `FreeTri` for 2D).
   - Always call `model_preflight_check` before solving to catch missing materials, empty physics BCs, or unbuilt geometry/mesh.

6. **Solve & Extract Results**
   - Call `study_solve` (set `async_mode=True` for long transient or fine 3D solves, then poll `job_status`).
   - Use `field_evaluate` for global statistics (`min`, `max`, `mean`, `std`) and nearest-node point probes (`points=[[x, y, z], ...]`).
   - Use `result_export` to generate slice PNG plots or nodal CSV files.
   - Save the `.mph` model and/or export a standalone `mph` Python script via `model_manage(action="export_script")`.
