"""Pre-solve static validation checks including physics-material cross-checks."""

from __future__ import annotations

from typing import Any

_REQUIRED_MATERIAL_PROPS: dict[str, tuple[str, ...]] = {
    "HeatTransfer": ("thermalconductivity",),
    "HeatTransferInFluids": ("thermalconductivity", "density", "heatcapacity"),
    "SolidMechanics": ("youngsmodulus", "poissonsratio"),
    "Shell": ("youngsmodulus", "poissonsratio"),
    "LayeredShell": ("youngsmodulus", "poissonsratio"),
    "Electrostatics": ("relativepermittivity",),
    "ElectromagneticWaves": ("relativepermittivity", "relativepermeability"),
    "ElectromagneticWavesFrequencyDomain": ("refractiveindex.n", "refractiveindex.ki"),
    "PressureAcoustics": ("density", "soundspeed"),
    "PressureAcousticsTimeExplicit": ("density", "soundspeed"),
    "TransientPressureAcoustics": ("density", "soundspeed"),
    "ConvectedWaveEquation": ("density", "soundspeed"),
    "ElasticWavesTimeExplicit": ("density",),
    "ElasticWaves": ("youngsmodulus", "poissonsratio", "density"),
    "ConductiveMedia": ("electricconductivity",),
    "LaminarFlow": ("density", "dynamicviscosity"),
    "FreeAndPorousMediaFlow": ("density", "dynamicviscosity"),
    "Brinkman": ("density", "dynamicviscosity"),
}

_ELECTROCHEM_INTERFACES: frozenset[str] = frozenset(
    {
        "WaterElectrolyzer",
        "SecondaryCurrentDistribution",
        "PrimaryCurrentDistribution",
        "TertiaryCurrentDistributionNernstPlanck",
        "ElectrodepositionSecondary",
        "ElectrodepositionTertiaryNP",
    }
)
_MASS_TRANSPORT_INTERFACES: frozenset[str] = frozenset(
    {"DilutedSpecies", "ConcentratedSpecies"}
)
_BATTERY_OR_EC_INTERFACES: frozenset[str] = _ELECTROCHEM_INTERFACES | {
    "LithiumIonBatteryMPH",
    "LumpedBattery",
}


def _collect_material_prop_keys(materials: list[dict[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for mat in materials:
        for prop_name in mat.get("properties", {}):
            keys.add(str(prop_name).strip().lower())
    return keys


def _has_feature_prop(physics: list[dict[str, Any]], key: str) -> bool:
    target = key.strip().lower()
    for phys in physics:
        for bc in phys.get("boundaries", []):
            props = bc.get("properties", {})
            if any(str(k).strip().lower() == target for k in props):
                return True
    return False


def _collect_feature_types(phys: dict[str, Any]) -> list[str]:
    return [str(bc.get("type", "")) for bc in phys.get("boundaries", [])]


def _check_electrolyzer_physics(
    phys: dict[str, Any],
    params: dict[str, Any],
    has_ech: bool,
    warnings: list[str],
) -> None:
    tag = phys.get("tag", "<unknown>")
    iface = str(phys.get("interface", ""))
    bcs = phys.get("boundaries", [])
    types = _collect_feature_types(phys)

    if iface in {"SecondaryCurrentDistribution", "PrimaryCurrentDistribution"}:
        electrode_types = {
            "ElectrodeSurface",
            "PorousElectrode",
            "ElectrolytePotential",
            "ElectrolyteCurrentDensity",
        }
        electrode_count = sum(1 for t in types if t in electrode_types)
        if electrode_count < 2:
            warnings.append(
                f"Physics '{tag}' ({iface}) has {electrode_count} electrode/potential "
                "constraint(s); an electrolyzer or cell requires both cathode and anode boundaries."
            )
        if not has_ech:
            temp_param_names = {"t_op", "tcell", "t_cell", "t_cool"}
            has_temp_param = any(str(k).strip().lower() in temp_param_names for k in params)
            has_ice_temp = _has_feature_prop([phys], "minput_temperature")
            if has_temp_param or has_ice_temp:
                es_nodes = [bc for bc in bcs if bc.get("type") == "ElectrodeSurface"]
                er_nodes = [bc for bc in bcs if bc.get("type") == "ElectrodeReaction"]
                unpinned = False
                for es in es_nodes:
                    es_props = es.get("properties", {})
                    es_has_rxn_temp = "er1.minput_temperature" in es_props
                    child_has_temp = any(
                        er.get("parent_feature") == es.get("tag")
                        and "minput_temperature" in er.get("properties", {})
                        for er in er_nodes
                    )
                    if not es_has_rxn_temp and not child_has_temp:
                        unpinned = True
                        break
                if unpinned:
                    warnings.append(
                        f"Physics '{tag}' ({iface}) has no ElectrochemicalHeating coupling and "
                        "at least one ElectrodeSurface reaction omits minput_temperature; "
                        "COMSOL 6.4 leaves reaction temperature at 293.15 K unless set explicitly."
                    )

    elif iface == "WaterElectrolyzer":
        h2_types = {"H2ElectrodeSurface", "ThinH2GasDiffusionElectrode", "H2GasDiffusionElectrode"}
        o2_types = {"O2ElectrodeSurface", "ThinO2GasDiffusionElectrode", "O2GasDiffusionElectrode"}
        has_h2 = any(t in h2_types for t in types)
        has_o2 = any(t in o2_types for t in types)
        if not has_h2 or not has_o2:
            warnings.append(
                f"WaterElectrolyzer '{tag}' should define both H2 cathode and O2 anode "
                "electrode features."
            )
        uses_gdl = any(
            t
            in {
                "ThinH2GasDiffusionElectrode",
                "ThinO2GasDiffusionElectrode",
                "H2GasDiffusionLayer",
                "O2GasDiffusionLayer",
                "H2GasDiffusionElectrode",
                "O2GasDiffusionElectrode",
            }
            for t in types
        )
        if uses_gdl:
            has_gnd = any(t == "ElectricGround" for t in types)
            has_drive = any(t in {"ElectricPotential", "ElectrodeCurrent"} for t in types)
            if not has_gnd or not has_drive:
                warnings.append(
                    f"WaterElectrolyzer '{tag}' uses GDL/porous electrode features but is missing "
                    "ElectricGround and/or ElectricPotential under parent_feature='ecph1'."
                )


def _check_diluted_species_physics(
    phys: dict[str, Any],
    warnings: list[str],
) -> None:
    tag = phys.get("tag", "<unknown>")
    types = _collect_feature_types(phys)
    if not any(t in {"Concentration", "Inflow"} for t in types):
        warnings.append(
            f"DilutedSpecies '{tag}' has no Concentration or Inflow boundary feature; "
            "species transport may be under-constrained or trivial."
        )
    if not _has_feature_prop([phys], "D_c"):
        warnings.append(
            f"DilutedSpecies '{tag}' has no explicit diffusivity ('D_c') configured on Fluid/cdm1."
        )


def _check_structural_physics(
    phys: dict[str, Any],
    geom: dict[str, Any],
    mesh: dict[str, Any],
    warnings: list[str],
) -> None:
    tag = phys.get("tag", "<unknown>")
    iface = str(phys.get("interface", ""))
    types = set(_collect_feature_types(phys))
    load_types = {"BoundaryLoad", "FaceLoad", "Gravity", "BodyLoad", "EdgeLoad", "PointLoad"}
    constraint_types = {
        "Fixed",
        "Roller",
        "SimplySupported",
        "SymmetrySolid",
        "Displacement0",
        "Displacement1",
        "Displacement2",
        "SpringFoundation1",
        "SpringFoundation2",
        "SpringFoundation3",
        "RigidConnector",
    }
    if (types & load_types) and not (types & constraint_types):
        warnings.append(
            f"Structural physics '{tag}' ({iface}) defines loads without any displacement or "
            "spring constraint (Fixed, Displacement2, Roller, SpringFoundation2); static solve "
            "will likely fail with rigid-body modes."
        )
    bounds = geom.get("bounds") or []
    if (
        iface == "SolidMechanics"
        and len(bounds) == 6
        and mesh.get("built")
        and str(mesh.get("element_type", "")).lower() == "freetet"
    ):
        spans = sorted(
            [
                abs(float(bounds[1]) - float(bounds[0])),
                abs(float(bounds[3]) - float(bounds[2])),
                abs(float(bounds[5]) - float(bounds[4])),
            ]
        )
        if spans[0] > 0.0 and (spans[2] / spans[0]) > 50.0:
            warnings.append(
                f"SolidMechanics '{tag}' has a thin high-aspect-ratio 3D geometry "
                f"(aspect ratio {spans[2] / spans[0]:.1f}:1) meshed with FreeTet; consider "
                "mesh_build(method='swept') for structured hexahedral layers."
            )


def _check_electromechanics_physics(
    physics: list[dict[str, Any]],
    multiphysics: list[dict[str, Any]],
    common_features: list[dict[str, Any]],
    warnings: list[str],
    blocking: list[str],
) -> None:
    phys_by_tag = {str(p.get("tag", "")): p for p in physics}
    for phys in physics:
        if phys.get("interface") == "Electrostatics":
            for bc in phys.get("boundaries", []):
                if bc.get("type") == "ForceCalculation":
                    sel = bc.get("selection") or {}
                    if sel.get("mode", "all") == "all":
                        warnings.append(
                            f"ForceCalculation '{bc.get('tag', 'fc1')}' selects all domains "
                            "(air + solid), which causes Maxwell stress tensor contributions to "
                            "cancel; restrict ForceCalculation to the solid/electrode domain(s)."
                        )

    has_deforming_common = any(
        cf.get("type") == "DeformingDomain" or cf.get("coupling") == "DeformingDomain"
        for cf in common_features
    )
    es_drive_types = {"ElectricPotential", "Ground", "DomainTerminal", "Terminal"}
    solid_constraint_types = {
        "Fixed",
        "Roller",
        "SimplySupported",
        "SymmetrySolid",
        "Displacement0",
        "Displacement1",
        "Displacement2",
        "SpringFoundation1",
        "SpringFoundation2",
        "SpringFoundation3",
        "RigidConnector",
    }

    for mp in multiphysics:
        if mp.get("coupling") != "ElectromechanicalForces" or mp.get("active") is False:
            continue
        label = mp.get("tag", "<unknown>")
        opts = mp.get("options") or {}
        if not has_deforming_common and not opts.get("deforming_domains"):
            warnings.append(
                f"ElectromechanicalForces '{label}' has no Moving Mesh DeformingDomain on the "
                "air/dielectric gap; electric field stays frozen at initial gap and misses "
                "gap-closure stiffening / pull-in instability."
            )
        es_tag = str(opts.get("Electrostatics_physics", ""))
        if es_tag in phys_by_tag:
            es_types = _collect_feature_types(phys_by_tag[es_tag])
            drive_count = sum(1 for t in es_types if t in es_drive_types)
            if drive_count < 2:
                warnings.append(
                    f"ElectromechanicalForces '{label}' binds Electrostatics '{es_tag}' with "
                    f"{drive_count} voltage/terminal/ground feature(s); add at least two "
                    "(e.g. DomainTerminal + Ground)."
                )
        solid_tag = str(opts.get("Solid_physics", ""))
        if solid_tag in phys_by_tag:
            solid_types = set(_collect_feature_types(phys_by_tag[solid_tag]))
            if not (solid_types & solid_constraint_types):
                warnings.append(
                    f"ElectromechanicalForces '{label}' binds SolidMechanics '{solid_tag}' "
                    "without any structural constraint (Fixed, SymmetrySolid, Displacement2, etc.)."
                )


def _check_electromagnetics_physics(
    physics: list[dict[str, Any]],
    multiphysics: list[dict[str, Any]],
    mat_keys: set[str],
    warnings: list[str],
) -> None:
    has_emh = any(
        mp.get("coupling") in {"ElectromagneticHeating", "InductionHeating"}
        and mp.get("active") is not False
        for mp in multiphysics
    )
    source_types = {"Coil", "ExternalCurrentDensity", "MagneticField"}
    for phys in physics:
        if phys.get("interface") != "InductionCurrents":
            continue
        tag = phys.get("tag", "<unknown>")
        bcs = phys.get("boundaries", [])
        types = _collect_feature_types(phys)
        for bc in bcs:
            if bc.get("type") == "ForceCalculation":
                sel = bc.get("selection") or {}
                if sel.get("mode", "all") == "all":
                    warnings.append(
                        f"InductionCurrents '{tag}' ForceCalculation '{bc.get('tag', 'fcal1')}' "
                        "selects all domains; restrict ForceCalculation to the target conductor/magnet domain(s)."
                    )
        has_solid_law = "AmperesLawSolid" in types
        if not has_solid_law and (has_emh or "electricconductivity" in mat_keys):
            warnings.append(
                f"InductionCurrents '{tag}' has no AmperesLawSolid domain feature; "
                "COMSOL 6.4 defaults all domains to FreeSpace and silently ignores solid "
                "conductivity/permeability (producing zero eddy-current heating)."
            )
        if not any(t in source_types for t in types):
            warnings.append(
                f"InductionCurrents '{tag}' has no excitation source "
                "(Coil, ExternalCurrentDensity, or MagneticField)."
            )


def _check_lithium_deposition_physics(
    physics: list[dict[str, Any]],
    multiphysics: list[dict[str, Any]],
    common_features: list[dict[str, Any]],
    warnings: list[str],
) -> None:
    has_dg_domain = any(
        cf.get("type") == "DeformingDomainDeformedGeometry"
        or cf.get("coupling") == "DeformingDomainDeformedGeometry"
        for cf in common_features
    )
    has_dg_vel = any(
        cf.get("type") == "PrescribedNormalMeshVelocityDeformedGeometry"
        or cf.get("coupling") == "PrescribedNormalMeshVelocity"
        for cf in common_features
    )
    dg_mps = [
        mp
        for mp in multiphysics
        if mp.get("coupling")
        in {"DeformingElectrodeSurface", "DeformingElectrodeSurfaceDeformedGeometry"}
        and mp.get("active") is not False
    ]
    for mp in dg_mps:
        opts = mp.get("options") or {}
        if not has_dg_domain and not opts.get("deforming_domains"):
            warnings.append(
                f"DeformingElectrodeSurface '{mp.get('tag', '<unknown>')}' has no "
                "DeformingDomainDeformedGeometry covering the electrolyte domain."
            )
    has_any_dg = bool(dg_mps) or has_dg_vel
    for phys in physics:
        if phys.get("interface") not in {
            "SecondaryCurrentDistribution",
            "TertiaryCurrentDistributionNernstPlanck",
            "LithiumIonBatteryMPH",
        }:
            continue
        for bc in phys.get("boundaries", []):
            if bc.get("type") != "ElectrodeSurface":
                continue
            props = bc.get("properties") or {}
            if any(k in props for k in ("Species", "Ms", "rhos")) and not has_any_dg:
                warnings.append(
                    f"ElectrodeSurface '{bc.get('tag', '<unknown>')}' in '{phys.get('tag', '<unknown>')}' "
                    "defines depositing species properties without a Deformed Geometry coupling "
                    "(DeformingElectrodeSurface or PrescribedNormalMeshVelocity); electrode morphology will stay static."
                )


def _check_ultrasonic_physics(
    physics: list[dict[str, Any]],
    multiphysics: list[dict[str, Any]],
    coord_systems: list[dict[str, Any]],
    mat_keys: set[str],
    dim: int | None,
    warnings: list[str],
) -> None:
    has_pze = any(
        mp.get("coupling") in {"PiezoelectricEffect", "PiezoelectricEffectTimeExplicit"}
        and mp.get("active") is not False
        for mp in multiphysics
    )
    has_asbte = any(
        mp.get("coupling")
        in {
            "AcousticStructureBoundaryTimeExplicit",
            "PairAcousticStructureBoundaryTimeExplicit",
        }
        and mp.get("active") is not False
        for mp in multiphysics
    )
    has_absorbing_cs = any(
        cs.get("type") in {"AbsorbingLayer", "PML"} for cs in coord_systems
    )
    has_vector_base = any(cs.get("type") == "VectorBase" for cs in coord_systems)

    for phys in physics:
        tag = phys.get("tag", "<unknown>")
        iface = str(phys.get("interface", ""))
        types = set(_collect_feature_types(phys))
        if iface == "ElasticWavesTimeExplicit":
            has_enu = {"youngsmodulus", "poissonsratio"}.issubset(mat_keys)
            has_cpcs = {"cpcs.cp", "cpcs.cs"}.issubset(mat_keys)
            has_piezo_mat = "stresscharge.ce" in mat_keys or "straincharge.se" in mat_keys
            if mat_keys and not (has_enu or has_cpcs or has_piezo_mat):
                warnings.append(
                    f"ElasticWavesTimeExplicit '{tag}' requires elastic stiffness "
                    "(youngsmodulus + poissonsratio, CpCs.cp + CpCs.cs, or StressCharge.cE)."
                )
            has_exc = bool(
                types & {"PrescribedVelocity", "BoundaryLoad", "BodyLoad"}
            )
            if not has_exc and not has_pze and not has_asbte:
                warnings.append(
                    f"ElasticWavesTimeExplicit '{tag}' has no wave excitation "
                    "(PrescribedVelocity, BoundaryLoad, BodyLoad) and no piezoelectric or "
                    "acoustic-structure coupling."
                )
            if "LowReflectingBoundary" not in types and not has_absorbing_cs:
                warnings.append(
                    f"ElasticWavesTimeExplicit '{tag}' has neither LowReflectingBoundary "
                    "nor AbsorbingLayer; side-wall reflections may contaminate ultrasonic A-scans."
                )
        elif iface == "PressureAcousticsTimeExplicit":
            has_exc = bool(types & {"NormalVelocity", "Pressure"})
            if not has_exc and not has_asbte:
                warnings.append(
                    f"PressureAcousticsTimeExplicit '{tag}' has no acoustic source "
                    "(NormalVelocity or Pressure)."
                )

    for mp in multiphysics:
        ctype = str(mp.get("coupling", ""))
        if ctype not in {"PiezoelectricEffect", "PiezoelectricEffectTimeExplicit"}:
            continue
        if mp.get("active") is False:
            continue
        if dim == 2 and not has_vector_base:
            warnings.append(
                f"{ctype} '{mp.get('tag', '<unknown>')}' in 2D has no VectorBase coordinate system; "
                "set outofplane='1' and base=[['1','0','0'],['0','0','1'],['0','1','0']] or "
                "transducer coupling can silently produce zero wave velocity."
            )
        has_pzm = any(
            bc.get("type") == "PiezoelectricMaterialModel"
            for p in physics
            for bc in p.get("boundaries", [])
        )
        has_ccnp = any(
            bc.get("type") == "ChargeConservationPiezo"
            for p in physics
            for bc in p.get("boundaries", [])
        )
        if not has_pzm or not has_ccnp:
            warnings.append(
                f"{ctype} '{mp.get('tag', '<unknown>')}' requires both "
                "PiezoelectricMaterialModel (solid/elte) and ChargeConservationPiezo (es)."
            )


def run_preflight(model_tree: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Scan model structure and physics-material consistency before solving.

    Returns (blocking_issues, warnings).
    """
    blocking: list[str] = []
    warnings: list[str] = []

    if not model_tree.get("component_tag"):
        blocking.append("Missing component node (call model_create first).")

    geom = model_tree.get("geometry", {})
    if not geom.get("built"):
        blocking.append("Geometry has not been built (call geom_build before meshing/solving).")

    materials = model_tree.get("materials", [])
    mat_keys = _collect_material_prop_keys(materials)

    physics = model_tree.get("physics", [])
    params = model_tree.get("params", {}) or {}
    multiphysics = model_tree.get("multiphysics", []) or []
    has_ech = any(
        mp.get("coupling") == "ElectrochemicalHeating" and mp.get("active") is not False
        for mp in multiphysics
    )
    active_interfaces: set[str] = {str(p.get("interface", "")) for p in physics if p.get("interface")}
    has_feature_sigmal = _has_feature_prop(physics, "sigmal")
    has_feature_dc = _has_feature_prop(physics, "D_c")
    only_userdef_ec = (
        bool(physics)
        and bool(active_interfaces)
        and active_interfaces.issubset(_ELECTROCHEM_INTERFACES | _MASS_TRANSPORT_INTERFACES)
        and (has_feature_sigmal or has_feature_dc)
    )
    if not materials:
        if only_userdef_ec:
            warnings.append(
                "No Common material node defined; electrochemistry/mass-transport physics "
                "uses user-defined feature properties ('sigmal'/'D_c')."
            )
        else:
            blocking.append("No materials defined (call material_define before solving).")

    if not physics:
        blocking.append("No physics interfaces defined (call physics_add before solving).")
    else:
        for phys in physics:
            tag = phys.get("tag", "<unknown>")
            iface = str(phys.get("interface", ""))
            active_interfaces.add(iface)
            bcs = phys.get("boundaries", [])
            if not bcs:
                warnings.append(
                    f"Physics interface '{tag}' has no custom boundary/domain features; "
                    "default conditions only may yield a trivial or under-constrained solve."
                )
            req_props = _REQUIRED_MATERIAL_PROPS.get(iface, ())
            if materials and req_props:
                missing = [p for p in req_props if p not in mat_keys]
                if missing:
                    warnings.append(
                        f"Physics '{tag}' ({iface}) typically requires material properties "
                        f"{missing}, which were not found in defined materials."
                    )
            if iface in _ELECTROCHEM_INTERFACES:
                has_mat_sigmal = bool(
                    mat_keys & {"sigmal", "electrolyteconductivity", "electrolyteconductivity.sigmal"}
                )
                phys_has_sigmal = _has_feature_prop([phys], "sigmal")
                if not has_mat_sigmal and not phys_has_sigmal:
                    warnings.append(
                        f"Physics '{tag}' ({iface}) has no electrolyte conductivity ('sigmal') "
                        "defined in materials or domain features."
                    )
                _check_electrolyzer_physics(phys, params, has_ech, warnings)
            elif iface == "DilutedSpecies":
                _check_diluted_species_physics(phys, warnings)
            elif iface in {"SolidMechanics", "Shell"}:
                _check_structural_physics(phys, geom, model_tree.get("mesh", {}), warnings)

    for mp in model_tree.get("multiphysics", []):
        label = mp.get("tag", "<unknown>")
        if mp.get("active") is False:
            warnings.append(f"Coupling '{label}' is inactive in the model tree.")
        elif mp.get("selected_entities") == 0:
            # Native global or pair couplings can legitimately lack an entity selection.
            issues = (
                blocking
                if mp.get("coupling")
                in {
                    "JouleHeating",
                    "ElectromagneticHeating",
                    "ElectrochemicalHeating",
                    "NonIsothermalFlow",
                    "AcousticStructureBoundary",
                    "AcousticStructureBoundaryTimeExplicit",
                    "PairAcousticStructureBoundaryTimeExplicit",
                    "FluidStructureInteractionBC",
                    "ElectromechanicalForces",
                    "PiezoelectricEffect",
                    "PiezoelectricEffectTimeExplicit",
                }
                else warnings
            )
            issues.append(
                f"Coupling '{label}' has an empty selection. Check physics domains and boundaries."
            )
        if mp.get("coupling") == "FluidStructureInteractionBC" and mp.get("active") is True:
            options = mp.get("options", {})
            tags = {phys.get("tag") for phys in physics}
            for key in ("Fluid_physics", "Structure_physics"):
                if not options.get(key) or options[key] not in tags:
                    blocking.append(f"FSI '{label}' has an unresolved {key} binding.")
            if mp.get("selected_entities") is None or not options.get("CouplingType"):
                warnings.append(f"FSI '{label}' has unverified boundaries or coupling direction.")
        if mp.get("partial"):
            warnings.append(f"Coupling '{label}' was only partially inspected.")
        if mp.get("coupling") == "ThermalExpansion":
            opts = mp.get("options", {})
            if "alpha" not in opts and "thermalexpansioncoefficient" not in mat_keys:
                warnings.append(
                    "ThermalExpansion coupling has no explicit 'alpha' option and no material "
                    "'thermalexpansioncoefficient' property defined."
                )
            temp_expr = str(opts.get("temp_expr", "T"))
            if temp_expr == "T" and "HeatTransfer" not in active_interfaces:
                warnings.append(
                    "ThermalExpansion references temperature field 'T', but no HeatTransfer "
                    "physics interface is defined."
                )
        elif mp.get("coupling") == "ElectrochemicalHeating":
            if "HeatTransfer" not in active_interfaces and "HeatTransferInFluids" not in active_interfaces:
                warnings.append(
                    "ElectrochemicalHeating coupling requires a HeatTransfer physics interface, "
                    "but none is defined."
                )
            if not (active_interfaces & _BATTERY_OR_EC_INTERFACES):
                warnings.append(
                    "ElectrochemicalHeating coupling has no active electrochemistry or "
                    "electrolyzer physics interface."
                )

    _check_electromechanics_physics(
        physics,
        multiphysics,
        list(model_tree.get("common_features") or []),
        warnings,
        blocking,
    )
    _check_electromagnetics_physics(
        physics,
        multiphysics,
        mat_keys,
        warnings,
    )
    _check_lithium_deposition_physics(
        physics,
        multiphysics,
        list(model_tree.get("common_features") or []),
        warnings,
    )
    _check_ultrasonic_physics(
        physics,
        multiphysics,
        list(model_tree.get("coord_systems") or []),
        mat_keys,
        model_tree.get("dim"),
        warnings,
    )

    mesh = model_tree.get("mesh", {})
    if not mesh.get("built"):
        blocking.append("Mesh has not been built (call mesh_build before solving).")

    studies = model_tree.get("studies", [])
    if not studies:
        if active_interfaces & _ELECTROCHEM_INTERFACES:
            warnings.append(
                "No study node created yet; for electrochemistry/electrolyzer models, "
                "use a 2-step study (CurrentDistributionInitialization + Stationary) in study_solve."
            )
        else:
            warnings.append(
                "No study node created yet; study_solve will create a study automatically."
            )

    return blocking, warnings
