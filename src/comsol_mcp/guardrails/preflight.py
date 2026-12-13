"""Pre-solve static validation checks including physics-material cross-checks."""

from __future__ import annotations

from typing import Any

_REQUIRED_MATERIAL_PROPS: dict[str, tuple[str, ...]] = {
    "HeatTransfer": ("thermalconductivity",),
    "HeatTransferInFluids": ("thermalconductivity", "density", "heatcapacity"),
    "SolidMechanics": ("youngsmodulus", "poissonsratio"),
    "Electrostatics": ("relativepermittivity",),
    "ElectromagneticWavesFrequencyDomain": ("refractiveindex.n", "refractiveindex.ki"),
    "PressureAcoustics": ("density", "soundspeed"),
    "ConductiveMedia": ("electricconductivity",),
    "LaminarFlow": ("density", "dynamicviscosity"),
    "FreeAndPorousMediaFlow": ("density", "dynamicviscosity"),
    "BrinkmanEquations": ("density", "dynamicviscosity"),
}

_ELECTROCHEM_INTERFACES: frozenset[str] = frozenset(
    {
        "WaterElectrolyzer",
        "SecondaryCurrentDistribution",
        "PrimaryCurrentDistribution",
        "TertiaryCurrentDistributionNernstPlanck",
    }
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
    active_interfaces: set[str] = {str(p.get("interface", "")) for p in physics if p.get("interface")}
    has_feature_sigmal = _has_feature_prop(physics, "sigmal")
    only_userdef_ec = (
        bool(physics)
        and bool(active_interfaces)
        and active_interfaces.issubset(_ELECTROCHEM_INTERFACES)
        and has_feature_sigmal
    )
    if not materials:
        if only_userdef_ec:
            warnings.append(
                "No Common material node defined; electrochemistry physics uses user-defined "
                "feature conductivity ('sigmal')."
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
                    "FluidStructureInteractionBC",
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
