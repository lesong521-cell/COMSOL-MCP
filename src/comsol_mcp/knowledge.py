"""Embedded COMSOL Multiphysics knowledge guides and troubleshooting references."""

from __future__ import annotations


def get_physics_guides_markdown() -> str:
    """Describe recipes and their evidence limits."""
    return """# COMSOL Physics Quick Guides

Use comsol://api/capabilities for evidence. Target 6.1–6.4 with --comsol-version.
Live benchmarks cover specific models on 6.4. Check modules with comsol_doctor(check_live=True).

## 1. Heat Transfer (`HeatTransfer`)
- **Session requirement (6.4)**: Always use `--session client-server` (default). `stand-alone` triggers an ASHRAE SQLite/SLF4J crash in the embedded JVM.
- **Required material properties**: `thermalconductivity` (and `density`, `heatcapacity` for transient solves).
- **Verified boundaries**:
  - `TemperatureBoundary` (`T0`, e.g. `"300 [K]"`)
  - `BoundaryHeatSource` (`Qb`, surface flux e.g. `"1e6 [W/m^2]"`)
  - `HeatFluxBoundary` (`q0`) / `ConvectiveHeatFlux` (`h`, `Text`)
  - `HeatSource` (`dim=3`, `Q0`)

## 2. Solid Mechanics (`SolidMechanics`)
- **Required material properties**: `youngsmodulus`, `poissonsratio`, `density`.
- **Verified boundaries**:
  - `Fixed` (note: tag is `Fixed`, not `FixedConstraint`)
  - `BoundaryLoad` (`forceType`, `forceReferenceArea` — accepts vector/array values via JPype `JArray`, `pressure`)
- **Thermal Expansion coupling**: Call `multiphysics_add(..., coupling="ThermalExpansion", options={"solid_tag": "solid", "Tref": "293.15 [K]", "temp_expr": "T"})`. Automatically uses COMSOL 6.4 `lemm1` `editModelInputs` under the hood.

## 3. Electrostatics (`Electrostatics`)
- **Required material properties**: `relativepermittivity`.
- **Verified boundaries**: `ElectricPotential` (`V0`), `Ground`, `SurfaceChargeDensity` (`rhoqs`).

## 4. Laminar Flow (`LaminarFlow`)
- **Required material properties**: `density`, `dynamicviscosity`.
- **Verified boundaries**: `InletBoundary` (`U0in`), `OutletBoundary` (`p0`), `Wall`.

## 5. Coupled models
- Joule heating uses ElectricCurrents (Java ConductiveMedia), HeatTransfer and
  multiphysics_add(coupling="JouleHeating", options={"ec_tag":"ec","heat_tag":"ht"}).
  Specify electricconductivity and thermalconductivity. Check V, ec.Qh and T.
- For a single fluid region use LaminarFlow and HeatTransferInFluids with
  NonIsothermalFlow (flow_tag, heat_tag). Inspect the selected domain count.
- For a preconfigured fluid-structure model, open a copy and inspect
  FluidStructureInteractionBC. Check Fluid_physics, Structure_physics, CouplingType,
  selected_entities and study activation. FullyCoupled requires a suitable moving
  mesh setup for large deformations. See example 12 for a transient MEMS case.
- AcousticStructureBoundary (acoustic_tag, solid_tag) needs a fluid-solid boundary.
  Node creation has been checked. The duct benchmark below has no structural coupling.
- With multiple interfaces, bind the intended tags explicitly. For native COMSOL
  types outside these recipes, pass Java properties and verify them in the model.

## 6. Pressure Acoustics (`PressureAcoustics`) & PDE Interfaces
- Example 09 sets density and soundspeed, prescribes Pressure (p0) at x_min, and leaves all other walls rigid. Use FrequencyDomain with plist="100 200 400". Export real(acpr.p_t) with solution_index=1, 2, 3 to retain the sign.
- **Acoustics**: `SoundHard`, `SoundSoft`, `Pressure` (`p0`), `Impedance` (`Zn`), `NormalVelocity` (`nvel`), `PlaneWaveRadiation`, `SphericalWaveRadiation`.
- **PDE interfaces**: `CoefficientFormPDE`, `GeneralFormPDE`, `WeakFormPDE` with `DirichletBoundary` (`r`), `FluxBoundary` (`g`, `q`), `ZeroFluxBoundary`.

## 7. Isothermal SOFC (`SecondaryCurrentDistribution`)
- Example 10 models a dense electrolyte between two equipotential electrode surfaces.
  Set sigmal_mat=userdef and sigmal=oxide.def.sigmal on an Electrolyte domain feature.
- Use boundary_add with ElectrodeSurface. Set phisext0 on the surface and
  er1.Eeq, er1.i0 and er1.ElectrodeKinetics=ButlerVolmer on its default reaction.
  Set er1.editModelInputs=true, er1.minput_temperature_src=userdef and
  er1.minput_temperature=Tcell explicitly. Surface temperature alone left the
  reaction at its default in the 6.4 check.
- Rebuild geometry and mesh after param_set. Check phil and cd.Ilx after each
  stationary solve. Gas activities are fixed. Flow and heat transport are omitted.

## 8. Wave Optics (`ElectromagneticWavesFrequencyDomain`, alias `ewfd`)
- Example 11 uses material_define with {"RefractiveIndex.n":"1.5","RefractiveIndex.ki":"0"}
  for a 200 nm lossless film and n=1, ki=0 for vacuum. Check each domain selection.
- Use tag ewfd. Set Scattering with IncidentField=EField and E0i=["0","1[V/m]","0"]
  on x_min, Scattering without excitation on x_max, PerfectMagneticConductor on
  both z faces and default PEC on both y faces for normal incidence along +x.
- Use FrequencyDomain with plist="c_const/(800[nm]) c_const/(600[nm])".
  Export real(ewfd.Ey) and imag(ewfd.Ey) at the same one-based solution_index.
  Subtract the unit incident field at the input before squaring its magnitude.

## 9. Water Electrolyzers & Electrochemistry (`WaterElectrolyzer`, `SecondaryCurrentDistribution`)
- **Geometry**: 1D MEA stacks use `Interval` (`coord: ["0", "L_gdl", "L_gdl+L_mem", "2*L_gdl+L_mem"]`), 2D/3D rib-channel cells use `Rectangle` / `Block` arrays. `geom_build` returns both `domains` and `boundaries`.
- **Material conductivity (`sigmal`)**: `material_define` automatically routes `sigmal` / `nafion_117` / `koh_30wt` into BOTH `def` (for `oxide.def.sigmal`) and `ElectrolyteConductivity` (for native `from_mat`).
- **WaterElectrolyzer thermodynamics (6.4)**: `physics_add` auto-sets `DefaultElectrodeReactionSettings.OperationMode="Electrolyzer"` and `H2GasMixture/O2GasMixture.H2O="1"` unless overridden (the raw Java API defaults to `FuelCell` and `H2O="0"`).
- **Sub-feature configuration**: `boundary_add(..., parent_feature="es_ano/er1", mode="update")` or `"ecph1/pot1"` configures nested reaction kinetics (`i0_ref`, `alphaa`/`alphac` without underscores) and applied cell voltage without touching read-only parent selections.
- **Multiphysics & solve**: Couple electrochemistry/electrolyzer heat sources to `HeatTransfer` via `multiphysics_add(..., coupling="ElectrochemicalHeating")`. Solve with 2-step `study_solve(steps=[{"tag":"cdi","type":"CurrentDistributionInitialization"},{"tag":"stat","type":"Stationary"}])` and integrate total electrode current (`we.itot`, `cd.itot`) with `field_integrate`.
"""


def get_troubleshooting_markdown() -> str:
    """Return top COMSOL + MPh + JPype failure modes and exact remediations."""
    return """# COMSOL MCP Troubleshooting Guide

1. **COMSOL 6.4 `HeatTransfer` crashes immediately in Python**
   - *Cause*: Embedded JVM in `stand-alone` mode fails initializing ASHRAE SQLite/SLF4J.
   - *Fix*: Run with `--session client-server` (already the `comsol-mcp` default).

2. **Model edits fail with "Unknown boundary entity ID"**
   - *Cause*: Guessing face indices `1..6` blindly on transformed or boolean geometries.
   - *Fix*: Call `geom_build`, then `boundary_inspect`. Pass its `inspection_id` with numbered boundaries. Read the spatial catalog (`x_min`, `x_max`, `centroid`, `bbox`), or use `selection_create` and check `matched_entities`.

3. **`material.set(...)` throws a Java property error**
   - *Cause*: COMSOL stores material data in property groups such as `def`, `RefractiveIndex`, and `ElectrolyteConductivity`.
   - *Fix*: Use `material_define` (supports 17 built-in presets incl. `nafion_117`, `koh_30wt`, `nickel`, `graphite`, `platinum`) which routes property groups automatically.

4. **`BallSelection` radius ignored or `entitydim` rejected**
   - *Cause*: COMSOL Java API uses `Ball` (no `Selection` suffix), `r` instead of `radius`, and string `entitydim` set before coordinates.
   - *Fix*: `selection_create` auto-normalizes these and reports matched entity counts immediately.

5. **`model_save` fails overwriting an already-loaded `.mph` file**
   - *Cause*: COMSOL Desktop / Server holds a session lock on the open file handle.
   - *Fix*: `comsol-mcp` creates a `.bak-YYYYMMDD-HHMMSS` backup before saving and falls back to a unique filename if COMSOL holds an exclusive lock.

6. **Live GUI updates not visible in COMSOL Desktop**
   - *Cause*: Server started its own private client instead of sharing one server port.
   - *Fix*: Launch `comsol mphserver -port 2036`, attach COMSOL Desktop (`File -> Client Server -> Connect to Server`), and run `comsol-mcp serve --comsol-port 2036`.

7. **Boundary `max()`, `min()`, or `if()` expression evaluates to `0`**
   - *Cause*: Client API evaluation limitations on boundary expressions.
   - *Fix*: Evaluate nodal fields via `field_evaluate` (computes exact NumPy stats + nearest-node probes).

8. **Only one `mph.Client` allowed per Python process**
   - *Cause*: COMSOL `ModelUtil` JVM singleton constraint.
   - *Fix*: Reuse the single long-lived MCP server session and call `model_manage(action='close')` on finished models.

9. **Electrolyzer reversible potential wrong (`we.Eeq_to2gder1 < 0`) or `sigmal` ignored**
   - *Cause*: Raw Java API `WaterElectrolyzer` defaults to `OperationMode="FuelCell"` + `H2O="0"`, `ElectrodeReaction` uses `alphaa`/`alphac` (no underscores), and `SecondaryCurrentDistribution` reads `sigmal` from `ElectrolyteConductivity` rather than `def`.
   - *Fix*: `physics_add`, `material_define`, and `boundary_add` normalize all three automatically; use 2-step `CurrentDistributionInitialization` + `Stationary` in `study_solve`.
"""


def get_best_practices_markdown() -> str:
    """Return the recommended verification-first simulation workflow."""
    return """# Verification-First COMSOL Workflow Best Practices

1. **Preflight your environment (`comsol_doctor`)**: Verify COMSOL version, `client-server` mode, and licensed modules before building.
2. **Inspect existing `.mph` archives offline (`model_manage(action='inspect_file')`)**: Check parameters, physics tags, mesh/solution binaries, and SHA-256 without booting a JVM.
3. **Parameterize with explicit units (`param_set`)**: Always attach COMSOL unit brackets such as `"0.1 [m]"` or `"400 [K]"`.
4. **Resolve boundaries geometrically (`geom_build` + `boundary_inspect`)**: Never hardcode boundary IDs before inspecting bounds and centroids.
5. **Run `model_preflight_check` before every `study_solve`**: Catch missing material properties (`youngsmodulus`, `thermalconductivity`, `relativepermittivity`) and missing multiphysics couplings early.
6. **Verify mesh convergence & provenance**: Compare coarse vs. normal/fine meshes, track `model_fingerprint` across `model_preflight_check` and `field_evaluate`, and export standalone `mph` Python scripts (`export_script`) + SHA-256 verified CSV/PNG outputs.
"""
