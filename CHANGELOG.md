# Changelog

All notable changes to `comsol-mcp` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2027-01-01

### Added
- **Production/Stable `1.0.0` Release & Ultrasonic NDT Simulation (COMSOL 6.4 Verified)**:
  - Stabilized the public MCP contract at **34 tools, 7 resources, 2 model URI templates, 9 prompts, and 39 built-in material presets**; promoted package classifier from `4 - Beta` to `5 - Production/Stable`.
  - New `src/comsol_mcp/ultrasonic_ndt.py` (`ultrasonic_ndt_build`, `ultrasonic_ndt_analyze`, `ultrasonic_ndt_workflow`) and `examples/23_ultrasonic_ndt.py` covering `ut_pulse_echo_2d` (traction & coupled PZT-5H wafer, `cp`/`cs` err `8.39e-7`/`7.41e-7` and `5.87e-16`/`1.46e-16`, differential A-scan flaw depth `15.71 mm` vs `15.00 mm`), `ut_angle_beam_2d` (28° PMMA wedge → `44.80°` pure shear, `2.69×` ray selectivity), `ut_immersion_2d` (`AcousticStructureBoundaryTimeExplicit` fluid–solid coupling + `0 m/s` uncoupled control), `ut_lamb_dispersion_2d` (`SymmetrySolid` + `ModeAnalysis` at 100–400 kHz, **A0 max err `0.0042%`**, **S0 max err `0.00015%`**), and fresh solve of official `piezoacoustic_transducer.mph` (`pg3`).
  - Guarded 7 live-probed COMSOL 6.4 ultrasonic/piezoelectric traps across `registry.py`, `couplings.py`, `preflight.py`, `backends/`, `codegen.py`, `java_codegen.py`, `native_plot.py`, and `knowledge.py`: `TransientPressureAcoustics` (`actd`), `ElasticWavesTimeExplicit` (`elte`), `PressureAcousticsTimeExplicit` (`pate`), `ConvectedWaveEquation` (`cwe`), `ElasticWaves` (`elw`), length-3 vectors for 2D `BoundaryLoad`/`PrescribedVelocity`, 9-element `Fracture.kPerArea`, `.selection().all()` on `AcousticStructureBoundaryTimeExplicit`, `VectorBase` (`outofplane="1"`) with column-major `StressCharge.eES`, scalar-only `def.relativepermittivity` (fixing tensor mirroring in `material_property_groups()`), `AbsorbingLayer`/`PML` coordinate systems, `ModeAnalysis`, and 5 new presets (`pzt_5h`, `acrylic_pmma`, `carbon_steel`, `alumina_epoxy`, `tungsten_epoxy`).
  - Archived 7 unmodified COMSOL 6.4.0.293 native PNG renders (`docs/images/ut-*.png`), 6 live CSVs, bilingual verification report (`docs/verification/ultrasonic-ndt.md`), unit/mock tests (`tests/unit/test_ultrasonic_ndt.py`), and live test (`test_live_ultrasonic_ndt_pulse_echo_and_lamb`).
  - Reported accurate package version via MCP `initialize` (`serverInfo.version == "1.0.0"`) and `comsol://api/capabilities` (`server_version`).
  - Added Python `3.14` to `.github/workflows/ci.yml`; refreshed `SPEC.md`, `SECURITY.md`, `CONTRIBUTING.md`, `integrations/codex/SKILL.md`, `README.md`, `README_ZH.md`, `server.json`, `CITATION.cff`, `docs/pypi.md`, and `docs/release/v1.0.0.md`.

## [0.9.0] - 2026-12-24

### Added
- **Electromagnetics & Lithium Crystallization / Dendrite Growth + Native COMSOL Raw PNG Export (COMSOL 6.4 Verified)**:
  - New `src/comsol_mcp/native_plot.py` enabling `result_export(..., format="native_png")` across `LiveBackend` (with honest rejection on `MockBackend` and `BatchBackend`), supporting existing `plot_group`, 2D axisymmetric `Revolve2D` 3D cutaway renders, `contour_expr`, `streamline_expr`, `deform_expr`, `mesh_overlay`, `domain_selection`, and guaranteed node cleanup.
  - New `src/comsol_mcp/electromagnetics.py` (`electromagnetics_build`, `electromagnetics_analyze`, `electromagnetics_workflow`) covering `em_parallel_wires_2d` (`0.283%` Ampere force error, `0.042%` Newton 3rd law), `em_induction_heating_2daxi` (`6.06e-12` explicit `2*pi*r` energy balance + `0 W` omitted-`AmperesLawSolid` control), and `em_cavity_resonator_3d` (`9.2727 GHz`, `0.0058%` error; `Q = 7769.73`, `0.0030%` error), plus `examples/21_electromagnetics.py` (`official_helmholtz` included).
  - New `src/comsol_mcp/lithium_plating.py` (`lithium_plating_build`, `lithium_plating_analyze`, `lithium_plating_workflow`) covering `li_dendrite_growth_2d` (`dc` protrusion growth `+0.149 µm` vs `pulse_reverse` leveling `-0.311 µm`, static negative control `dy = 0`), `li_dendrite_tertiary_2d` (binary LiPF₆ `12.74%` Li⁺ depletion + deformed dendrite tip), and `li_plating_1d_onset` (`1.15%` max error vs Sand's analytic equation), plus `examples/22_lithium_plating.py` (`official_pulse_reverse` included). Now **32 MCP tools and 8 prompts**.
  - Verified COMSOL 6.4 guardrails across `registry.py`, `couplings.py`, `preflight.py`, `backends/`, `codegen.py`, and `java_codegen.py`: `InductionCurrents`/`MagnetostaticsNoCurrents`/`ElectromagneticWaves`/`ElectrodepositionSecondary`/`ElectrodepositionTertiaryNP`/`PhaseField`, `HeatFluxBoundary` alias and auto `HeatFluxType="ConvectiveHeatFlux"`, `relpermittivity`/`relpermeability` mirroring, `axisymmetric` on `model_create`, `entity_dim` on `material_define`, `FrequencyStationary`/`FrequencyTransient`, 2-arg Deformed Geometry common features, and 7 material presets (`annealed_copper`, `soft_iron`, `electrical_steel`, `ndfeb_magnet`, `lithium_metal`, `li_pf6_ec_emc`, `nmc_cathode`).
  - Added 10 real-machine COMSOL 6.4.0.293 native raw PNGs in `docs/images/`, 7 live CSVs and bilingual reports (`docs/verification/electromagnetics.md`, `docs/verification/lithium-plating.md`), unit tests (`test_electromagnetics.py`, `test_lithium_plating.py`, `test_native_plot.py`), and 2 live tests in `tests/integration_live/test_comsol64_live.py`.
  - Bumped package version (`pyproject.toml`, `src/comsol_mcp/__init__.py`), MCP registry metadata (`server.json`), citation metadata (`CITATION.cff`), PyPI overview (`docs/pypi.md`), and release notes (`docs/release/v0.9.0.md`) to `0.9.0` for tagged GitHub, PyPI, GHCR, and Official MCP Registry publishing.

## [0.8.6] - 2026-12-19

### Added
- **Pure-white COMSOL 6.4 electrostatic gallery renders & `v0.8.6` release packaging**:
  - Added three native pure-white COMSOL 6.4.0.293 electrostatic/MEMS showcase renders (`es-cantilever-slices-native.png`, `es-rf-switch-native.png`, `es-cap-pressure-native.png`) solved from the local MEMS Module tutorials and linked from `README.md`, `README_ZH.md`, and `docs/verification/electrostatic-force.md`.
  - Bumped package, MCP registry metadata (`server.json`), citation metadata (`CITATION.cff`), and release notes (`docs/release/v0.8.6.md`) to `0.8.6` for tagged PyPI & GitHub Release publishing.

## [0.8.4] - 2026-12-19

### Added
- **Electrostatic Force, Moving Mesh & MEMS Pull-In Simulation (COMSOL 6.4 Verified)**:
  - New `electrostatic_force.py`, `electrostatic_force_build`, `electrostatic_force_analyze`, and `electrostatic_force_workflow` prompt (28 tools, 6 prompts total) covering `es_parallel_plate_3d` (4-way Maxwell stress / `ForceCalculation` / virtual-work / `solid.RFz` cross-check + dielectric `SiO2` scaling), `es_cantilever_3d` (coupled electromechanics + Moving Mesh negative control), and `es_pull_in_2d` (displacement-controlled fold-bifurcation pull-in tracking via 2-step warm start + `GlobalEquations` + `FullyCoupled`).
  - Core COMSOL 6.4 electromechanics & Moving Mesh upgrades across `registry.py`, `couplings.py`, `preflight.py`, `mph_inspector.py`, `LiveBackend`, `MockBackend`, `BatchBackend`, `codegen.py`, and `java_codegen.py`: `comp.defineAllFrames(True)` + 2-arg `DeformingDomain` / `MovingMeshSymmetry` / `MovingMeshFixed`, `ComponentCoupling`, `ElectromechanicalForces` (auto-stripping helper keys and skipping read-only `.selection().set()`), `Electrostatics` features (`DomainTerminal`, `Terminal`, `ForceCalculation`, `ChargeConservationSolid`, `FreeSpace`, `SymmetryPlane`, `GlobalEquations` auto-routed to `dim=-1`), `local_refinements` entity-dimension binding, `_ensure_fully_coupled_solver` (`dtech="hnlin"`), 3 MEMS material presets (`polysilicon`, `silicon_nitride`, `silicon_dioxide`), and preflight checks flagging missing `DeformingDomain` or `ForceCalculation` traps.
  - [Example 20](examples/20_electrostatic_force.py), [electrostatic force verification report](docs/verification/electrostatic-force.md) with 8 live COMSOL 6.4.0.293 CSVs (`7.09e-10` air-gap error, `1.37e-9` `SiO2` error, `es.unTz = 0.0 N` silent trap check, `-44.3%` cantilever negative control, and `63.3738 V` pull-in vs official `63.4868 V`, `0.178%` err), native COMSOL renders, dashboards, offline unit tests (`tests/unit/test_electrostatic_force.py`), and live test `test_live_electrostatic_force_parallel_plate_and_pull_in`.

## [0.8.3] - 2026-12-18

### Added
- **PV Module Mechanical Load Simulation (COMSOL 6.4 Verified)**:
  - New `pv_module.py`, `pv_module_build`, `pv_module_analyze`, and `pv_module_load_workflow` prompt (26 tools, 5 prompts total) covering `pv_glass_plate_3d`, `pv_laminate_3d` (`glass_backsheet` & `dual_glass`, temperature-dependent `eva`/`poe`), and `pv_framed_3d` (Aluminum 6063-T6 perimeter frame + 4-point IEC 61215 mounting clamps + optional gravity and thermal-expansion coupling).
  - Structured swept hexahedral meshing (`mesh_build(method="swept", source_faces=..., sweep_layers=...)`) and 2D mapped meshing (`method="mapped"`) across `LiveBackend`, `MockBackend`, `BatchBackend`, `ScriptRecorder`, and `java_codegen`.
  - Domain/boundary scoped extrema (`operation="max"|"min"` via `MaxVolume`/`MinVolume`/`MaxSurface`/`MinSurface`/`MaxLine`/`MinLine`) in `field_integrate` and `geometric_nonlinearity` convenience flag in `study_solve`.
  - Verified COMSOL 6.4 `Shell` / `LayeredShell` interfaces, 15 `SolidMechanics` feature tags (`SymmetrySolid`, `Displacement0/1/2`, `SpringFoundation1/2/3`, `Roller`, `ThinElasticLayer`, `RigidConnector`, `Gravity`, `BodyLoad`, `EdgeLoad`, `PointLoad`) with dim-aware alias/property normalization, structural preflight warnings, and 6 PV material presets (`solar_glass`, `eva`, `poe`, `tedlar_backsheet`, `aluminum_6063`, `silicone_adhesive`; 24 presets total).
  - [Example 19](examples/19_pv_module_load.py), [PV module verification report](docs/verification/pv-module-load.md) with 6 live COMSOL 6.4.0.293 CSVs (`0.029%` Navier error, `4.66×` nonlinear membrane-stiffening control, dual-glass neutral-axis check, 4-clamp bidirectional `-2400 → +5400 Pa` sweep & eigenfrequencies, and `-40 °C` cold-snow thermal coupling), light-theme dashboards, and offline unit tests (`tests/unit/test_pv_module.py`).

## [0.8.2] - 2026-12-15

- Add Example 18 for a permanent magnet motor, a turbine stator and a disc brake, with COMSOL 6.4 native exports, offline plots and field statistics.
- Show four fields for the 5 V thermal actuator. Refresh the bilingual gallery, offline demo and verification plots with light backgrounds.
- Use vertical legends in 3D air cathode and electrolyzer plots. The disc brake line comparison remains open.

## [0.8.0] - 2026-12-15

### Remote COMSOL on Linux Slurm and electrothermal actuation

- Build from scratch or inspect and edit an existing MPH file with a local MCP client and remote COMSOL 6.4. Run `comsol-mcp hpc init --ssh-target user@login --remote-workdir /scratch/user/comsol --scheduler slurm --output hpc.toml --check` with your cluster settings.
- Reuse solved checkpoints, boundary catalogs and grouped field queries. Save to a new path with disk reload and SHA-256 checks. Use a persistent server for interactive sessions.
- Explore the three-voltage thermal actuator and air cathode mass transport examples. The 5 V actuator reached 543.92 K and 1.464 µm peak displacement.
- Windows COMSOL 6.4 tests cover inspection, a 3D Joule heating solve, editing a saved model and headless authentication. Linux SSH and Slurm scheduling were tested with mocks. No cluster latency measurement is claimed.

[Setup and verification](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.0/docs/verification/remote-hpc-slurm.md) · [Thermal actuator](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.0/docs/verification/actuator.md) · [中文说明](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.0/README_ZH.md)

本地无需安装 COMSOL，可在远端 Linux 集群建模、修改材料与激励、求解并回传副本。新增电—热—力微执行器和空气电池阴极示例。Windows 真机与 Slurm 模拟验证分开记录。

## [0.7.0] - 2026-12-13

### Added
- **Electrolyzer & Electrochemistry Simulation Support (COMSOL 6.4 Verified)**:
  - Registered physics interfaces (`WaterElectrolyzer`, `SecondaryCurrentDistribution`, `PrimaryCurrentDistribution`, `TertiaryCurrentDistributionNernstPlanck`, `TransportOfDilutedSpecies`, `TransportOfConcentratedSpecies`, `FreeAndPorousMediaFlow`, `BrinkmanEquations`), `ElectrochemicalHeating` multiphysics coupling, and `CurrentDistributionInitialization` study step.
  - 5 electrochemistry/electrolyzer material presets (`nafion_117`, `koh_30wt`, `nickel`, `graphite`, `platinum`) routing `sigmal` to both `def` and `ElectrolyteConductivity` groups.
  - 1D `Interval` primitive, domain + 1D/2D/3D boundary catalogs in `geom_build`, `Edge` mesh generation, physics-level `properties` (`OperationMode="Electrolyzer"`, `H2O="1"`), `boundary_add` nested `parent_feature` sub-feature edits (`alpha_a -> alphaa`, `alpha_c -> alphac`, `V0 -> phisext0`), and multi-step `steps` in `study_solve`.
  - New `field_integrate` MCP tool (`integral`, `average`, `point`, `global` via `IntLine`/`IntSurface`/`IntVolume`/`AvLine`/`AvSurface`/`AvVolume`/`EvalPoint`/`EvalGlobal`) and 1D profile PNG export.
  - Examples [13](examples/13_electrolyzer_polarization.py) (`pem1d`, `alkaline2d`, `scd_thermal`) and [14](examples/14_electrolyzer_showcase_3d.py) (2D/3D staggered rib-channel showcase) plus 3 live COMSOL 6.4 electrolyzer integration tests.

## [0.6.1] - 2026-12-13

### Fixed
- Read back the coupling direction and both bindings for native `FluidStructureInteractionBC` nodes. Preflight flags empty interfaces and unresolved physics tags.
- Reuse existing FreeTri or FreeTet operations with nondefault tags when building meshes and replaying generated scripts.

### Added
- [Example 12](docs/verification/fsi.md) runs an existing COMSOL 6.4 transient two-way FSI tutorial over MCP stdio and compares fluid mesh motion with structural displacement.

## [0.6.0] - 2026-12-13

### Changed
- **MCP migration**. Specify `selection` on every `boundary_add`. For numbered boundaries, pass `inspection_id` from `boundary_inspect` to `boundary_add` or `selection_create`. [Example 07 and migration guide](docs/verification/field-results.md#boundary-inspection).
- Inspect paged boundaries and resolve split axis ends by count and combined measure. Live verifies selected IDs after binding and before solving.

### Added
- Automate a [nine-wavelength Wave Optics sweep](docs/verification/wave-optics.md) over MCP stdio and check reflectance, transmittance and power balance. Set `RefractiveIndex.n` and `RefractiveIndex.ki` through `material_define` with Python replay support.
- Run a three-frequency pressure acoustics example and an eight-point isothermal SOFC example over MCP stdio. See [live checks and model limits](docs/verification/acoustics-sofc.md).
- Configure the default reaction on `ElectrodeSurface` with `er1.*` properties through `boundary_add` and replay the same settings in generated Python.

## [0.5.0] - 2026-12-12

### Added
- Inspect solved datasets by study, select `dataset_tag` and one-based `solution_index` in field queries and exports, and report the source of each result.
- Select COMSOL 6.1–6.4 with `--comsol-version`, inspect installations, and reject mismatched MPh and Java versions. Live numerical checks cover 6.4.
- Add coupling bindings, a machine-readable capability resource, a three-bias electrical heating benchmark, nonisothermal flow controls and a reproducible SVG report.
- Export native Java source with `model_manage(action="export_java")` and run an independent COMSOL Java batch example.

### Fixed
- Map `FrequencyDomain` to the native `Frequency` step. Reuse only a compatible single active step in a study and in the generated Python script.
- Evaluate coordinates and fields together on the selected solution. Reject ambiguous datasets, unprojected complex fields, invalid probe coordinates and contradictory material or boundary selections.
- Check exported column names, node counts and spatial coverage in the verification scripts. Preserve microscopic boundary areas, include all split chip end faces and separate sweep parameter units from field units.
- Resolve `ElectricCurrents` to `ConductiveMedia`. Include native coupling nodes in Python replay and recover native couplings and default elastic-material thermal expansion on reopen.
- Preserve the requested core count and the selected installation in live replay scripts. Flag empty coupling selections at preflight.

## [0.4.0] - 2026-12-11

### Added
- **Zero-License Offline `.mph` Archive Inspector** (`mph_inspector.py`): inspect `.mph` ZIP/XML metadata, parameters, physics/study/mesh tags, binary inventory, and SHA-256 via `comsol-mcp inspect <path>` or `model_manage(action="inspect_file")` without launching COMSOL.
- **Live COMSOL Desktop GUI Session Sharing**: added `--comsol-port` / `--comsol-host` (`COMSOL_MCP_COMSOL_PORT` / `COMSOL_MCP_COMSOL_HOST`), `mph.Client(port=..., host=...)` attach support in `LiveBackend`, and `comsol://guides/live-gui-session`.
- **Embedded Knowledge Base & Expanded Physics Registry**: added `knowledge.py` (`comsol://knowledge/physics-guides`, `comsol://knowledge/troubleshooting`, `comsol://knowledge/best-practices`), `troubleshoot_comsol_issue` prompt, 12 built-in material presets (`titanium`, `gold`, `silver`, `glass`, `fr4`, `pdms`), and Pressure Acoustics / PDE / Battery / ConvectiveHeatFlux tags.
- **Safe Backups & Provenance Fingerprints**: automatic `.bak-YYYYMMDD-HHMMSS` overwrite backups on `model_save`, SHA-256 digests on saved/exported files, and deterministic `model_fingerprint` in `model_preflight_check` and `field_evaluate`.
- **Examples, Integrations & Packaging**: added `examples/06_parametric_sweep.py`, `examples/07_chip_tsv_thermal.py`, Claude Desktop / Claude Code / Cursor / OpenCode configs, `CITATION.cff`, `Dockerfile` + GitHub Packages (`ghcr.io`) publishing, and Official MCP Registry OIDC workflow.

## [0.3.0] - 2026-12-11

### Added
- First packaged release with an offline stdio heat-conduction demo and published COMSOL 6.4.0.293 Windows verification results.

### Fixed
- Keep shared models and asynchronous jobs available across HTTP client reconnects.
- Reject malformed Bearer tokens and bound the asynchronous solve queue.
- Require file operations to target regular files and invalidate cached readiness after changes to the model.
- Start the COMSOL JVM correctly when hosted by the Windows stdio MCP server.

### Security
- **Workspace Path Sandboxing** (`--workspace-dir` / `COMSOL_MCP_WORKSPACE_DIR`) and per-operation file extension allowlists across `model_open`, `model_save`, `result_export`, and CAD `Import`.
- **Authenticated Streamable-HTTP Transport** (`--auth-token` / `COMSOL_MCP_AUTH_TOKEN`): refuses unauthenticated non-loopback binds (`0.0.0.0`) by default and verifies Bearer tokens in constant time via FastMCP `TokenVerifier`.
- **Tag Validation & Codegen Injection Guard**: validates all COMSOL node tags (`^[A-Za-z][A-Za-z0-9_]{0,63}$`) and sanitizes generated Python identifiers with `safe_ident()`.
- Added [SECURITY.md](SECURITY.md) and GitHub Issue / PR templates.

### Fixed
- **Atomic Node Rollback on Partial Failure**: `geom_add_primitive`, `geom_operation`, `selection_create`, `material_define`, `boundary_add`, `multiphysics_add`, and local mesh refinements now remove partially created COMSOL nodes on property error so AI agents can retry with the same tag cleanly.
- **`model_open` Full State Synchronization**: loading an existing `.mph` file now inspects and syncs `materials`, `physics` (`getType()`), `mesh.built`/`num_elements`, `studies`, `solved` status, and emits `client.load(...)` in `ScriptRecorder`.
- **Thread-Safety & Bounded Jobs**: unified `BaseModelState`, protected all `LiveBackend` state/recorder mutations under `self._lock`, and bounded `JobManager` completed job retention (`max_completed_jobs=200`).
- **Diagnostics & CI**: fixed `doctor` `WindowsPath` list serialization, added active-axis detection in `MockBackend` capacitor synthesis, and added `mypy src` + `examples` linting to CI.

## [0.2.0] - 2026-12-11

### Added
- **Spatial Boundary Catalog** in `geom_build`: automatically measures per-boundary bounding boxes, centroids, surface areas/lengths, and semantic orientation tags (`x_min`, `x_max`, `y_min`, `y_max`, `z_min`, `z_max`, `planar_*`, `curved_or_oblique`) via `geom.measureFinal()`, eliminating blind entity-ID guessing by AI agents.
- **Immediate Selection Verification** in `selection_create`: returns `matched_entities` right after creation and warns when 0 entities match.
- **Physics-to-Material Cross-Preflight Checks** in `model_preflight_check`: detects missing `thermalconductivity`, `youngsmodulus`/`poissonsratio`, `relativepermittivity`, `density`/`dynamicviscosity`, and `ThermalExpansion` coupling dependencies before solving.
- **Runnable Multi-Physics Benchmark Suite (`examples/`)**: 4 standalone analytical-validation scripts (`01_heat_conduction_3d.py`, `02_cantilever_beam_3d.py`, `03_parallel_plate_capacitor_3d.py`, `04_coupled_thermal_expansion_3d.py`) supporting both `--backend mock` and `--live` COMSOL 6.4 execution.

### Fixed
- **COMSOL 6.4 `ThermalExpansion` Multiphysics Coupling**: updated `LiveBackend.multiphysics_add` and `ScriptRecorder` from deprecated 6.2 `Tref` syntax to verified COMSOL 6.4 properties (`editModelInputs`, `minput_temperature_src`/`minput_temperature`, `minput_strainreferencetemperature_src`/`minput_strainreferencetemperature`, optional `alpha_mat`/`alpha`).
- **JPype-Safe Standalone Codegen (`codegen.py`)**: replaced raw list/`json.dumps` formatting with exact `jpype.JArray`/`JInt`/`JBoolean`/`JDouble` codegen, enforced `entitydim`-first ordering on selections, added `local_refinements` mesh codegen, and emitted locale-safe `std.label(study_tag)`.
- Widened `boundary_add` `properties` schema to `dict[str, Any]` so vector properties like `BoundaryLoad.forceReferenceArea` pass MCP Pydantic validation.

## [0.1.0] - 2026-12-11

### Added
- Initial release of `comsol-mcp` with FastMCP (`stdio` and `streamable-http` transports).
- 18 structured MCP tools covering diagnostics, model lifecycle, parameters, geometry, selections, materials, physics, boundaries, multiphysics coupling, meshing, preflight validation, sync/async solving, field evaluation, and PNG/CSV export.
- 3 MCP resources (`comsol://api/verified-tags/6.4`, `comsol://model/{model_id}/tree`, `comsol://model/{model_id}/script`) and 1 guided simulation prompt (`guided_simulation_workflow`).
- Deterministic COMSOL 6.0–6.4 Java API guardrail layer (`registry`, `selections`, `expressions`, `preflight`).
- COMSOL 6.4 `LiveBackend` defaulting to `client-server` mode to prevent the embedded JVM `HeatTransfer` ASHRAE/SLF4J crash.
- Deterministic `MockBackend` with realistic 3D synthetic fields, PNG/CSV export, and standalone `mph` Python `ScriptRecorder`.
- CLI (`comsol-mcp serve`, `comsol-mcp doctor`), Codex CLI integration files, and cross-platform GitHub Actions CI/Release workflows.
