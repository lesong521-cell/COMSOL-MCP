"""COMSOL Java API tag registry, alias correction, and material presets."""

from __future__ import annotations

import json

VERIFIED_PHYSICS: dict[str, dict[str, str]] = {
    "HeatTransfer": {
        "description": "Heat Transfer in Solids",
        "verified_in": "6.2, 6.4 (client-server required in 6.4)",
        "primary_field": "T",
    },
    "HeatTransferInFluids": {
        "description": "Heat Transfer in Fluids",
        "verified_in": "6.4",
        "primary_field": "T",
    },
    "SolidMechanics": {
        "description": "Solid Mechanics (structural statics/dynamics)",
        "verified_in": "6.2, 6.4",
        "primary_field": "solid.disp",
    },
    "Electrostatics": {
        "description": "Electrostatics (electric potential V)",
        "verified_in": "6.4",
        "primary_field": "V",
    },
    "LaminarFlow": {
        "description": "Laminar Single-Phase Fluid Flow",
        "verified_in": "6.4",
        "primary_field": "spf.U",
    },
    "ConductiveMedia": {
        "description": "Electric Currents (conductive media)",
        "verified_in": "6.4",
        "primary_field": "V",
    },
    "MagneticFields": {
        "description": "Magnetic Fields (AC/DC)",
        "verified_in": "6.2",
        "primary_field": "mf.normB",
    },
    "ElectromagneticWavesFrequencyDomain": {
        "description": "Wave Optics: Electromagnetic Waves, Frequency Domain",
        "verified_in": "6.4",
        "primary_field": "ewfd.normE",
    },
    "PressureAcoustics": {
        "description": "Pressure Acoustics, Frequency Domain",
        "verified_in": "6.2, 6.4",
        "primary_field": "acpr.p_t",
    },
    "SecondaryCurrentDistribution": {
        "description": "Electrolyte conduction with electrode kinetics",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "CoefficientFormPDE": {
        "description": "Coefficient Form PDE (general custom PDE)",
        "verified_in": "6.2, 6.3",
        "primary_field": "u",
    },
    "GeneralFormPDE": {
        "description": "General Form PDE (conservative flux form)",
        "verified_in": "6.2, 6.3",
        "primary_field": "u",
    },
    "WeakFormPDE": {
        "description": "Weak Form PDE (variational formulation)",
        "verified_in": "6.2, 6.3",
        "primary_field": "u",
    },
    "LithiumIonBatteryMPH": {
        "description": "Lithium-Ion Battery (electrochemistry)",
        "verified_in": "6.3",
        "primary_field": "phil",
    },
    "LumpedBattery": {
        "description": "Lumped Battery (reduced-order electrochemistry)",
        "verified_in": "6.3",
        "primary_field": "lb.V_cell",
    },
}

PHYSICS_ALIASES: dict[str, str] = {
    "heattransferinsolids": "HeatTransfer",
    "heattransfersolids": "HeatTransfer",
    "heat_transfer": "HeatTransfer",
    "ht": "HeatTransfer",
    "htf": "HeatTransferInFluids",
    "structuralmechanics": "SolidMechanics",
    "solid": "SolidMechanics",
    "solid_mechanics": "SolidMechanics",
    "electrostatic": "Electrostatics",
    "es": "Electrostatics",
    "fluidflow": "LaminarFlow",
    "cfd": "LaminarFlow",
    "spf": "LaminarFlow",
    "laminar": "LaminarFlow",
    "ec": "ConductiveMedia",
    "electriccurrents": "ConductiveMedia",
    "mf": "MagneticFields",
    "ewfd": "ElectromagneticWavesFrequencyDomain",
    "wave_optics": "ElectromagneticWavesFrequencyDomain",
    "acoustics": "PressureAcoustics",
    "pressure_acoustics": "PressureAcoustics",
    "secondary_current_distribution": "SecondaryCurrentDistribution",
    "pde": "CoefficientFormPDE",
    "coefficient_form_pde": "CoefficientFormPDE",
    "general_form_pde": "GeneralFormPDE",
    "weak_form_pde": "WeakFormPDE",
    "battery": "LithiumIonBatteryMPH",
    "liion": "LithiumIonBatteryMPH",
    "lumped_battery": "LumpedBattery",
}

VERIFIED_BOUNDARY_FEATURES: dict[str, dict[str, str]] = {
    "HeatTransfer": {
        "TemperatureBoundary": "Fixed boundary temperature (property: T0)",
        "BoundaryHeatSource": "Surface / laser heat flux (property: Qb)",
        "HeatFluxBoundary": "Surface heat flux boundary (property: q0)",
        "ConvectiveHeatFlux": "Convective cooling boundary (properties: h, Text)",
        "HeatSource": "Volumetric heat source (dim=3, property: Q0)",
        "ThermalInsulation": "Default insulating boundary",
        "HeatFlux": "Convective/general boundary heat flux (check COMSOL 6.4 properties)",
    },
    "SolidMechanics": {
        "Fixed": "Zero displacement Dirichlet constraint (note: tag is Fixed in COMSOL 6.4)",
        "BoundaryLoad": "Surface force/traction (properties: forceType, forceReferenceArea, pressure)",
        "LowReflectingBoundary": "Absorbing wave boundary",
        "Free": "Default free boundary (auto-created, selection read-only)",
    },
    "Electrostatics": {
        "ElectricPotential": "Fixed voltage boundary (property: V0)",
        "Ground": "Zero-potential ground boundary",
        "SurfaceChargeDensity": "Prescribed surface charge density (property: rhoqs)",
        "SpaceChargeDensity": "Volumetric space charge density (dim=3, property: rhoq)",
        "ZeroCharge": "Default zero-charge boundary",
    },
    "LaminarFlow": {
        "Inlet": "Fluid inlet velocity/pressure boundary",
        "InletBoundary": "Fluid inlet boundary (COMSOL 6.4 verified; property: U0in)",
        "Outlet": "Fluid outlet pressure/flow boundary",
        "OutletBoundary": "Fluid outlet boundary (COMSOL 6.4 verified; property: p0)",
        "Wall": "No-slip or slip wall boundary",
        "VolumeForce": "Volumetric body force (dim=3)",
    },
    "ElectromagneticWavesFrequencyDomain": {
        "Scattering": "Plane wave input (IncidentField=EField, E0i vector) or open exit",
        "PerfectMagneticConductor": "Magnetic symmetry plane",
    },
    "PressureAcoustics": {
        "SoundHard": "Rigid reflective wall boundary",
        "SoundSoft": "Zero-pressure acoustic soft boundary",
        "Pressure": "Prescribed acoustic pressure (property: p0)",
        "Impedance": "Acoustic boundary impedance (property: Zn)",
        "NormalVelocity": "Normal acoustic velocity (property: nvel)",
        "NormalAcceleration": "Normal acoustic acceleration (property: nacc)",
        "PlaneWaveRadiation": "Plane-wave non-reflecting radiation boundary",
        "SphericalWaveRadiation": "Spherical-wave radiation boundary",
    },
    "SecondaryCurrentDistribution": {
        "Electrolyte": "Ionic conductivity (sigmal_mat=userdef and sigmal)",
        "ElectrodeSurface": "External electrode potential phisext0 and er1.* reaction properties",
    },
    "CoefficientFormPDE": {
        "DirichletBoundary": "Prescribed field value u=r (property: r)",
        "FluxBoundary": "Neumann/Robin flux boundary (properties: g, q)",
        "ZeroFluxBoundary": "Homogeneous Neumann boundary",
        "WeakContribution": "Weak-form boundary contribution (property: weak)",
        "PeriodicCondition": "Periodic boundary condition",
    },
    "ConductiveMedia": {
        "ElectricPotential": "Fixed electric potential (property: V0)",
        "Ground": "Zero-potential ground boundary",
        "NormalCurrentDensity": "Normal current density (property: Jn)",
        "ElectricInsulation": "Insulating boundary",
    },
    "MagneticFields": {
        "MagneticInsulation": "Default tangential magnetic insulation",
        "ExternalCurrentDensity": "Volumetric external current density (property: Je)",
        "MagneticField": "Prescribed tangential magnetic field (property: H0)",
    },
}

BOUNDARY_ALIASES: dict[str, dict[str, str]] = {
    "HeatTransfer": {
        "temperature": "TemperatureBoundary",
        "inwardheatflux": "BoundaryHeatSource",
        "boundaryheatflux": "BoundaryHeatSource",
        "heatfluxboundary": "HeatFluxBoundary",
        "convection": "ConvectiveHeatFlux",
    },
    "SolidMechanics": {
        "fixedconstraint": "Fixed",
        "fixed_constraint": "Fixed",
        "clamp": "Fixed",
        "load": "BoundaryLoad",
        "absorbingboundary": "LowReflectingBoundary",
    },
    "Electrostatics": {
        "voltage": "ElectricPotential",
        "potential": "ElectricPotential",
        "gnd": "Ground",
    },
    "ConductiveMedia": {
        "voltage": "ElectricPotential",
        "potential": "ElectricPotential",
        "gnd": "Ground",
    },
    "ElectromagneticWavesFrequencyDomain": {
        "scatteringboundarycondition": "Scattering",
        "pmc": "PerfectMagneticConductor",
    },
    "PressureAcoustics": {
        "hardwall": "SoundHard",
        "softwall": "SoundSoft",
        "radiation": "PlaneWaveRadiation",
    },
}

STUDY_TYPES: dict[str, str] = {
    "Stationary": "Steady-state solver step",
    "Transient": "Time-dependent solver step (set tlist, rtol)",
    "Eigenfrequency": "Modal / eigenfrequency analysis",
    "FrequencyDomain": "Harmonic frequency-domain sweep",
}

MATERIAL_PRESETS: dict[str, dict[str, str]] = {
    "aluminum": {
        "density": "2700 [kg/m^3]",
        "youngsmodulus": "70e9 [Pa]",
        "poissonsratio": "0.33",
        "thermalconductivity": "238 [W/(m*K)]",
        "heatcapacity": "900 [J/(kg*K)]",
        "thermalexpansioncoefficient": "23e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "copper": {
        "density": "8960 [kg/m^3]",
        "youngsmodulus": "110e9 [Pa]",
        "poissonsratio": "0.35",
        "thermalconductivity": "400 [W/(m*K)]",
        "heatcapacity": "385 [J/(kg*K)]",
        "thermalexpansioncoefficient": "17e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "steel": {
        "density": "7850 [kg/m^3]",
        "youngsmodulus": "200e9 [Pa]",
        "poissonsratio": "0.30",
        "thermalconductivity": "44.5 [W/(m*K)]",
        "heatcapacity": "475 [J/(kg*K)]",
        "thermalexpansioncoefficient": "12.3e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "silicon": {
        "density": "2329 [kg/m^3]",
        "youngsmodulus": "170e9 [Pa]",
        "poissonsratio": "0.28",
        "thermalconductivity": "130 [W/(m*K)]",
        "heatcapacity": "700 [J/(kg*K)]",
        "thermalexpansioncoefficient": "2.6e-6 [1/K]",
        "relativepermittivity": "11.7",
    },
    "water": {
        "density": "998 [kg/m^3]",
        "thermalconductivity": "0.6 [W/(m*K)]",
        "heatcapacity": "4182 [J/(kg*K)]",
        "dynamicviscosity": "1.002e-3 [Pa*s]",
        "relativepermittivity": "80.1",
    },
    "air": {
        "density": "1.204 [kg/m^3]",
        "thermalconductivity": "0.0257 [W/(m*K)]",
        "heatcapacity": "1005 [J/(kg*K)]",
        "dynamicviscosity": "1.82e-5 [Pa*s]",
        "relativepermittivity": "1.0006",
    },
    "titanium": {
        "density": "4506 [kg/m^3]",
        "youngsmodulus": "116e9 [Pa]",
        "poissonsratio": "0.32",
        "thermalconductivity": "21.9 [W/(m*K)]",
        "heatcapacity": "522 [J/(kg*K)]",
        "thermalexpansioncoefficient": "8.6e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "gold": {
        "density": "19300 [kg/m^3]",
        "youngsmodulus": "79e9 [Pa]",
        "poissonsratio": "0.44",
        "thermalconductivity": "317 [W/(m*K)]",
        "heatcapacity": "129 [J/(kg*K)]",
        "thermalexpansioncoefficient": "14.2e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "silver": {
        "density": "10490 [kg/m^3]",
        "youngsmodulus": "83e9 [Pa]",
        "poissonsratio": "0.37",
        "thermalconductivity": "429 [W/(m*K)]",
        "heatcapacity": "235 [J/(kg*K)]",
        "thermalexpansioncoefficient": "18.9e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "glass": {
        "density": "2203 [kg/m^3]",
        "youngsmodulus": "73.1e9 [Pa]",
        "poissonsratio": "0.17",
        "thermalconductivity": "1.38 [W/(m*K)]",
        "heatcapacity": "703 [J/(kg*K)]",
        "thermalexpansioncoefficient": "0.55e-6 [1/K]",
        "relativepermittivity": "3.8",
    },
    "fr4": {
        "density": "1900 [kg/m^3]",
        "youngsmodulus": "22e9 [Pa]",
        "poissonsratio": "0.14",
        "thermalconductivity": "0.3 [W/(m*K)]",
        "heatcapacity": "1369 [J/(kg*K)]",
        "thermalexpansioncoefficient": "18e-6 [1/K]",
        "relativepermittivity": "4.5",
    },
    "pdms": {
        "density": "970 [kg/m^3]",
        "youngsmodulus": "750e3 [Pa]",
        "poissonsratio": "0.49",
        "thermalconductivity": "0.16 [W/(m*K)]",
        "heatcapacity": "1460 [J/(kg*K)]",
        "thermalexpansioncoefficient": "310e-6 [1/K]",
        "relativepermittivity": "2.75",
    },
}


def get_material_preset(name: str) -> dict[str, str] | None:
    """Return a copy of built-in COMSOL property values for a known preset name."""
    preset = MATERIAL_PRESETS.get(name.strip().lower())
    return dict(preset) if preset is not None else None


def validate_physics_tag(
    interface: str,
    session_mode: str = "client-server",
    comsol_version: str | None = "6.4",
) -> tuple[str, list[str], list[str]]:
    """Resolve physics interface tag and flag COMSOL 6.4 compatibility traps.

    Returns (resolved_tag, warnings, errors).
    """
    warnings: list[str] = []
    errors: list[str] = []
    raw = interface.strip()
    if not raw:
        return "", warnings, ["Physics interface name must not be empty."]

    resolved = raw
    if raw not in VERIFIED_PHYSICS:
        alias = PHYSICS_ALIASES.get(raw.lower())
        if alias is not None:
            warnings.append(
                f"Auto-corrected physics interface tag '{raw}' to Java tag '{alias}'."
            )
            resolved = alias
        else:
            warnings.append(
                f"Physics tag '{raw}' is not in the API registry; "
                "passing through directly to COMSOL Java API."
            )

    if comsol_version and not comsol_version.startswith("6.4") and resolved in VERIFIED_PHYSICS:
        warnings.append(
            f"{resolved} on COMSOL {comsol_version} requires local verification. "
            "Published numerical benchmarks used 6.4."
        )

    if resolved in ("HeatTransfer", "HeatTransferInFluids") and session_mode == "stand-alone":
        ver_note = comsol_version or "6.4"
        if ver_note.startswith("6.4"):
            warnings.append(
                "COMSOL 6.4 stand-alone mode crashes on HeatTransfer due to ASHRAE SQLite/"
                "SLF4J initialization in the embedded JVM. Restart server with "
                "'--session client-server' (default) if initialization fails."
            )

    return resolved, warnings, errors


def material_property_groups(properties: dict[str, str]) -> dict[str, dict[str, str]]:
    """Keep ordinary properties on def and route explicit optical constants together."""
    groups: dict[str, dict[str, str]] = {}
    for key, value in properties.items():
        if key in {"RefractiveIndex.n", "RefractiveIndex.ki"}:
            groups.setdefault("RefractiveIndex", {})[key.split(".")[1]] = value
        else:
            groups.setdefault("def", {})[key] = value
    return groups


def boundary_property_target(feature_type: str, key: str) -> tuple[str | None, str]:
    """Route only the default Electrode Reaction child. Preserve other Java keys."""
    if feature_type == "ElectrodeSurface" and key.startswith("er1."):
        return "er1", key[4:]
    return None, key


def validate_boundary_tag(physics_interface: str, feature_type: str) -> tuple[str, list[str]]:
    """Resolve common LLM hallucinated boundary/domain feature tags."""
    warnings: list[str] = []
    raw = feature_type.strip()
    if physics_interface == "HeatTransferInFluids":
        physics_interface = "HeatTransfer"
    aliases = BOUNDARY_ALIASES.get(physics_interface, {})
    verified = VERIFIED_BOUNDARY_FEATURES.get(physics_interface, {})

    if raw in verified:
        return raw, warnings

    alias = aliases.get(raw.lower())
    if alias is not None:
        warnings.append(
            f"Auto-corrected {physics_interface} feature '{raw}' to Java tag '{alias}'."
        )
        return alias, warnings

    return raw, warnings


def export_verified_tags_doc() -> str:
    """Render the legacy tag catalog with per-interface version notes and pitfalls as JSON for MCP resource clients."""
    payload = {
        "comsol_version": "6.4",
        "recommended_session_mode": "client-server",
        "scope": "Legacy tag catalog. Version notes are not numerical validation. "
                 "See comsol://api/capabilities for benchmark coverage.",
        "verified_physics": VERIFIED_PHYSICS,
        "physics_aliases": PHYSICS_ALIASES,
        "verified_boundary_features": VERIFIED_BOUNDARY_FEATURES,
        "boundary_aliases": BOUNDARY_ALIASES,
        "study_types": STUDY_TYPES,
        "material_presets": list(MATERIAL_PRESETS.keys()),
        "known_client_api_pitfalls": [
            "COMSOL 6.4 HeatTransfer crashes in stand-alone mode; use client-server.",
            "Use propertyGroup('def') for ordinary properties and RefractiveIndex for n and ki.",
            "Selection types drop the 'Selection' suffix: Box, Ball, Explicit, Cylinder.",
            "Ball selection radius property is 'r', not 'radius'; entitydim must be a string.",
            "ThermalExpansion must be added as a sub-feature of SolidMechanics lemm1.",
            "max(), min(), and if() evaluate to 0 on boundaries via the client API.",
        ],
    }
    return json.dumps(payload, indent=2)
