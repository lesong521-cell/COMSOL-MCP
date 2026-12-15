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
│   ├── server.py                # FastMCP("comsol-mcp"): 24 tools, 7 resources, 4 prompts
│   ├── electrolyzer.py          # Parametric electrolyzer builders, auxiliary-sweep analysis & plots
│   ├── air_battery.py           # Air-battery cathode O2 mass-transport builders, analytical checks & plots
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

## 4. MCP Surface (24 Tools, 7 Resources, 2 Resource Templates, 4 Prompts)

### Tools
1. `comsol_doctor` — Inspect installation, session mode, 6.4 compatibility warnings, and live modules.
2. `model_create` — Create model + `comp1` + `geom1` in verified Java tree order.
3. `model_manage` — `open`, `save`, `close`, `list`, `inspect`, `inspect_file`, `export_script`, `export_java` (live only).
4. `param_set` — Batch-set global parameters with unit bracket hinting.
5. `geom_add_primitive` — Add primitive geometry (`Block`, `Cylinder`, `Sphere`, `Cone`, `Rectangle`, `Circle`, `Polygon`, `Interval`).
6. `geom_operation` — Boolean/transform/import (`Union`, `Difference`, `Intersection`, `Move`, `Rotate`, `Array`, `Import`).
7. `geom_build` — Run `geom.run("fin")` and inspect domain/boundary/edge/vertex counts + catalogs (`domains` and `boundaries`).
8. `selection_create` — Create selections with suffix stripping, string `entitydim`, `r` normalization, and `JArray` handling.
9. `material_define` — Create `Common` material via `def`, `RefractiveIndex`, or `ElectrolyteConductivity` with optional built-in presets (18 presets incl. `nafion_117`, `koh_30wt`, `carbon_gdl`, `nickel`, `graphite`, `platinum`).
10. `physics_add` — Add physics interface (incl. `WaterElectrolyzer`, `SecondaryCurrentDistribution`, etc.) with optional selection, physics-level properties, and 6.4 guards.
11. `boundary_add` — Create/update top-level features or nested sub-features (`parent_feature`), requiring explicit selection + `inspection_id` for numbered 2D/3D boundaries.
12. `multiphysics_add` — Bind electric/electrochemical heating (`JouleHeating`, `ElectrochemicalHeating`), nonisothermal flow, acoustic–structure interfaces, `ThermalExpansion` under `lemm1` or a native Java coupling.
13. `mesh_build` — Configure global size / local refinements and execute `FreeTet`/`FreeTri`/`Edge`.
14. `model_preflight_check` — Pre-solve static check for blocking gaps & warnings.
15. `study_solve` — Execute single-step or multi-step (`steps`, incl. `CurrentDistributionInitialization`) studies with optional Stationary `auxiliary_sweep` continuation, synchronously or via `job_id`. Call preflight separately.
16. `job_status` — Query async solve status, elapsed time, result, or error.
17. `field_evaluate` — Return nodal statistics (`stats`, plus per-frame `frame_stats` for multi-frame sweeps) and nearest-node probes from a real field. Optional `dataset_tag` and one-based `solution_index` select the data.
18. `field_integrate` — Derived numerical integrals, averages, point evaluations, or global expressions (`IntLine`/`IntSurface`/`IntVolume`/`AvLine`/`AvSurface`/`AvVolume`/`EvalPoint`/`EvalGlobal`).
19. `result_export` — Export a 1D profile / 2D slice PNG (`matplotlib` Agg) or nodal CSV using the [same result selectors](docs/verification/field-results.md).
20. `boundary_inspect` — Page finalized faces or edges, check complete axis ends (or `allow_subset=True` for partitioned faces) and issue [model-scoped inspection IDs](docs/verification/field-results.md#boundary-inspection).
21. `electrolyzer_build` — Build and mesh a validated parametric water electrolyzer (`pem_1d`, `alkaline_2d`, `scd_thermal_2d`, `rib_channel_2d`, `rib_channel_3d`).
22. `electrolyzer_analyze` — Solve via native Stationary `auxiliary_sweep` continuation, compute H2/HHV/overpotential KPIs, verify charge & energy conservation, and export CSV/PNG/dashboard/replay artifacts.
23. `air_cathode_build` — Build and mesh an air-battery cathode mass-transport model (`air_cathode_1d`, `air_cathode_2d`, `air_cathode_3d`) coupling `DilutedSpecies` O2 GDL diffusion with `SecondaryCurrentDistribution` `ConcentrationDependentKinetics` ORR.
24. `air_cathode_analyze` — Solve the discharge `auxiliary_sweep`, evaluate limiting current & under-rib O2 depletion, verify Faraday O2 mass balance (`tds.ntflux_c`) & charge balance, and export CSV/PNG/2D-3D cloud dashboards/replay artifacts.

### Resources & Prompts
- `comsol://guides/live-gui-session` — Attach to an existing COMSOL server.
- `comsol://guides/remote-hpc-slurm` — Remote Linux HPC / Slurm (`--backend batch`) & headless `mphserver` guide.
- `comsol://knowledge/physics-guides`, `comsol://knowledge/troubleshooting` and `comsol://knowledge/best-practices` — Setup and diagnostic notes.
- Prompt `troubleshoot_comsol_issue` — Diagnose setup and solver failures.
- Prompt `electrolyzer_simulation_workflow` — 2-step `electrolyzer_build` -> `electrolyzer_analyze` workflow.
- Prompt `air_cathode_simulation_workflow` — 2-step `air_cathode_build` -> `air_cathode_analyze` workflow.
- `comsol://api/capabilities` — Release selectors, binding keys and project evidence levels.
- `comsol://api/verified-tags/6.4` — Legacy tag catalog with per-interface version notes.
- `comsol://model/{model_id}/tree` — Live JSON snapshot of a model tree.
- `comsol://model/{model_id}/script` — Live standalone Python (`mph`) reproduction script.
- Prompt `guided_simulation_workflow` — Enforces `doctor -> create -> geom -> material -> physics -> boundary -> mesh -> preflight -> solve -> evaluate/export`.

---

## 5. Milestones Roadmap (Milestones 1–5)

- **Milestone 1 (Complete in v0.1.0)**: Packaging (`pyproject.toml`), Guardrails, `MockBackend`, `ScriptRecorder`, `JobManager`, 18-tool FastMCP server, CLI, GitHub Actions CI/Release, full unit & mock E2E tests.
- **Milestone 2 (Complete in v0.1.0)**: COMSOL 6.4 `LiveBackend` (`client-server` default), live tests covering 3D Heat Transfer, 3D Solid Mechanics cantilever, and 3D Electrostatics.
- **Milestone 3 (Complete in v0.2.0)**: Spatial Boundary Catalog (`geom.measureFinal()`), `selection_create` live `matched_entities`, COMSOL 6.4 coupled `ThermalExpansion` live verification, JPype-safe `ScriptRecorder`, physics-material cross-preflight checks, and 4 runnable analytical benchmarks in `examples/`.
- **Milestone 4 (Next)**: Real Codex CLI end-to-end demo GIF recording, expanded `SKILL.md` prompts, and community issue/PR templates.
- **Milestone 5 (Next)**: Publish `v0.3.0` to PyPI via Trusted Publishing, submit to MCP directories (Glama, Smithery, awesome-mcp-servers), gather community feedback/downloads for 3–5 weeks, and apply to OpenAI **Codex for Open Source**.
