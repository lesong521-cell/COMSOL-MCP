# `comsol-mcp` Technical Specification (COMSOL 6.1–6.4 targets)

## 1. Overview & Goals

`comsol-mcp` is an open-source Model Context Protocol (MCP) server that enables AI coding and research agents (OpenAI Codex CLI, Claude Code, Cursor, Antigravity) to programmatically build, validate, mesh, solve, and post-process **COMSOL Multiphysics** models with deterministic guardrails and an offline Dry-Run/Mock backend.

### Design Differentiators
1. **COMSOL 6.4 First & `client-server` by Default**: Resolves the COMSOL 6.4 `stand-alone` JVM crash in `HeatTransfer` (`SLF4JLoggerFactory` / ASHRAE SQLite initialization failure) by defaulting to `client-server` (`comsolmphserver`), while supporting `stand-alone` when explicitly requested.
2. **Deterministic Guardrail Layer**: Intercepts and auto-corrects/warns on common LLM hallucinations against the COMSOL Java API (e.g., invalid physics interface tags, missing `comp1`, `mat.set()` vs `mat.propertyGroup("def").set()`, `BoxSelection` vs `Box`, integer vs string `entitydim`, `radius` vs `r`, `exp()` boundary underflow, and `ThermalExpansion` client-API workaround).
3. **Triple Backend (`live` + `mock` + `batch`)**: Enables local `client-server` MPh automation, zero-license CI testing (`mock`), and pure COMSOL 6.4 Java API execution (`batch`) locally or over SSH + Slurm (`sbatch`/`srun`/`squeue`/`sacct`) with zero local COMSOL required.
4. **Dual Transport (`stdio` + `streamable-http`)**: Supports local agent CLI execution as well as remote workstation-hosted COMSOL servers.

---

The server accepts `--comsol-version` or `COMSOL_MCP_COMSOL_VERSION` for 6.1 through 6.4 and defaults to MPh discovery. Live numerical evidence is limited to 6.4. See [coupling checks](docs/verification/multiphysics.md) for the capability matrix, solver controls and reproduction steps. A new process is needed to change release.

## 2. Live-Verified COMSOL 6.4 Environment Facts

Verified against local installation:
- **COMSOL Version**: `6.4.0.293` (`D:\COMSOL\COMSOL64\Multiphysics`)
- **Python Runtime**: `3.14.2` (`mph 1.4.0`, `jpype1 1.7.1`, `mcp 1.30.0`, `pydantic 2.13.5`)
- **Verified Behaviors & Workarounds**:
  - `HeatTransfer` in `stand-alone` mode raises `FlException: Failed_to_initialize_physics_interface` due to `com.comsol.heat.util.ashrae` -> `org.sqlite.JDBC` -> `org.slf4j.impl.SLF4JLoggerFactory` in the embedded JVM. In `client-server` mode, `HeatTransfer` initializes cleanly (~7.8s startup), meshes, solves, and evaluates fields accurately.
  - `Electrostatics`, `SolidMechanics`, and `LaminarFlow` succeed in both modes; `client-server` is recommended universally for reliability and COMSOL Desktop attachability.
  - `client.modules()` returns `list[str]` (not `dict`).
  - Component creation uses `comp = j.component().create("comp1", True)` and geometry uses `comp.geom().create("geom1", dim)`.
  - Heat transfer fixed temperature BC tag is `"TemperatureBoundary"` (dim `2`, property `"T0"`). Solid mechanics fixed constraint tag in 6.4 is `"Fixed"` (not `"FixedConstraint"`), and surface charge density property in Electrostatics is `"rhoqs"`.
  - Use `mat.propertyGroup("def").set(prop, value)` for ordinary properties. The keys `RefractiveIndex.n` and `RefractiveIndex.ki` create and populate the `RefractiveIndex` property group in both live models and Python replays.
  - Physics entity selections require `jpype.JArray(jpype.JInt, 1)([...])`; named selections use `.named("sel_name")`.
  - Selection types drop the `Selection` suffix (`"Box"`, `"Ball"`, `"Cylinder"`, `"Explicit"`, `"Union"`, `"Difference"`, `"Intersection"`, `"Adjacent"`). `entitydim` MUST be passed as a string (`"2"`, `"3"`), and `Ball` uses `"r"` rather than `"radius"`.
  - `ThermalExpansion` must be attached as a sub-feature of Solid Mechanics `lemm1` (`lemm.feature().create("tef1", "ThermalExpansion")`) because `comp.multiphysics().create(..., "ThermalExpansion", ...)` fails to configure `ThermalExpansionModel` over the client API.
  - Same-session `.mph` overwrite can trigger a file lock in `pymodel.save()`; fallback to a UUID-suffixed filename and safe replace.
  - `comsolbatch` drops solution datasets; always solve via `pymodel.solve()`.
  - All CLI/console output MUST be ASCII-safe on Windows (GBK locale).
  - `matplotlib` MUST set `matplotlib.use("Agg")` before importing `pyplot`.

---

## 3. Architecture

```text
comsol-mcp/
├── pyproject.toml
├── SPEC.md
├── src/comsol_mcp/
│   ├── cli.py                   # `comsol-mcp serve`, `doctor`, `inspect`, and `hpc`
│   ├── config.py                # Env-driven ComsolMcpConfig (COMSOL_MCP_*)
│   ├── hpc.py                   # Local, SSH, and Slurm (sbatch/srun/squeue/sacct) runners + scripts
│   ├── java_codegen.py          # Pure COMSOL 6.4 Java API generator (batch & client-server)
│   ├── mph_inspector.py         # Deep zero-license .mph ZIP/dmodel.xml archive inspector
│   ├── server.py                # FastMCP("comsol-mcp"): 34 tools, 7 resources, 9 prompts
│   ├── native_plot.py           # Real-machine COMSOL native_png PlotGroup/Image exporter
│   ├── electrolyzer.py          # Parametric electrolyzer builders, auxiliary-sweep analysis & plots
│   ├── air_battery.py           # Air-battery cathode O2 mass-transport builders, analytical checks & plots
│   ├── pv_module.py             # IEC 61215 PV module mechanical load builders & swept laminate analysis
│   ├── electrostatic_force.py   # Electrostatic force, Moving Mesh & MEMS pull-in builders/analysis
│   ├── electromagnetics.py      # Parallel wires, 2D axi induction heating & 3D RF cavity builders/analysis
│   ├── lithium_plating.py       # Li dendrite growth, pulse-reverse, tertiary NP & Sand's time analysis
│   ├── ultrasonic_ndt.py        # Pulse-echo, PZT-5H, angle-beam, immersion & Lamb ModeAnalysis NDT
│   ├── models.py                # Pydantic v2 ToolResponse, SelectionRef, LocalSizeSpec, StudyStepSpec
│   ├── codegen.py               # ScriptRecorder -> standalone runnable mph Python script
│   ├── jobs.py                  # ThreadPoolExecutor(max_workers=1) async JobManager
│   ├── backends/
│   │   ├── protocol.py          # ComsolBackend Protocol
│   │   ├── mock.py              # Deterministic in-memory solver + matplotlib/CSV exporter
│   │   ├── batch.py             # Pure Java batch/SSH/Slurm backend (local, SSH, Slurm, client-server)
│   │   └── live.py              # Thread-safe RLock COMSOL 6.4 client-server/stand-alone backend
│   └── guardrails/
│       ├── registry.py          # Verified tags, hallucination alias map, material presets
│       ├── selections.py        # Suffix stripping, entitydim str coercion, radius -> r
│       ├── expressions.py       # exp() underflow & client-API max/min/if checks
│       └── preflight.py         # Static pre-solve completeness scan
├── integrations/codex/          # config.toml.example & SKILL.md
└── tests/
    ├── unit/                    # Guardrails, codegen, jobs
    ├── integration_mock/        # Full 19-tool FastMCP E2E workflow (CI-required)
    └── integration_live/        # Real COMSOL 6.4 tests (`@pytest.mark.live_comsol`)
```

---

## 4. MCP Surface (34 Tools, 7 Resources, 2 Resource Templates, 9 Prompts)

### Tools
1. `comsol_doctor` — Inspect installation, session mode, 6.4 compatibility warnings, and live modules.
2. `model_create` — Create model + `comp1` + `geom1` (with optional `axisymmetric=True`) in verified Java tree order.
3. `model_manage` — `open`, `save`, `close`, `list`, `inspect`, `inspect_file`, `export_script`, `export_java` (live only), `upload_mph`, `download_mph`.
4. `param_set` — Batch-set global parameters with unit bracket hinting.
5. `geom_add_primitive` — Add primitive geometry (`Block`, `Cylinder`, `Sphere`, `Cone`, `Rectangle`, `Circle`, `Polygon`, `Interval`).
6. `geom_operation` — Boolean/transform/import (`Union`, `Difference`, `Intersection`, `Move`, `Rotate`, `Array`, `Import`).
7. `geom_build` — Run `geom.run("fin")` and inspect domain/boundary/edge/vertex counts + catalogs (`domains` and `boundaries`).
8. `selection_create` — Create selections with suffix stripping, string `entitydim`, `r` normalization, and `JArray` handling.
9. `material_define` — Create `Common` material via `def`, `RefractiveIndex`, `ElectrolyteConductivity`, `StressCharge`, `StrainCharge`, or `CpCs` with optional built-in presets (39 presets across mechanics, electromagnetics, electrochemistry, PV laminates, MEMS, and ultrasonic NDT), optional `entity_dim`.
10. `physics_add` — Add physics interface (incl. `WaterElectrolyzer`, `SecondaryCurrentDistribution`, `InductionCurrents`, `ElectromagneticWaves`, `ElectrodepositionSecondary`, `ElectrodepositionTertiaryNP`, `ElasticWavesTimeExplicit`, `PressureAcousticsTimeExplicit`, `TransientPressureAcoustics`, `Shell`, `LayeredShell`) with optional selection, physics-level properties, and 6.4 guards.
11. `boundary_add` — Create/update top-level features or nested sub-features (`parent_feature`), requiring explicit selection + `inspection_id` for numbered 2D/3D boundaries.
12. `multiphysics_add` — Bind electric/electrochemical heating (`JouleHeating`, `ElectrochemicalHeating`), nonisothermal flow, acoustic–structure interfaces (`AcousticStructureBoundary`, `AcousticStructureBoundaryTimeExplicit`), piezoelectric couplings (`PiezoelectricEffect`, `PiezoelectricEffectTimeExplicit`), Moving Mesh / Deformed Geometry, `ElectromechanicalForces`, coordinate systems (`VectorBase`, `AbsorbingLayer`, `PML`), or `ThermalExpansion` under `lemm1`.
13. `mesh_build` — Configure global size / local refinements and execute `FreeTet`/`FreeTri`/`Edge`, 3D `swept` hexahedra, or 2D `mapped` quads.
14. `model_preflight_check` — Pre-solve static check for blocking gaps & warnings.
15. `study_solve` — Execute single-step or multi-step (`steps`, incl. `CurrentDistributionInitialization`, `FrequencyStationary`, `FrequencyTransient`, `ModeAnalysis`) studies with optional `auxiliary_sweep` continuation and `geometric_nonlinearity`, synchronously or via `job_id`. Call preflight separately.
16. `job_status` — Query async solve status, elapsed time, result, or error.
17. `field_evaluate` — Return nodal statistics (`stats`, plus per-frame `frame_stats` for multi-frame sweeps) and nearest-node probes from a real field. Optional `dataset_tag` and one-based `solution_index` select the data.
18. `field_integrate` — Derived numerical integrals, averages, domain/boundary `max`/`min` extrema, point evaluations, or global expressions (`Int*`/`Av*`/`Max*`/`Min*`/`EvalPoint`/`EvalGlobal`).
19. `result_export` — Export a 1D profile / 2D slice PNG (`matplotlib` Agg), COMSOL native raw PNG (`format="native_png"`, live backend only), or nodal CSV using the [same result selectors](docs/verification/field-results.md).
20. `boundary_inspect` — Page finalized faces or edges, check complete axis ends (or `allow_subset=True` for partitioned faces) and issue [model-scoped inspection IDs](docs/verification/field-results.md#boundary-inspection).
21. `electrolyzer_build` — Build and mesh a parametric water electrolyzer (`pem_1d`, `alkaline_2d`, `scd_thermal_2d`, `rib_channel_2d`, `rib_channel_3d`).
22. `electrolyzer_analyze` — Solve via native Stationary `auxiliary_sweep` continuation, compute H2/HHV/overpotential KPIs, verify charge & energy conservation, and export CSV/PNG/dashboard/replay artifacts.
23. `air_cathode_build` — Build and mesh an air-battery cathode mass-transport model (`air_cathode_1d`, `air_cathode_2d`, `air_cathode_3d`).
24. `air_cathode_analyze` — Solve the discharge `auxiliary_sweep`, evaluate limiting current & under-rib O2 depletion, verify Faraday O2 mass balance (`tds.ntflux_c`) & charge balance, and export artifacts.
25. `pv_module_build` — Build and swept-mesh an IEC 61215 PV module stack (`pv_glass_plate_3d`, `pv_laminate_3d`, `pv_framed_3d`).
26. `pv_module_analyze` — Run geometrically nonlinear wind/snow sweeps, verify `solid.RFz` equilibrium, extract per-layer peak stress & eigenfrequencies, and export artifacts.
27. `electrostatic_force_build` — Build and mesh electrostatic force / MEMS pull-in topologies (`es_parallel_plate_3d`, `es_cantilever_3d`, `es_pull_in_2d`).
28. `electrostatic_force_analyze` — Run 4-way Maxwell stress cross-checks, Moving Mesh actuation, or warm-started fold-bifurcation pull-in continuation.
29. `electromagnetics_build` — Build and mesh electromagnetics topologies (`em_parallel_wires_2d`, `em_induction_heating_2daxi`, `em_cavity_resonator_3d`).
30. `electromagnetics_analyze` — Verify Ampere force, explicit `2*pi*r` induction heating energy balance, and WR-90 RF cavity eigenfrequency/Q-factor, with native PNG export.
31. `lithium_plating_build` — Build and mesh transient Deformed Geometry Li plating/dendrite models (`li_dendrite_growth_2d`, `li_dendrite_tertiary_2d`, `li_plating_1d_onset`).
32. `lithium_plating_analyze` — Solve DC vs pulse-reverse leveling, binary LiPF₆ Nernst-Planck depletion, and Sand's time onset checks, with native PNG export.
33. `ultrasonic_ndt_build` — Build and mesh explicit dG-FEM and SAFE ultrasonic NDT models (`ut_pulse_echo_2d`, `ut_angle_beam_2d`, `ut_immersion_2d`, `ut_lamb_dispersion_2d`).
34. `ultrasonic_ndt_analyze` — Solve transient wave propagation or Rayleigh-Lamb `ModeAnalysis`, verify wave speeds, ToF flaw depth, Snell refraction, fluid-solid coupling, and dispersion curves, with native PNG export.

### Resources & Prompts
- `comsol://guides/live-gui-session` — Attach to an existing COMSOL server.
- `comsol://guides/remote-hpc-slurm` — Remote Linux HPC / Slurm (`--backend batch`) & headless `mphserver` guide.
- `comsol://knowledge/physics-guides`, `comsol://knowledge/troubleshooting` and `comsol://knowledge/best-practices` — Setup and diagnostic notes.
- `comsol://api/capabilities` — Release selectors, `server_version`, binding keys and project evidence levels.
- `comsol://api/verified-tags/6.4` — Legacy tag catalog with per-interface version notes.
- `comsol://model/{model_id}/tree` — Live JSON snapshot of a model tree.
- `comsol://model/{model_id}/script` — Live standalone Python (`mph`) reproduction script.
- **Prompts (9)**: `guided_simulation_workflow`, `troubleshoot_comsol_issue`, `electrolyzer_simulation_workflow`, `air_cathode_simulation_workflow`, `pv_module_load_workflow`, `electrostatic_force_workflow`, `electromagnetics_workflow`, `lithium_plating_workflow`, `ultrasonic_ndt_workflow`.

---

## 5. Milestones Roadmap

- **v0.1.0–v0.3.0 (Complete)**: Packaging, guardrails, `MockBackend`, `ScriptRecorder`, `JobManager`, workspace path sandboxing, HTTP Bearer auth, spatial boundary catalog, COMSOL 6.4 `LiveBackend`, PyPI publishing, and initial 4-physics verification matrix.
- **v0.4.0–v0.7.0 (Complete)**: Offline `.mph` inspector, COMSOL Desktop session sharing, embedded knowledge base, multi-study dataset selection, `boundary_inspect` explicit IDs, native Java export, Wave Optics, Acoustics, SOFC, FSI, and Water Electrolyzer fast paths.
- **v0.8.0–v0.9.0 (Complete)**: Remote SSH/Slurm `BatchBackend`, air-battery cathode mass transport, IEC 61215 PV module mechanical load, electrostatic force & MEMS pull-in, electromagnetics, lithium crystallization/dendrite growth, and real-machine COMSOL native PNG export (`format="native_png"`).
- **v1.0.0 (Complete)**: Production/Stable 34-tool / 9-prompt / 7-resource / 2-template MCP contract, 39 built-in material presets, ultrasonic NDT fast path (`ElasticWavesTimeExplicit`, `PressureAcousticsTimeExplicit`, `PiezoelectricEffectTimeExplicit`, `AcousticStructureBoundaryTimeExplicit`, Lamb `ModeAnalysis`), accurate MCP `serverInfo.version` reporting, Python 3.10–3.14 CI matrix, and full 24-test COMSOL 6.4.0.293 live verification suite.
