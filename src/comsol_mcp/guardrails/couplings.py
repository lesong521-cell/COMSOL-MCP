"""Resolve MCP coupling recipes against the actual component before mutating it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from comsol_mcp.security import validate_tag


@dataclass(frozen=True)
class Recipe:
    java_type: str
    # MCP option, expected physics type, COMSOL property
    bindings: tuple[tuple[str, str, str], ...]


RECIPES = {
    "JouleHeating": Recipe(
        "ElectromagneticHeating",
        (
            ("ec_tag", "ConductiveMedia", "EMHeat_physics"),
            ("heat_tag", "HeatTransfer", "Heat_physics"),
        ),
    ),
    "NonIsothermalFlow": Recipe(
        "NonIsothermalFlow",
        (
            ("flow_tag", "LaminarFlow", "Fluid_physics"),
            ("heat_tag", "HeatTransferInFluids", "Heat_physics"),
        ),
    ),
    "AcousticStructureBoundary": Recipe(
        "AcousticStructureBoundary",
        (
            ("acoustic_tag", "PressureAcoustics", "Acoustics_physics"),
            ("solid_tag", "SolidMechanics", "Structure_physics"),
        ),
    ),
    "AcousticStructureBoundaryTimeExplicit": Recipe(
        "AcousticStructureBoundaryTimeExplicit",
        (
            ("acoustic_tag", "PressureAcousticsTimeExplicit", "Acoustics_physics"),
            ("solid_tag", "ElasticWavesTimeExplicit", "Structure_physics"),
        ),
    ),
    "PairAcousticStructureBoundaryTimeExplicit": Recipe(
        "PairAcousticStructureBoundaryTimeExplicit",
        (
            ("acoustic_tag", "PressureAcousticsTimeExplicit", "Acoustics_physics"),
            ("solid_tag", "ElasticWavesTimeExplicit", "Structure_physics"),
        ),
    ),
    "PiezoelectricEffect": Recipe(
        "PiezoelectricEffect",
        (
            ("solid_tag", "SolidMechanics", "Solid_physics"),
            ("es_tag", "Electrostatics", "Electrostatics_physics"),
        ),
    ),
    "PiezoelectricEffectTimeExplicit": Recipe(
        "PiezoelectricEffectTimeExplicit",
        (
            ("solid_tag", "ElasticWavesTimeExplicit", "Solid_physics"),
            ("es_tag", "Electrostatics", "Electrostatics_physics"),
        ),
    ),
    "ElectrochemicalHeating": Recipe(
        "ElectrochemicalHeating",
        (
            ("echem_tag", "SecondaryCurrentDistribution", "ECHeat_physics"),
            ("heat_tag", "HeatTransfer", "Heat_physics"),
        ),
    ),
    "ElectromagneticHeating": Recipe(
        "ElectromagneticHeating",
        (
            ("em_tag", "InductionCurrents", "EMHeat_physics"),
            ("heat_tag", "HeatTransfer", "Heat_physics"),
        ),
    ),
    "ElectromechanicalForces": Recipe(
        "ElectromechanicalForces",
        (
            ("solid_tag", "SolidMechanics", "Solid_physics"),
            ("es_tag", "Electrostatics", "Electrostatics_physics"),
        ),
    ),
    "DeformingElectrodeSurface": Recipe(
        "DeformingElectrodeSurfaceDeformedGeometry",
        (
            ("echem_tag", "SecondaryCurrentDistribution", "Echem_physics"),
        ),
    ),
    "NonDeformingBoundary": Recipe(
        "NonDeformingBoundaryDeformedGeometry",
        (
            ("echem_tag", "SecondaryCurrentDistribution", "Echem_physics"),
        ),
    ),
}
ALIASES = {
    "NonisothermalFlow": "NonIsothermalFlow",
    "AcousticStructure": "AcousticStructureBoundary",
    "AcousticStructureTimeExplicit": "AcousticStructureBoundaryTimeExplicit",
    "Piezoelectricity": "PiezoelectricEffect",
    "PiezoelectricityTimeExplicit": "PiezoelectricEffectTimeExplicit",
    "PerfectlyMatchedLayer": "PML",
    "BaseVectorSystem": "VectorBase",
    "BaseVector": "VectorBase",
    "ElectrochemicalHeat": "ElectrochemicalHeating",
    "InductionHeating": "ElectromagneticHeating",
    "Electromechanics": "ElectromechanicalForces",
    "ElectromechanicalInterface": "ElectromechanicalForces",
    "ElectrostaticForce": "ElectromechanicalForces",
    "MovingMeshDeformingDomain": "DeformingDomain",
    "MovingMeshSymmetry": "MovingMeshSymmetry",
    "MovingMeshFixed": "MovingMeshFixed",
    "DeformingElectrodeSurfaceDeformedGeometry": "DeformingElectrodeSurface",
    "NonDeformingBoundaryDeformedGeometry": "NonDeformingBoundary",
}

COMMON_FEATURE_TYPES: dict[str, str] = {
    "DeformingDomain": "DeformingDomain",
    "MovingMeshSymmetry": "Symmetry",
    "MovingMeshFixed": "FixedBoundary",
    "DeformingDomainDeformedGeometry": "DeformingDomainDeformedGeometry",
    "PrescribedNormalMeshVelocity": "PrescribedNormalMeshVelocityDeformedGeometry",
    "PrescribedNormalMeshDisplacement": "PrescribedNormalMeshDisplacementDeformedGeometry",
}
COORDSYS_FEATURE_TYPES: dict[str, str] = {
    "AbsorbingLayer": "AbsorbingLayer",
    "PML": "PML",
    "VectorBase": "VectorBase",
}
_VALID_SMOOTHING_TYPES: frozenset[str] = frozenset({"hyperelastic", "yeoh", "winslow", "laplace"})
_VALID_CPL_KINDS: frozenset[str] = frozenset({"Average", "Integration", "Maximum", "Minimum"})


def _validate_positive_int_list(value: Any, label: str) -> list[int]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{label} must be a non-empty list of positive entity IDs.")
    out: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValueError(f"{label} must contain positive integers (got {item!r}).")
        out.append(item)
    return out


def resolve_coupling(
    physics: dict[str, dict[str, Any]],
    coupling: str,
    options: dict[str, Any] | None,
    geom_tag: str,
) -> tuple[str, str, dict[str, Any], list[str]]:
    """Return recipe, Java type, normalized properties and caveats for both backends."""
    name = ALIASES.get(coupling, coupling)
    props = dict(options or {})
    warnings: list[str] = []
    if name == "ThermalExpansion":
        solid = validate_tag(str(props.get("solid_tag", "solid")), "solid_tag")
        if physics.get(solid, {}).get("interface") != "SolidMechanics":
            raise ValueError(f"ThermalExpansion requires an existing SolidMechanics '{solid}'.")
        props["solid_tag"] = solid
        return name, name, props, warnings

    if name in COMMON_FEATURE_TYPES:
        java_type = COMMON_FEATURE_TYPES[name]
        if "entities" in props and props["entities"] is not None:
            props["entities"] = _validate_positive_int_list(props["entities"], f"{name}.entities")
        if "selection_name" in props and props["selection_name"] is not None:
            props["selection_name"] = validate_tag(str(props["selection_name"]), "selection_name")
        if "smoothingType" in props and props["smoothingType"] is not None:
            st = str(props["smoothingType"]).strip().lower()
            if st not in _VALID_SMOOTHING_TYPES:
                raise ValueError(
                    f"Unsupported smoothingType '{props['smoothingType']}'. "
                    f"Use one of {sorted(_VALID_SMOOTHING_TYPES)}."
                )
            props["smoothingType"] = st
        return name, java_type, props, warnings

    if name in COORDSYS_FEATURE_TYPES:
        java_type = COORDSYS_FEATURE_TYPES[name]
        if "entities" in props and props["entities"] is not None:
            props["entities"] = _validate_positive_int_list(props["entities"], f"{name}.entities")
        if "selection_name" in props and props["selection_name"] is not None:
            props["selection_name"] = validate_tag(str(props["selection_name"]), "selection_name")
        return name, java_type, props, warnings

    if name == "ComponentCoupling":
        kind = str(props.get("kind", "Average")).strip()
        if kind not in _VALID_CPL_KINDS:
            raise ValueError(
                f"Unsupported ComponentCoupling kind '{kind}'. Use one of {sorted(_VALID_CPL_KINDS)}."
            )
        edim = props.get("entity_dim", 0)
        if isinstance(edim, bool) or not isinstance(edim, int) or edim not in (0, 1, 2, 3):
            raise ValueError("ComponentCoupling entity_dim must be an integer in 0..3.")
        if "entities" in props and props["entities"] is not None:
            props["entities"] = _validate_positive_int_list(
                props["entities"], "ComponentCoupling.entities"
            )
        props["kind"] = kind
        props["entity_dim"] = edim
        return name, kind, props, warnings

    recipe = RECIPES.get(name)
    if recipe is None:
        # Preserve raw COMSOL couplings (including RF and magnetic heat sources).
        if not name.strip():
            raise ValueError("Coupling name must not be empty.")
        warnings.append(f"Passing native coupling '{name}' to COMSOL without recipe validation.")
        return name, name, props, warnings

    for option, interface, key in recipe.bindings:
        if option in props and key in props:
            raise ValueError(f"Specify only one of '{option}' and '{key}'.")
        if key in props and name != "JouleHeating":
            # Existing callers can bind other COMSOL flow/acoustic interfaces by native key.
            tag = validate_tag(str(props[key]), key)
            if tag not in physics:
                raise ValueError(f"Unknown physics tag '{tag}' for {key}.")
            warnings.append(f"Native {key} binding: verify interface compatibility in COMSOL.")
        else:
            compatible = {interface}
            if interface == "HeatTransferInFluids":
                # Imported conjugate models can also have fluid domains under HeatTransfer.
                compatible.add("HeatTransfer")
            elif name == "AcousticStructureBoundary" and key == "Acoustics_physics":
                compatible.add("TransientPressureAcoustics")
            elif name == "ElectrochemicalHeating" and key == "ECHeat_physics":
                compatible = {
                    "WaterElectrolyzer",
                    "SecondaryCurrentDistribution",
                    "PrimaryCurrentDistribution",
                    "TertiaryCurrentDistributionNernstPlanck",
                    "LithiumIonBatteryMPH",
                }
            elif name == "ElectrochemicalHeating" and key == "Heat_physics":
                compatible.add("HeatTransferInFluids")
            elif name == "ElectromagneticHeating" and key == "EMHeat_physics":
                compatible = {"InductionCurrents", "ConductiveMedia"}
            elif name == "ElectromagneticHeating" and key == "Heat_physics":
                compatible.add("HeatTransferInFluids")
            elif name in {"DeformingElectrodeSurface", "NonDeformingBoundary"} and key == "Echem_physics":
                compatible = {
                    "SecondaryCurrentDistribution",
                    "TertiaryCurrentDistributionNernstPlanck",
                    "LithiumIonBatteryMPH",
                    "ElectrodepositionSecondary",
                    "ElectrodepositionTertiaryNP",
                }
            candidates = [
                t
                for t, p in physics.items()
                if p["interface"] in compatible and p.get("geom_tag") == geom_tag
            ]
            if option in props or key in props:
                tag = validate_tag(str(props.pop(option, props.get(key))), option)
                if tag not in candidates:
                    raise ValueError(
                        f"{name} requires {interface} on {geom_tag} for {option}='{tag}'."
                    )
            elif len(candidates) == 1:
                tag = candidates[0]
            else:
                raise ValueError(
                    f"{name} requires one {interface} on {geom_tag}. "
                    f"Found {candidates}. Create the interface or specify '{option}'."
                )
        props[key] = tag
    if (
        name == "NonIsothermalFlow"
        and physics[props["Heat_physics"]]["interface"] == "HeatTransfer"
    ):
        warnings.append(
            "Check for fluid domains or use HeatTransferInFluids for a fluid-only model."
        )
    if name == "AcousticStructureBoundary":
        warnings.append("Node creation only. Check the fluid-solid interface and study activation.")
    if name == "ElectromechanicalForces":
        for list_key in ("deforming_domains", "mesh_symmetry_boundaries", "mesh_fixed_boundaries", "entities"):
            if list_key in props and props[list_key] is not None:
                props[list_key] = _validate_positive_int_list(props[list_key], f"{name}.{list_key}")
        if "smoothing_type" in props and props["smoothing_type"] is not None:
            st = str(props["smoothing_type"]).strip().lower()
            if st not in _VALID_SMOOTHING_TYPES:
                raise ValueError(
                    f"Unsupported smoothing_type '{props['smoothing_type']}'. "
                    f"Use one of {sorted(_VALID_SMOOTHING_TYPES)}."
                )
            props["smoothing_type"] = st
        if not props.get("deforming_domains"):
            warnings.append(
                "ElectromechanicalForces added without deforming_domains; ensure a Moving Mesh "
                "DeformingDomain covers the air/dielectric gap."
            )
    if name in {"DeformingElectrodeSurface", "NonDeformingBoundary"}:
        for list_key in ("deforming_domains", "non_deforming_boundaries", "entities"):
            if list_key in props and props[list_key] is not None:
                props[list_key] = _validate_positive_int_list(props[list_key], f"{name}.{list_key}")
        if "smoothing_type" in props and props["smoothing_type"] is not None:
            st = str(props["smoothing_type"]).strip().lower()
            if st not in _VALID_SMOOTHING_TYPES:
                raise ValueError(
                    f"Unsupported smoothing_type '{props['smoothing_type']}'. "
                    f"Use one of {sorted(_VALID_SMOOTHING_TYPES)}."
                )
            props["smoothing_type"] = st
        if name == "DeformingElectrodeSurface" and not props.get("deforming_domains"):
            warnings.append(
                "DeformingElectrodeSurface added without deforming_domains; ensure a "
                "DeformingDomainDeformedGeometry covers the electrolyte domain."
            )
    return name, recipe.java_type, props, warnings


def read_coupling(node: Any, expected: tuple[str, ...] = ()) -> dict[str, Any]:
    """Keep unavailable observations distinct from empty selections and default bindings."""
    entry: dict[str, Any] = {"tag": str(node.tag()), "options": {}}
    keys = set(expected)
    try:
        entry["coupling"] = str(node.getType())
        entry["active"] = bool(node.isActive())
        if entry["coupling"] == "FluidStructureInteractionBC":
            keys.update(("Fluid_physics", "Structure_physics", "CouplingType"))
        elif entry["coupling"] == "ElectromechanicalForces":
            keys.update(("Solid_physics", "Electrostatics_physics", "ElectromagneticStressTensor"))
        elif entry["coupling"] in {"PiezoelectricEffect", "PiezoelectricEffectTimeExplicit"}:
            keys.update(("Solid_physics", "Electrostatics_physics"))
        elif entry["coupling"] in {
            "AcousticStructureBoundary",
            "AcousticStructureBoundaryTimeExplicit",
            "PairAcousticStructureBoundaryTimeExplicit",
        }:
            keys.update(("Acoustics_physics", "Structure_physics"))
        elif entry["coupling"] == "ElectromagneticHeating":
            keys.update(("EMHeat_physics", "Heat_physics"))
        elif entry["coupling"] == "DeformingElectrodeSurfaceDeformedGeometry":
            keys.update(("Echem_physics",))
        elif entry["coupling"] == "NonDeformingBoundaryDeformedGeometry":
            keys.update(("Echem_physics", "BoundaryCondition"))
        keys.update(str(k) for k in node.properties() if str(k).endswith("_physics"))
    except Exception:
        entry.setdefault("coupling", "loaded")
        entry["partial"] = True
    for key in sorted(keys):
        try:
            value = node.getString(key)
            if value is None or not str(value):
                entry["partial"] = True
            else:
                entry["options"][key] = str(value)
        except Exception:
            entry["partial"] = True
    try:
        entry["selected_entities"] = len(node.selection().entities())
    except Exception:
        entry.update(selected_entities=None, partial=True)
    return entry


def read_expansion_features(physics: Any, solid_tag: str) -> list[dict[str, Any]]:
    """Recover the thermal strain terms recorded below the default elastic material."""
    if "lemm1" not in map(str, physics.feature().tags()):
        return []
    parent = physics.feature("lemm1")
    entries = []
    for tag in parent.feature().tags():
        node = parent.feature(str(tag))
        if str(node.getType()) != "ThermalExpansion":
            continue
        opts = {"solid_tag": solid_tag}
        entry: dict[str, Any] = {
            "tag": str(tag),
            "coupling": "ThermalExpansion",
            "options": opts,
            "active": bool(node.isActive()),
        }
        try:
            if str(node.getString("minput_temperature_src")) == "userdef":
                opts["temp_expr"] = str(node.getString("minput_temperature"))
            if str(node.getString("minput_strainreferencetemperature_src")) == "userdef":
                opts["Tref"] = str(node.getString("minput_strainreferencetemperature"))
            if str(node.getString("alpha_mat")) == "userdef":
                opts["alpha"] = str(node.getString("alpha"))
        except Exception:
            entry["partial"] = True
        entries.append(entry)
    return entries
