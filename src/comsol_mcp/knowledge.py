"""Embedded COMSOL Multiphysics knowledge guides and troubleshooting references."""

from __future__ import annotations


def get_physics_guides_markdown() -> str:
    """Describe recipes and their evidence limits."""
    return r"""# COMSOL Physics Quick Guides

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

## 2. Solid Mechanics (`SolidMechanics`) & Thin Shells (`Shell`, `LayeredShell`)
- **Required material properties**: `youngsmodulus`, `poissonsratio`, `density`.
- **Verified COMSOL 6.4 `SolidMechanics` features**:
  - `Fixed` (tag is `Fixed`, not `FixedConstraint`), `SymmetrySolid` (not `Symmetry`), `Roller`
  - `Displacement2` (dim=2), `Displacement1` (dim=1), `Displacement0` (dim=0) — not `PrescribedDisplacement` (`Direction=['0','0','1']`, `U0=['0','0','0']`)
  - `SpringFoundation2` (dim=2), `SpringFoundation3` (dim=3), `ThinElasticLayer`, `RigidConnector`
  - `BoundaryLoad` (`forceType='ForceArea'` + `forceReferenceArea` OR `forceType='FollowerPressure'` + `pressure`; note `'Pressure'` is auto-corrected to `'FollowerPressure'`)
  - `Gravity` (`dim=3`, `g=['0','0','-g_const']`), `BodyLoad`, `EdgeLoad`, `PointLoad`
- **Thin laminates & large deflection**: Use `mesh_build(method='swept', source_faces=..., sweep_layers=1)` for high-aspect-ratio 3D stacks and `study_solve(..., geometric_nonlinearity=True)` whenever $w_{\max} > 0.5\,h$. Integrate `solid.RFz` on constrained faces to verify static force equilibrium, and use `field_integrate(operation='max', entity_dim=3, ...)` for per-domain peak principal stress `solid.sp1` or `solid.mises`.
- **Thermal Expansion coupling**: Call `multiphysics_add(..., coupling="ThermalExpansion", options={"solid_tag": "solid", "Tref": "293.15 [K]", "temp_expr": "T"})`. Automatically uses COMSOL 6.4 `lemm1` `editModelInputs` under the hood.

## 3. Electrostatics (`Electrostatics`) & Electromechanics (`ElectromechanicalForces`)
- **Required material properties**: `relativepermittivity` (plus `youngsmodulus`, `poissonsratio`, `density` for electromechanical coupling).
- **Verified boundaries & domains**: `ElectricPotential` (`V0`), `Ground`, `SurfaceChargeDensity` (`rhoqs`), `DomainTerminal` (`TerminalName`, `TerminalType='Voltage'`, `V0`), `Terminal`, `ForceCalculation` (`ForceName`), `ChargeConservationSolid`, `FreeSpace`, `SymmetryPlane`, `GlobalEquations` (dim=0, `name`, `equation`, `initialValueU`).
- **Moving Mesh & Coupling**: Add `multiphysics_add(..., coupling="ElectromechanicalForces", options={"solid_tag": "solid", "es_tag": "es", "deforming_domains": [...], "mesh_symmetry_boundaries": [...]})`. Internally enables `comp.defineAllFrames(True)` and calls 2-arg `comp.common().create(tag, 'DeformingDomain')`.
- **Verified force/energy variables**: `es.Forcez_<ForceName>`, air-side Maxwell stress `es.dnTz` (do NOT use `es.unTz`), global electric energy `es.intWe` (do NOT use `EvalGlobal("es.We")`), and capacitance `es.C11` (avoid `V0=0` terminal singularity).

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
- **2-Call Fast Path**: Call `electrolyzer_build(topology=..., params=...)` (`pem_1d`, `alkaline_2d`, `scd_thermal_2d`, `rib_channel_2d`, `rib_channel_3d`), then `electrolyzer_analyze(model_id=..., voltages=[...], output_dir=...)` to solve a native Stationary `auxiliary_sweep` with continuation, compute H2 flux/rate/HHV/LHV/overpotentials, verify charge & energy conservation, and export CSV/PNG/dashboard/Python replay.
- **Custom Geometry & Subset Boundaries**: 1D MEA stacks use `Interval` (`coord: ["0", "L_gdl", "L_gdl+L_mem", "2*L_gdl+L_mem"]`), 2D/3D rib-channel cells use `Rectangle` / `Block` arrays. For partitioned electrodes/channels on the same axis end, call `boundary_inspect(position="y_min", allow_subset=True)` before `boundary_add`.
- **Material conductivity (`sigmal`)**: `material_define` automatically routes `sigmal` / `nafion_117` / `koh_30wt` into BOTH `def` (for `oxide.def.sigmal`) and `ElectrolyteConductivity` (for native `from_mat`).
- **WaterElectrolyzer thermodynamics (6.4)**: `physics_add` auto-sets `DefaultElectrodeReactionSettings.OperationMode="Electrolyzer"` and `H2GasMixture/O2GasMixture.H2O="1"` unless overridden (the raw Java API defaults to `FuelCell` and `H2O="0"`).
- **Sub-feature configuration**: `boundary_add(..., parent_feature="es_ano/er1", mode="update")` or `"ecph1/pot1"` configures nested reaction kinetics (`i0_ref`, `alphaa`/`alphac` without underscores) and applied cell voltage without touching read-only parent selections.
- **Multiphysics & Auxiliary Sweep**: Couple electrochemistry/electrolyzer heat sources to `HeatTransfer` via `multiphysics_add(..., coupling="ElectrochemicalHeating")`. Solve with 2-step `study_solve(steps=[{"tag":"cdi","type":"CurrentDistributionInitialization"},{"tag":"stat","type":"Stationary"}], auxiliary_sweep={"param":"E_cell","values":[1.5,1.7,1.9],"unit":"V"})` so COMSOL solves the entire polarization curve in one call without remeshing; integrate total electrode current (`we.itot`, `cd.itot`) and heat flux (`ht.ntflux`) with `field_integrate`.

## 10. Air-Battery Cathode Mass Transport (`DilutedSpecies` + `SecondaryCurrentDistribution`)
- **2-Call Fast Path**: Call `air_cathode_build(topology=..., params=...)` (`air_cathode_1d` or `air_cathode_2d`), then `air_cathode_analyze(model_id=..., voltages=[...], output_dir=...)` to solve coupled O2 diffusion + concentration-dependent ORR kinetics (`ConcentrationDependentKinetics`), quantify limiting current `j_lim = 4*F*D_eff*c_air/L_gdl`, under-rib O2 starvation, Faraday O2 mass conservation, and export CSV/PNG/dashboard/Python replay.
- **COMSOL 6.4 Java API mappings**: `DilutedSpecies` (not `TransportOfDilutedSpecies`) defines `cdm1` (`D_c` 9-element tensor), `Concentration` (`species=['1']`, `c0=['c_air']`), and `FluxBoundary` (`species=['1']`, `J0=['cd.iloc_er1/(4*F_const)']`). On `SecondaryCurrentDistribution` cathode `er1`, set `ElectrodeKinetics='ConcentrationDependentKinetics'`, `CO='max(c, 1e-9 [mol/m^3])/c_air'`, `CR='1'`.
- **Conservative O2 flux**: Use `tds.ntflux_c` (weak-form normal total flux) in `field_integrate` on 2D air-inlet boundaries rather than `-tds.tflux_cy`, avoiding rib-corner gradient error on Dirichlet boundaries.

## 11. PV Module Mechanical Load Simulation (`SolidMechanics` + Swept Hexahedra + Nonlinearity)
- **2-Call Fast Path**: Call `pv_module_build(topology=..., params=...)` (`pv_glass_plate_3d`, `pv_laminate_3d`, or `pv_framed_3d`), then `pv_module_analyze(model_id=..., pressures_Pa=[600, 1200, 2400, 3600, 5400], include_eigenfrequency=True, output_dir=...)` to solve IEC 61215 static wind/snow loads with geometric nonlinearity and continuation, check `solid.RFz` static force equilibrium, extract layer-wise peak principal stresses (`solid.sp1` in front glass & silicon cells, `solid.mises` in Al 6063 frame), evaluate modal eigenfrequencies (`freq`), and export CSV/PNG/dashboard/Python replay.
- **PV Material Presets**: Built-in `solar_glass` (tempered soda-lime glass, $E = 72\text{ GPa}$, $\nu = 0.22$, $\rho = 2500\text{ kg/m}^3$), `eva`, `poe`, `tedlar_backsheet`, `aluminum_6063`, `silicone_adhesive`, and `silicon`. EVA/POE modulus adapts automatically to `operating_temperature_C` (e.g. cold snow load `-40 °C` vs hot wind load `+85 °C`).
- **Why geometric nonlinearity matters**: Under IEC 61215 `+5400 Pa` snow load, PV center deflection exceeds glass thickness ($w_{\max} \gg h$). Linear small-strain theory can overestimate deflection by 3–5×; always keep `geometric_nonlinearity=True` with an `auxiliary_sweep` load ramp (`continuation='last'`).

## 12. Electrostatic Force & MEMS Pull-In (`Electrostatics` + `SolidMechanics` + Moving Mesh)
- **2-Call Fast Path**: Call `electrostatic_force_build(topology=..., params=...)` (`es_parallel_plate_3d`, `es_cantilever_3d`, or `es_pull_in_2d`), then `electrostatic_force_analyze(model_id=..., sweep_values=[...], output_dir=...)` to solve coupled electromechanics with `DeformingDomain` moving mesh, verify 4-way force agreement (`ForceCalculation`, `es.dnTz`, `solid.RFz`, analytical/virtual-work), track exact fold-bifurcation pull-in voltage via `GlobalEquations`, and export CSV/PNG/dashboard/Python replay.
- **MEMS Material Presets**: Built-in `polysilicon` ($E=160\text{ GPa}$, $\nu=0.22$, $\rho=2320\text{ kg/m}^3$), `silicon_nitride`, `silicon_dioxide`, `silicon`, and `air`.

## 13. Electromagnetics (`InductionCurrents`, `ElectromagneticWaves`, `MagnetostaticsNoCurrents`)
- **2-Call Fast Path**: Call `electromagnetics_build(topology=..., params=...)` (`em_parallel_wires_2d`, `em_induction_heating_2daxi`, or `em_cavity_resonator_3d`), then `electromagnetics_analyze(model_id=..., output_dir=...)` to solve Ampere force, frequency-stationary induction heating, or RF TE101 eigenfrequency/Q factor, and export real-machine COMSOL native PNGs (`format='native_png'`).
- **COMSOL 6.4 Java API facts**: Use `InductionCurrents` (`mf`), not `MagneticFields`. Add `AmperesLawSolid` on conducting/magnetic solid domains (default `FreeSpace` silently ignores conductivity/permeability). Mirror `relativepermittivity`/`relativepermeability` to `relpermittivity`/`relpermeability` in `propertyGroup('def')` (handled automatically by `material_define`). For 2D axisymmetric models, integrate `2*pi*r*mf.Qrh` and `2*pi*r*ht.ntflux` explicitly. For 3D RF `Impedance` walls, assign boundary material with `entity_dim=2` and `surfaceImpedanceDefinition='fromMaterial'`.
- **Native raw PNG export**: `result_export(..., format='native_png')` uses COMSOL's own `PlotGroup` + `Image` exporter (including `Revolve2D` 3D cutaway renders for 2D axisymmetric models).

## 14. Lithium Crystallization / Plating & Dendrite Growth (`SecondaryCurrentDistribution`, `TertiaryCurrentDistributionNernstPlanck`, Deformed Geometry)
- **2-Call Fast Path**: Call `lithium_plating_build(topology=..., params=...)` (`li_dendrite_growth_2d` with `dc` or `pulse_reverse`, `li_dendrite_tertiary_2d`, or `li_plating_1d_onset`), then `lithium_plating_analyze(model_id=..., output_dir=...)` to solve transient plating with Deformed Geometry and export native COMSOL PNGs.
- **COMSOL 6.4 Java API facts**: `ElectrodepositionSecondary`/`ElectrodepositionTertiaryNP` require `DepositingElectrodeSurface` (not `ElectrodeSurface`). For `SecondaryCurrentDistribution` / `TertiaryCurrentDistributionNernstPlanck`, set depositing `Species`/`Ms`/`rhos` as `String[]`, enable `comp.defineAllFrames(True)`, and attach 2-arg `comp.common().create()` nodes (`DeformingDomainDeformedGeometry`, `PrescribedNormalMeshDisplacementDeformedGeometry`, `PrescribedNormalMeshVelocityDeformedGeometry`). On `TertiaryCurrentDistributionNernstPlanck`, `ElectrodeReaction` defaults to `i0Type='MassActionLaw'` (`i0_ref=5e-3 A/m^2`); set `i0Type='userdef'` when supplying `i0`.
- **Electromagnetic & Battery Material Presets**: `annealed_copper`, `soft_iron`, `electrical_steel`, `ndfeb_magnet`, `lithium_metal`, `li_pf6_ec_emc`, `nmc_cathode`.

## 15. Ultrasonic Nondestructive Testing (NDT) (`ElasticWavesTimeExplicit`, `PressureAcousticsTimeExplicit`, `ModeAnalysis`)
- **2-Call Fast Path**: Call `ultrasonic_ndt_build(topology=..., params=...)` (`ut_pulse_echo_2d`, `ut_angle_beam_2d`, `ut_immersion_2d`, or `ut_lamb_dispersion_2d`), then `ultrasonic_ndt_analyze(model_id=..., output_dir=...)` to solve transient dG-FEM explicit wave propagation or SAFE cross-section `ModeAnalysis` dispersion, verify wave speeds / ToF / Snell refraction / fluid-solid transmission / Rayleigh-Lamb phase velocities, and export native COMSOL PNGs.
- **Ultrasonic Material Presets**: `pzt_5h` (official COMSOL 6.4 column-major `StressCharge` tensors), `acrylic_pmma`, `carbon_steel`, `alumina_epoxy`, `tungsten_epoxy`, plus `water` (`soundspeed=1480 [m/s]`) and `air` (`soundspeed=343 [m/s]`).
- **COMSOL 6.4 Java API facts**: Transient FEM pressure acoustics is `TransientPressureAcoustics` (`actd`, NOT `PressureAcousticsTransient`). In `ElasticWavesTimeExplicit` (`elte`), use `PrescribedVelocity`, `Symmetry` (NOT `SymmetrySolid`), `Fracture` (zero-thickness crack), and 3-component vectors for `forceReferenceArea` / `v` even in 2D. `AcousticStructureBoundaryTimeExplicit` starts with an empty selection `[]` unless `.selection().all()` is called. 2D plane-strain PZT requires `comp.coordSystem().create(tag, geom_tag, 'VectorBase')` with `outofplane='1'` and `base=[['1','0','0'],['0','0','1'],['0','1','0']]`.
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

10. **Air-battery cathode `TransportOfDilutedSpecies` / `Flux` / `species=[True]` fails in COMSOL 6.4**
    - *Cause*: COMSOL 6.4 Java API uses `DilutedSpecies` (not `TransportOfDilutedSpecies`), `FluxBoundary` (not `Flux`), `String[]` `species=['1']` (no `boolean[]` overload), `ConcentrationDependentKinetics` with `CO`/`CR`, and `tds.ntflux_c` for conservative 2D boundary O2 flux.
    - *Fix*: `physics_add` and `boundary_add` auto-normalize all of these; or use `air_cathode_build` + `air_cathode_analyze`.

11. **Remote Linux / Slurm `comsol mphserver` hangs on interactive auth & fails to write `-portfile`**
    - *Cause*: Without an existing `login.properties`, `comsol mphserver` prompts interactively for credentials on stdin (timing out under Slurm), while `-login never` exits immediately with "Login information not found".
    - *Fix*: Launch with `comsol mphserver -silent -login auto -port 0 -portfile $PORTFILE -multi on -autosave off -np 4 -prefsdir $PREFSDIR` (see `comsol-mcp hpc slurm-script --mode mphserver`), or use `--backend batch --batch-transport ssh --scheduler slurm` which compiles/executes pure COMSOL 6.4 Java (`comsol compile` + `comsol batch -np 4 -nosave`) with `-prefsdir` security permissions isolated per job.

12. **`comsolbatch` Java code throws `RuntimePermission` (`getenv`) or `FilePermission` (`write`)**
    - *Cause*: COMSOL's default batch security preferences block `System.getenv(...)` and arbitrary `FileOutputStream` writes.
    - *Fix*: `comsol-mcp` (`--backend batch`) bakes job paths directly into generated Java literals and passes an isolated per-job `-prefsdir` with `security.external.enable=off` and `security.external.filepermission=all`, leaving `~/.comsol` untouched.

13. **Thin 3D PV laminates fail `FreeTet` meshing or structural feature tags (`Symmetry`, `PrescribedDisplacement`, `SpringFoundation`, `forceType='Pressure'`) fail in COMSOL 6.4**
    - *Cause*: COMSOL 6.4 `SolidMechanics` uses `SymmetrySolid`, dimension-suffixed `Displacement2`/`Displacement1`/`Displacement0` and `SpringFoundation2`/`SpringFoundation3`, `BoundaryLoad.forceType='FollowerPressure'` (or `'ForceArea'`), and reaction force `solid.RFz` (not `solid.Tz`). Ultra-thin layers (0.18 mm Si, 0.45 mm EVA across 2 m span) create ill-conditioned silver tetrahedra under `FreeTet`.
    - *Fix*: `boundary_add` auto-corrects these tags/properties; use `mesh_build(method='swept', source_faces=..., sweep_layers=1)` for structured hexahedral layers and `study_solve(..., geometric_nonlinearity=True)` (or `pv_module_build` + `pv_module_analyze`).

14. **Electrostatic force / Moving Mesh / Pull-In silent traps in COMSOL 6.4**
    - *Cause*: (a) `comp.common().create(tag, 'DeformingDomain', 'geom1')` fails with unknown model `'geom1'`, and omitting `comp.defineAllFrames(True)` fails compilation; (b) `ElectromechanicalForces` requires `Solid_physics` and `Electrostatics_physics` (not `Structure_physics`); (c) `EvalGlobal('es.We')` fails because `es.We` is energy density (use `es.intWe`); (d) `es.unTz`, `up(es.dnTz)`, and `down(es.dnTz)` silently return `0.0 N` on air-solid interfaces (use `es.dnTz`); (e) `DomainTerminal` with `V0=0` gives `es.C11=NaN`; (f) direct voltage sweeps diverge at pull-in instead of capturing the fold bifurcation.
    - *Fix*: `multiphysics_add(coupling='ElectromechanicalForces', options={..., 'deforming_domains': [...]})` handles `defineAllFrames(True)` and 2-arg `comp.common().create`, and `electrostatic_force_build` / `electrostatic_force_analyze` implement 4-way force checks plus `GlobalEquations` displacement-controlled pull-in tracking.

15. **Electromagnetics `MagneticFields` / `ConvectiveHeatFlux` / `relpermittivity` / `2*pi*r` traps in COMSOL 6.4**
    - *Cause*: (a) `comp.physics().create('mf', 'MagneticFields', ...)` fails (use `InductionCurrents`); (b) `HeatTransfer` rejects direct `ConvectiveHeatFlux` (use `HeatFluxBoundary` with `HeatFluxType='ConvectiveHeatFlux'`); (c) `InductionCurrents.Coil` fails if only `relativepermittivity` is set in `def` (needs `relpermittivity`); (d) omitting `AmperesLawSolid` silently leaves solid domains as `FreeSpace` (`0 W` induction heating); (e) 2D axisymmetric `IntSurface('mf.Qrh')` and `IntLine('ht.ntflux')` do not auto-multiply by `2*pi*r`; (f) RF `emw` fails physics-controlled `autoMeshSize` on eigenfrequency studies and needs `entity_dim=2` material selection for `Impedance(surfaceImpedanceDefinition='fromMaterial')`.
    - *Fix*: `registry.py` auto-aliases `MagneticFields` and `ConvectiveHeatFlux`, mirrors `relpermittivity`/`relpermeability`, and `material_define(..., entity_dim=2)` assigns boundary wall materials cleanly; `electromagnetics_build` / `electromagnetics_analyze` apply all guards automatically.

16. **Lithium Plating / Deformed Geometry / `TertiaryCurrentDistributionNernstPlanck` traps in COMSOL 6.4**
    - *Cause*: (a) `ElectrodepositionSecondary` / `ElectrodepositionTertiaryNP` reject `ElectrodeSurface` (use `DepositingElectrodeSurface`); (b) `Box` selection defaults to `condition='intersects'`, dropping corner segments on curved/Gaussian electrodes and causing mesh shear; (c) `TCD` `ElectrodeReaction` defaults to `i0Type='MassActionLaw'` (`i0_ref=5e-3 A/m^2`), silently ignoring `i0` unless `i0Type='userdef'`; (d) `2D` axisymmetric dataset revolution uses `Revolve2D` (not `Revolution2D`).
    - *Fix*: Classify curved electrodes via `boundary_inspect` bboxes, use `lithium_plating_build` / `lithium_plating_analyze`, and export real-machine renders with `result_export(..., format='native_png')`.

17. **Ultrasonic NDT / Time-Explicit Wave / Piezoelectric traps in COMSOL 6.4**
    - *Cause*: (a) `PressureAcousticsTransient` fails with unknown interface (use `TransientPressureAcoustics`, or `PressureAcousticsTimeExplicit` / `ElasticWavesTimeExplicit` for dG-FEM); (b) `elte` uses `PrescribedVelocity` (not `Velocity`), `Symmetry` (not `SymmetrySolid`), `eltem1/Damping`, and strictly length-3 vectors for `BoundaryLoad.forceReferenceArea` even in 2D; (c) `AcousticStructureBoundaryTimeExplicit` starts with empty selection `[]` unless `.selection().all()` is called; (d) `BaseVectorSystem` / `PerfectlyMatchedLayer` fail (use `VectorBase` / `PML` / `AbsorbingLayer`), and omitting `outofplane='1'` on 2D plane-strain PZT `VectorBase` or using row-major `StressCharge.eES` silently yields `elte.vel = 0 m/s`.
    - *Fix*: `registry.py`, `couplings.py`, and `LiveBackend` auto-guard these tags, 2D-to-3D vectors, `selection().all()`, and tensor material groups; or use `ultrasonic_ndt_build` / `ultrasonic_ndt_analyze`.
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
