---
name: comsol-mcp-workflow
description: >
  Guide Codex CLI to build, validate, solve, and post-process COMSOL Multiphysics
  models through comsol-mcp. Target releases 6.1–6.4. Live benchmarks cover 6.4.
---

# COMSOL MCP Simulation Workflow

Always follow this sequence when using the `comsol` MCP server:

1. **Diagnose Environment First**
   - Call `comsol_doctor(check_live=False)` (or `check_live=True` when running real solves or probing a remote SSH/Slurm cluster).
   - Read `comsol://api/capabilities` (and `comsol://guides/remote-hpc-slurm` when running on a remote Linux Slurm cluster with `--backend batch --batch-transport ssh --scheduler slurm`). Check the requested release against the live runtime. Start a new process to change releases.
   - Confirm session mode is `client-server` on COMSOL 6.4 (especially if using `HeatTransfer`, which crashes in `stand-alone` mode), or use `--backend batch` when COMSOL is only installed on a remote Linux HPC.

2. **Initialize Model & Parameters**
   - Call `model_create(name=..., dim=3)`.
   - Set physical parameters via `param_set` using explicit COMSOL unit brackets such as `"0.1 [m]"`, `"293.15 [K]"`.

3. **Build & Inspect Geometry**
   - Add primitives with `geom_add_primitive` and booleans/transforms/CAD imports with `geom_operation`.
   - Call `geom_build`, then `boundary_inspect`. Pass its `inspection_id` for numbered boundary calls and explicitly specify `selection` on `boundary_add`. Use position and expected count or measure for split ends (or `allow_subset=True` with `position` when assigning ribs vs channels on one face). Read the returned `boundaries` spatial catalog (`id`, `centroid`, `measure`, `labels` such as `x_min`, `x_max`, `z_min`, `z_max`) so you never guess boundary entity IDs blindly.
   - **Fast Path for Water Electrolyzers**: Use `electrolyzer_build(topology=..., params=...)` (`pem_1d`, `alkaline_2d`, `scd_thermal_2d`, `rib_channel_2d`, `rib_channel_3d`) followed by `electrolyzer_analyze(model_id=..., voltages=[...], output_dir=...)` to run a native Stationary `auxiliary_sweep`, check charge/energy conservation, and export curves/dashboards/scripts in 2 calls.
   - **Fast Path for Air-Battery Cathode Mass Transport**: Use `air_cathode_build(topology=..., params=...)` (`air_cathode_1d` or `air_cathode_2d`) followed by `air_cathode_analyze(model_id=..., voltages=[...], output_dir=...)` to couple `DilutedSpecies` O2 diffusion with `ConcentrationDependentKinetics` ORR, evaluate limiting current & under-rib O2 starvation, and verify Faraday O2 mass conservation (`tds.ntflux_c`).
   - **Fast Path for PV Module Mechanical Load (IEC 61215)**: Use `pv_module_build(topology=..., params=...)` (`pv_glass_plate_3d`, `pv_laminate_3d`, or `pv_framed_3d`) followed by `pv_module_analyze(model_id=..., pressures_Pa=[...], include_eigenfrequency=True, output_dir=...)` for structured swept-hexahedral 3D laminates, geometrically nonlinear wind/snow sweeps, `solid.RFz` static equilibrium, per-layer peak stress (`solid.sp1`, `solid.mises`), and modal eigenfrequencies.
   - **Fast Path for Electrostatic Force & MEMS Pull-In**: Use `electrostatic_force_build(topology=..., params=...)` (`es_parallel_plate_3d`, `es_cantilever_3d`, or `es_pull_in_2d`) followed by `electrostatic_force_analyze(...)` for 4-way Maxwell stress cross-checks, coupled Moving Mesh actuation, and warm-started fold-bifurcation pull-in sweeps.
   - **Fast Path for Electromagnetics**: Use `electromagnetics_build(topology=..., params=...)` (`em_parallel_wires_2d`, `em_induction_heating_2daxi`, or `em_cavity_resonator_3d`) followed by `electromagnetics_analyze(...)` for Ampere force, 2D axisymmetric induction heating with `2*pi*r` energy balance, and WR-90 RF cavity eigenfrequency/Q-factor analysis.
   - **Fast Path for Lithium Plating & Dendrite Growth**: Use `lithium_plating_build(topology=..., params=...)` (`li_dendrite_growth_2d`, `li_dendrite_tertiary_2d`, or `li_plating_1d_onset`) followed by `lithium_plating_analyze(...)` for transient Deformed Geometry DC vs pulse-reverse plating, binary LiPF₆ Nernst-Planck depletion, and Sand's time onset checks.
   - **Fast Path for Ultrasonic NDT**: Use `ultrasonic_ndt_build(topology=..., params=...)` (`ut_pulse_echo_2d`, `ut_angle_beam_2d`, `ut_immersion_2d`, or `ut_lamb_dispersion_2d`) followed by `ultrasonic_ndt_analyze(...)` for explicit dG-FEM pulse-echo flaw ToF, coupled PZT-5H piezoelectric wafers, 45° angle-beam shear refraction, water-solid immersion testing, and Rayleigh-Lamb `ModeAnalysis` dispersion.

4. **Define Selections, Materials, Physics & BCs**
   - If using geometric filters, create selections with `selection_create` (note: `"Box"`, `"Ball"`, `"Explicit"` — never `*Selection`, and `Ball` uses `"r"`) and verify `matched_entities` is non-empty.
   - Define materials with `material_define` (use built-in presets like `"aluminum"`, `"steel"`, `"copper"`, `"water"`, `"air"`, `"silicon"` or explicit SI properties).
   - Add physics with `physics_add` (read `comsol://api/verified-tags/6.4` or `comsol://knowledge/physics-guides` if unsure of exact COMSOL 6.4 interface tags; `WaterElectrolyzer` auto-configures `OperationMode="Electrolyzer"` and gas H2O fractions).
   - Apply boundary/domain conditions or nested sub-features (`parent_feature="es_ano/er1"`, `mode="update"`) via `boundary_add`. Avoid `max()`, `min()`, `if()` in boundary expressions over the client API.
   - For Joule heating, use `ElectricCurrents` and `HeatTransfer` with `JouleHeating`. For electrolyzer thermal coupling, use `WaterElectrolyzer` or `SecondaryCurrentDistribution` + `HeatTransfer` with `ElectrochemicalHeating`. For fluid-only heat transport, use `HeatTransferInFluids` and `LaminarFlow` with `NonIsothermalFlow`. Check bindings and the selected entity count before solving.
   - For thermal expansion coupling, use `multiphysics_add(coupling="ThermalExpansion", ...)` so the server attaches `ThermalExpansion` under Solid Mechanics `lemm1`.

5. **Mesh & Preflight Check**
   - Run `mesh_build` (`FreeTet` for 3D, `FreeTri` for 2D, `Edge` for 1D; use `method="swept"` with `source_faces` and `sweep_layers` for high-aspect-ratio thin 3D laminates such as PV stacks, or `method="mapped"` for 2D quads).
   - Always call `model_preflight_check` before solving to catch missing materials, empty physics BCs, unconstrained structural loads, or unbuilt geometry/mesh.

6. **Solve & Extract Results**
   - Call `study_solve` (pass `geometric_nonlinearity=True` for large-deflection thin plates/PV modules; use `steps=[{"tag":"cdi","type":"CurrentDistributionInitialization"},{"tag":"stat","type":"Stationary"}]` and `auxiliary_sweep={"param":"E_cell","values":[...],"unit":"V"}` for sweeps without remeshing; set `async_mode=True` for long transient or fine 3D solves, then poll `job_status`).
   - Use `field_evaluate` for global statistics (`min`, `max`, `mean`, `std`, and per-point `frame_stats` for sweeps) and nearest-node point probes (`points=[[x, y, z], ...]`), and `field_integrate` for line/surface/volume integrals, averages, domain/boundary `max`/`min` extrema (`MaxVolume`/`MinVolume`), or global values (`freq`, `cd.itot`).
   - Use `result_export` to generate 1D profiles, 2D slice PNG plots, COMSOL native raw PNG renders (`format="native_png"`, live backend only), or nodal CSV files.
   - Save the `.mph` model and/or export a standalone `mph` Python script via `model_manage(action="export_script")`.
