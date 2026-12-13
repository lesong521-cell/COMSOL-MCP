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
    "ElectrochemicalHeating": Recipe(
        "ElectrochemicalHeating",
        (
            ("echem_tag", "SecondaryCurrentDistribution", "ECHeat_physics"),
            ("heat_tag", "HeatTransfer", "Heat_physics"),
        ),
    ),
}
ALIASES = {
    "NonisothermalFlow": "NonIsothermalFlow",
    "AcousticStructure": "AcousticStructureBoundary",
    "ElectrochemicalHeat": "ElectrochemicalHeating",
}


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
