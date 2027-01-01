"""Pydantic schemas and response helpers for comsol-mcp tools."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from comsol_mcp.security import TAG_RE


class ToolResponse(BaseModel):
    """Standard structured JSON response returned by all MCP tools."""

    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)


def ok_response(
    data: dict[str, Any] | None = None,
    *,
    warnings: list[str] | None = None,
    next_steps: list[str] | None = None,
) -> dict[str, Any]:
    """Construct a successful serialized ToolResponse dictionary."""
    return ToolResponse(
        ok=True,
        data=data or {},
        warnings=warnings or [],
        errors=[],
        next_steps=next_steps or [],
    ).model_dump()


def err_response(
    error: str | list[str],
    *,
    data: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    next_steps: list[str] | None = None,
) -> dict[str, Any]:
    """Construct an error serialized ToolResponse dictionary."""
    errors = [error] if isinstance(error, str) else list(error)
    return ToolResponse(
        ok=False,
        data=data or {},
        warnings=warnings or [],
        errors=errors,
        next_steps=next_steps or [],
    ).model_dump()


class SelectionRef(BaseModel):
    """Omit for all entities, or use mode='named' with a tag or mode='entities' with IDs."""

    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Literal["all", "named", "entities"] = "all"
    name: str | None = Field(default=None, pattern=TAG_RE.pattern)
    # COMSOL entity numbers are one-based and passed to Java as signed JInts.
    entities: list[Annotated[int, Field(gt=0, le=2**31 - 1)]] | None = Field(
        default=None, min_length=1
    )

    @model_validator(mode="after")
    def check_selection(self) -> SelectionRef:
        if self.mode == "all" and (self.name is not None or self.entities is not None):
            raise ValueError("Use mode='named' for a selection name or mode='entities' for IDs.")
        if self.mode == "named" and (self.name is None or self.entities is not None):
            raise ValueError("A named selection requires a name and cannot include entities.")
        if self.mode == "entities" and (self.entities is None or self.name is not None):
            raise ValueError("An entity selection requires IDs and cannot include a name.")
        if self.entities and len(set(self.entities)) != len(self.entities):
            raise ValueError("Entity IDs must be unique.")
        return self

    @classmethod
    def from_parts(cls, mode: str, name: str | None, entities: list[int] | None) -> SelectionRef:
        """Apply the same validation to direct Python backend calls as to MCP input."""
        return cls.model_validate({"mode": mode, "name": name, "entities": entities})


class BoundarySelection(SelectionRef):
    """Explicit scope required even when targeting every entity."""

    mode: Literal["all", "named", "entities"] = Field(...)


class LocalSizeSpec(BaseModel):
    """Local mesh refinement specification."""

    tag: str
    hmax: str
    selection_name: str | None = None
    entities: list[int] | None = None


class AuxiliarySweepSpec(BaseModel):
    """Native COMSOL Stationary auxiliary parameter sweep with continuation."""

    model_config = ConfigDict(extra="forbid")

    param: str = Field(..., pattern=TAG_RE.pattern)
    values: list[float] = Field(..., min_length=1)
    unit: str | None = None
    continuation: Literal["last", "manual", "off"] = "last"

    @model_validator(mode="before")
    @classmethod
    def reject_bool_values(cls, data: Any) -> Any:
        if isinstance(data, dict) and "values" in data and isinstance(data["values"], list):
            for item in data["values"]:
                if isinstance(item, bool):
                    raise ValueError("Auxiliary sweep values must be numeric, not booleans.")
        return data

    @model_validator(mode="after")
    def check_finite_values(self) -> AuxiliarySweepSpec:
        for val in self.values:
            if not math.isfinite(val):
                raise ValueError(f"Auxiliary sweep value must be finite (got {val!r}).")
        return self


class StudyStepSpec(BaseModel):
    """Single step in a multi-step COMSOL study sequence."""

    tag: str = "step1"
    type: str = "Stationary"
    params: dict[str, Any] = Field(default_factory=dict)
    auxiliary_sweep: AuxiliarySweepSpec | None = None


ElectrolyzerTopology = Literal[
    "pem_1d",
    "alkaline_2d",
    "scd_thermal_2d",
    "rib_channel_2d",
    "rib_channel_3d",
]


class ElectrolyzerSpec(BaseModel):
    """Typed parameter specification for parametric electrolyzer construction."""

    model_config = ConfigDict(extra="forbid")

    cell_voltage_V: float = Field(default=1.8, gt=0, allow_inf_nan=False)
    temperature_K: float | None = Field(default=None, gt=200.0, allow_inf_nan=False)
    electrolyte_conductivity_S_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    membrane_thickness_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    gdl_thickness_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    cell_height_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    cell_depth_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    rib_width_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    channel_width_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    i0_cathode_A_m2: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    i0_anode_A_m2: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    alpha_a: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    alpha_c: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    Eeq_anode_V: float = Field(default=1.23, ge=0, allow_inf_nan=False)
    Eeq_cathode_V: float = Field(default=0.0, allow_inf_nan=False)
    porosity: float = Field(default=0.5, gt=0, le=1.0, allow_inf_nan=False)
    couple_thermal: bool | None = None
    mesh_preset: Literal["coarse", "normal", "fine", "finer"] | None = None
    material_preset: str | None = None


AirCathodeTopology = Literal["air_cathode_1d", "air_cathode_2d", "air_cathode_3d"]


class AirCathodeSpec(BaseModel):
    """Typed parameter specification for air-battery cathode mass-transport modeling."""

    model_config = ConfigDict(extra="forbid")

    cell_voltage_V: float = Field(default=1.15, gt=0, allow_inf_nan=False)
    temperature_K: float = Field(default=298.15, gt=200.0, allow_inf_nan=False)
    gdl_thickness_m: float = Field(default=300e-6, gt=0, allow_inf_nan=False)
    electrolyte_thickness_m: float = Field(default=500e-6, gt=0, allow_inf_nan=False)
    cell_depth_m: float = Field(default=2.4e-3, gt=0, allow_inf_nan=False)
    rib_width_m: float = Field(default=600e-6, gt=0, allow_inf_nan=False)
    channel_width_m: float = Field(default=800e-6, gt=0, allow_inf_nan=False)
    o2_diffusivity_m2_s: float = Field(default=3.5e-7, gt=0, allow_inf_nan=False)
    o2_inlet_conc_mol_m3: float = Field(default=8.58, gt=0, allow_inf_nan=False)
    electrolyte_conductivity_S_m: float = Field(default=20.0, gt=0, allow_inf_nan=False)
    i0_cathode_A_m2: float = Field(default=25.0, gt=0, allow_inf_nan=False)
    i0_anode_A_m2: float = Field(default=1000.0, gt=0, allow_inf_nan=False)
    Eeq_cathode_V: float = Field(default=1.40, gt=0, allow_inf_nan=False)
    Eeq_anode_V: float = Field(default=0.0, allow_inf_nan=False)
    alpha_a: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    alpha_c: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    concentration_coupling: bool = True
    mesh_preset: Literal["coarse", "normal", "fine", "finer"] | None = None


PvModuleTopology = Literal["pv_glass_plate_3d", "pv_laminate_3d", "pv_framed_3d"]
PvModuleStackType = Literal["glass_backsheet", "dual_glass"]
PvSupportMode = Literal["fixed_edges", "simply_supported", "four_clamp"]
PvEncapsulantType = Literal["eva", "poe"]


class PvModuleSpec(BaseModel):
    """Typed parameter specification for IEC 61215 PV module mechanical load simulation."""

    model_config = ConfigDict(extra="forbid")

    length_m: float = Field(default=2.0, gt=0.1, le=4.0, allow_inf_nan=False)
    width_m: float = Field(default=1.0, gt=0.1, le=3.0, allow_inf_nan=False)
    module_type: PvModuleStackType = "glass_backsheet"
    encapsulant: PvEncapsulantType = "eva"
    support_mode: PvSupportMode = "fixed_edges"
    front_glass_thickness_m: float | None = Field(default=None, gt=0.0005, le=0.02, allow_inf_nan=False)
    encapsulant_thickness_m: float = Field(default=0.00045, gt=0.0001, le=0.005, allow_inf_nan=False)
    silicon_thickness_m: float = Field(default=0.00018, gt=0.00005, le=0.002, allow_inf_nan=False)
    rear_layer_thickness_m: float | None = Field(default=None, gt=0.0001, le=0.02, allow_inf_nan=False)
    frame_height_m: float = Field(default=0.030, gt=0.005, le=0.10, allow_inf_nan=False)
    frame_flange_width_m: float = Field(default=0.035, gt=0.005, le=0.10, allow_inf_nan=False)
    clamp_offset_ratio: float = Field(default=0.22, ge=0.08, le=0.40, allow_inf_nan=False)
    clamp_length_m: float = Field(default=0.10, gt=0.02, le=0.35, allow_inf_nan=False)
    pressure_Pa: float = Field(default=5400.0, allow_inf_nan=False)
    operating_temperature_C: float = Field(default=25.0, ge=-60.0, le=120.0, allow_inf_nan=False)
    reference_temperature_C: float = Field(default=25.0, ge=-60.0, le=180.0, allow_inf_nan=False)
    include_gravity: bool = False
    include_thermal: bool = False
    geometric_nonlinearity: bool = True
    glass_allowable_stress_MPa: float = Field(default=90.0, gt=0.0, allow_inf_nan=False)
    silicon_allowable_stress_MPa: float = Field(default=130.0, gt=0.0, allow_inf_nan=False)
    frame_yield_stress_MPa: float = Field(default=215.0, gt=0.0, allow_inf_nan=False)
    in_plane_hmax_m: float | None = Field(default=None, gt=0.005, le=0.5, allow_inf_nan=False)
    sweep_layers: int = Field(default=1, ge=1, le=6)

    @model_validator(mode="after")
    def check_clamp_geometry(self) -> PvModuleSpec:
        half_len = 0.5 * self.length_m
        inner_half_len = half_len - self.frame_flange_width_m
        inner_half_w = 0.5 * self.width_m - self.frame_flange_width_m
        if inner_half_len <= 0.05 or inner_half_w <= 0.05:
            raise ValueError("frame_flange_width_m is too large for module length_m/width_m.")
        # Distance from module center (x=0) to clamp center in quarter-symmetry coordinates:
        clamp_center_x = half_len * (1.0 - 2.0 * self.clamp_offset_ratio)
        if clamp_center_x - 0.5 * self.clamp_length_m <= 0.01:
            raise ValueError("clamp_offset_ratio and clamp_length_m overlap the x=0 symmetry plane.")
        if clamp_center_x + 0.5 * self.clamp_length_m >= inner_half_len - 0.01:
            raise ValueError("clamp_offset_ratio and clamp_length_m overlap the end frame flange.")
        return self


ElectrostaticForceTopology = Literal[
    "es_parallel_plate_3d",
    "es_cantilever_3d",
    "es_pull_in_2d",
]
ElectrostaticForcePullInMode = Literal["displacement_controlled", "voltage_sweep"]


ElectromagneticsTopology = Literal[
    "em_parallel_wires_2d",
    "em_induction_heating_2daxi",
    "em_cavity_resonator_3d",
]


class ElectromagneticsSpec(BaseModel):
    """Typed parameter specification for COMSOL 6.4 electromagnetics simulations."""

    model_config = ConfigDict(extra="forbid")

    # 2D parallel wires (Ampere / Maxwell stress force benchmark)
    wire_radius_m: float = Field(default=0.05, gt=1e-4, le=1.0, allow_inf_nan=False)
    wire_separation_m: float = Field(default=0.30, gt=2e-4, le=5.0, allow_inf_nan=False)
    air_domain_radius_m: float = Field(default=1.50, gt=0.05, le=20.0, allow_inf_nan=False)
    wire_current_A: float = Field(default=50.0, gt=0.0, le=1e5, allow_inf_nan=False)
    same_direction: bool = True

    # 2D axisymmetric induction heating (InductionCurrents + HeatTransfer)
    workpiece_radius_m: float = Field(default=0.015, gt=1e-4, le=1.0, allow_inf_nan=False)
    workpiece_height_m: float = Field(default=0.06, gt=1e-3, le=5.0, allow_inf_nan=False)
    coil_radius_m: float = Field(default=0.025, gt=5e-4, le=2.0, allow_inf_nan=False)
    coil_wire_radius_m: float = Field(default=0.004, gt=1e-4, le=0.2, allow_inf_nan=False)
    coil_current_A: float = Field(default=800.0, gt=0.0, le=1e5, allow_inf_nan=False)
    frequency_Hz: float = Field(default=10000.0, gt=1.0, le=1e9, allow_inf_nan=False)
    convection_h_W_m2K: float = Field(default=50.0, gt=0.1, le=1e5, allow_inf_nan=False)
    ambient_temperature_K: float = Field(default=293.15, gt=100.0, le=2000.0, allow_inf_nan=False)
    workpiece_conductivity_S_m: float = Field(default=5.8e7, gt=1.0, le=1e9, allow_inf_nan=False)
    workpiece_relative_permeability: float = Field(default=1.0, ge=1.0, le=1e5, allow_inf_nan=False)
    include_solid_amperes_law: bool = True

    # 3D RF rectangular cavity resonator (WR-90 default)
    cavity_a_m: float = Field(default=0.02286, gt=1e-4, le=5.0, allow_inf_nan=False)
    cavity_b_m: float = Field(default=0.01016, gt=1e-4, le=5.0, allow_inf_nan=False)
    cavity_d_m: float = Field(default=0.02286, gt=1e-4, le=5.0, allow_inf_nan=False)
    wall_conductivity_S_m: float = Field(default=5.7e7, gt=1e2, le=1e9, allow_inf_nan=False)
    use_impedance_walls: bool = True

    mesh_preset: Literal["coarse", "normal", "fine", "finer"] = "normal"

    @model_validator(mode="after")
    def check_em_geometry(self) -> ElectromagneticsSpec:
        if self.wire_separation_m <= 2.2 * self.wire_radius_m:
            raise ValueError("wire_separation_m must exceed 2.2 * wire_radius_m so wires do not overlap.")
        if self.air_domain_radius_m <= self.wire_separation_m + 2.0 * self.wire_radius_m:
            raise ValueError("air_domain_radius_m must enclose both wires with margin.")
        if self.coil_radius_m - self.coil_wire_radius_m <= self.workpiece_radius_m + 1e-4:
            raise ValueError("coil_radius_m - coil_wire_radius_m must exceed workpiece_radius_m.")
        return self


LithiumPlatingTopology = Literal[
    "li_dendrite_growth_2d",
    "li_dendrite_tertiary_2d",
    "li_plating_1d_onset",
]
LithiumPlatingMode = Literal["dc", "pulse_reverse"]


class LithiumPlatingSpec(BaseModel):
    """Typed parameter specification for lithium plating, dendrite growth & Sand's time."""

    model_config = ConfigDict(extra="forbid")

    cell_width_m: float = Field(default=50e-6, gt=2e-6, le=0.01, allow_inf_nan=False)
    separator_height_m: float = Field(default=50e-6, gt=2e-6, le=0.01, allow_inf_nan=False)
    protrusion_height_m: float = Field(default=4e-6, ge=0.2e-6, le=1e-3, allow_inf_nan=False)
    protrusion_width_m: float = Field(default=8e-6, gt=0.5e-6, le=2e-3, allow_inf_nan=False)
    electrolyte_conductivity_S_m: float = Field(default=1.0, gt=1e-4, le=100.0, allow_inf_nan=False)
    li_diffusivity_m2_s: float = Field(default=7.5e-11, gt=1e-14, le=1e-6, allow_inf_nan=False)
    anion_diffusivity_m2_s: float = Field(default=1.32e-10, gt=1e-14, le=1e-6, allow_inf_nan=False)
    initial_salt_conc_mol_m3: float = Field(default=1000.0, gt=1.0, le=1e4, allow_inf_nan=False)
    temperature_K: float = Field(default=298.15, gt=200.0, le=500.0, allow_inf_nan=False)
    i0_A_m2: float = Field(default=100.0, gt=1e-3, le=1e5, allow_inf_nan=False)
    alpha_a: float = Field(default=1.5, gt=0.05, le=4.0, allow_inf_nan=False)
    alpha_c: float = Field(default=0.5, gt=0.05, le=4.0, allow_inf_nan=False)
    avg_current_density_A_m2: float = Field(default=40.0, gt=0.1, le=5000.0, allow_inf_nan=False)
    reverse_current_density_A_m2: float = Field(default=-400.0, lt=0.0, ge=-2e4, allow_inf_nan=False)
    forward_duty_cycle: float = Field(default=0.90, gt=0.5, lt=1.0, allow_inf_nan=False)
    plating_mode: LithiumPlatingMode = "dc"
    include_deformed_geometry: bool = True
    plating_time_s: float = Field(default=1200.0, gt=1.0, le=1e6, allow_inf_nan=False)
    num_time_steps: int = Field(default=10, ge=2, le=50)
    mesh_preset: Literal["coarse", "normal", "fine", "finer"] = "normal"

    @model_validator(mode="after")
    def check_li_geometry(self) -> LithiumPlatingSpec:
        if self.protrusion_height_m >= 0.45 * self.separator_height_m:
            raise ValueError("protrusion_height_m must be less than 45% of separator_height_m.")
        if self.protrusion_width_m >= 0.8 * self.cell_width_m:
            raise ValueError("protrusion_width_m must be smaller than 80% of cell_width_m.")
        return self


class ElectrostaticForceSpec(BaseModel):
    """Typed parameter specification for COMSOL 6.4 electrostatic force & MEMS pull-in simulation."""

    model_config = ConfigDict(extra="forbid")

    # 3D parallel-plate benchmark parameters
    plate_length_m: float = Field(default=100e-6, gt=1e-6, le=0.5, allow_inf_nan=False)
    plate_width_m: float = Field(default=100e-6, gt=1e-6, le=0.5, allow_inf_nan=False)
    plate_thickness_m: float = Field(default=5e-6, gt=0.1e-6, le=0.05, allow_inf_nan=False)
    air_gap_m: float = Field(default=10e-6, gt=0.05e-6, le=0.05, allow_inf_nan=False)
    dielectric_relative_permittivity: float = Field(default=1.0, ge=1.0, le=1000.0, allow_inf_nan=False)
    voltage_V: float = Field(default=10.0, gt=0.0, le=1e5, allow_inf_nan=False)

    # 3D electrostatically actuated cantilever parameters (official cantilever.mph defaults)
    beam_length_m: float = Field(default=300e-6, gt=1e-6, le=0.1, allow_inf_nan=False)
    beam_width_m: float = Field(default=20e-6, gt=0.5e-6, le=0.05, allow_inf_nan=False)
    beam_thickness_m: float = Field(default=2e-6, gt=0.05e-6, le=0.01, allow_inf_nan=False)
    cantilever_gap_m: float = Field(default=2e-6, gt=0.05e-6, le=0.01, allow_inf_nan=False)
    air_pad_x_m: float = Field(default=20e-6, gt=1e-6, le=0.05, allow_inf_nan=False)
    air_pad_y_m: float = Field(default=30e-6, gt=1e-6, le=0.05, allow_inf_nan=False)
    air_height_m: float = Field(default=24e-6, gt=2e-6, le=0.05, allow_inf_nan=False)

    # 2D biased resonator pull-in parameters (official biased_resonator_2d_pull_in.mph defaults)
    resonator_half_length_m: float = Field(default=22.5e-6, gt=1e-6, le=0.01, allow_inf_nan=False)
    resonator_thickness_m: float = Field(default=2.0e-6, gt=0.05e-6, le=0.005, allow_inf_nan=False)
    electrode_half_length_m: float = Field(default=10.0e-6, gt=0.5e-6, le=0.01, allow_inf_nan=False)
    resonator_gap_m: float = Field(default=0.1985e-6, gt=1e-8, le=1e-3, allow_inf_nan=False)
    pull_in_mode: ElectrostaticForcePullInMode = "displacement_controlled"

    # Optional mechanical material overrides
    youngs_modulus_Pa: float | None = Field(default=None, gt=1e5, le=1e13, allow_inf_nan=False)
    poissons_ratio: float | None = Field(default=None, gt=0.0, lt=0.5, allow_inf_nan=False)
    density_kg_m3: float | None = Field(default=None, gt=10.0, le=5e4, allow_inf_nan=False)

    # Numerical & coupling controls
    include_moving_mesh: bool = True
    geometric_nonlinearity: bool = True
    mesh_preset: Literal["coarse", "normal", "fine", "finer"] = "normal"
    sweep_layers: int = Field(default=3, ge=1, le=8)

    @model_validator(mode="after")
    def check_electrostatic_geometry(self) -> ElectrostaticForceSpec:
        if self.electrode_half_length_m >= self.resonator_half_length_m:
            raise ValueError(
                "electrode_half_length_m must be strictly smaller than resonator_half_length_m."
            )
        if self.air_height_m <= self.cantilever_gap_m + self.beam_thickness_m + 1e-6:
            raise ValueError(
                "air_height_m must exceed cantilever_gap_m + beam_thickness_m + 1 um."
            )
        return self


UltrasonicNdtTopology = Literal[
    "ut_pulse_echo_2d",
    "ut_angle_beam_2d",
    "ut_immersion_2d",
    "ut_lamb_dispersion_2d",
]
UltrasonicExcitationMode = Literal["traction", "piezo_pzt5h"]


class UltrasonicNdtSpec(BaseModel):
    """Typed parameter specification for COMSOL 6.4 ultrasonic NDT simulations."""

    model_config = ConfigDict(extra="forbid")

    # Specimen geometry & material
    specimen_material: Literal["carbon_steel", "aluminum"] = "carbon_steel"
    specimen_width_m: float = Field(default=0.06, gt=0.01, le=2.0, allow_inf_nan=False)
    specimen_height_m: float = Field(default=0.03, gt=0.005, le=1.0, allow_inf_nan=False)

    # Excitation transducer
    center_frequency_Hz: float = Field(default=500e3, gt=1e3, le=50e6, allow_inf_nan=False)
    num_cycles: int = Field(default=3, ge=1, le=15)
    excitation_mode: UltrasonicExcitationMode = "traction"
    aperture_width_m: float = Field(default=0.012, gt=0.001, le=0.5, allow_inf_nan=False)
    excitation_pressure_Pa: float = Field(default=1e6, gt=1.0, le=1e10, allow_inf_nan=False)
    piezo_voltage_V: float = Field(default=100.0, gt=0.1, le=5e4, allow_inf_nan=False)
    piezo_thickness_m: float = Field(default=0.002, gt=0.0002, le=0.05, allow_inf_nan=False)

    # Internal flaw / crack
    include_defect: bool = True
    defect_depth_m: float = Field(default=0.015, gt=0.001, le=0.9, allow_inf_nan=False)
    defect_length_m: float = Field(default=0.010, gt=0.0005, le=0.5, allow_inf_nan=False)
    defect_x_m: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)

    # Angle-beam wedge & vertical backwall crack (ut_angle_beam_2d)
    wedge_angle_deg: float = Field(default=28.0, gt=0.0, lt=75.0, allow_inf_nan=False)
    wedge_width_m: float = Field(default=0.022, gt=0.004, le=0.5, allow_inf_nan=False)
    wedge_height_m: float = Field(default=0.014, gt=0.003, le=0.5, allow_inf_nan=False)
    crack_height_m: float = Field(default=0.006, gt=0.0005, le=0.5, allow_inf_nan=False)
    crack_x_m: float = Field(default=0.056, gt=0.005, le=2.0, allow_inf_nan=False)

    # Immersion coupling (ut_immersion_2d)
    water_depth_m: float = Field(default=0.015, gt=0.002, le=1.0, allow_inf_nan=False)
    include_fluid_solid_coupling: bool = True

    # Lamb-wave SAFE dispersion (ut_lamb_dispersion_2d)
    plate_thickness_m: float = Field(default=0.004, gt=0.0002, le=0.2, allow_inf_nan=False)
    plate_width_m: float = Field(default=0.020, gt=0.002, le=1.0, allow_inf_nan=False)
    lamb_frequencies_Hz: list[float] = Field(
        default_factory=lambda: [100e3, 200e3, 300e3, 400e3], min_length=1, max_length=20
    )
    num_modes: int = Field(default=12, ge=4, le=40)

    # Time stepping & mesh
    t_end_s: float | None = Field(default=None, gt=1e-8, le=1.0, allow_inf_nan=False)
    num_time_steps: int = Field(default=70, ge=5, le=400)
    mesh_preset: Literal["coarse", "normal", "fine", "finer"] = "normal"

    @model_validator(mode="after")
    def check_ut_geometry(self) -> UltrasonicNdtSpec:
        if self.defect_depth_m >= self.specimen_height_m - 0.001:
            raise ValueError(
                "defect_depth_m must lie strictly inside specimen_height_m with >= 1 mm margin."
            )
        if self.defect_length_m >= 0.85 * self.specimen_width_m:
            raise ValueError(
                "defect_length_m must be strictly smaller than 85% of specimen_width_m."
            )
        if self.defect_x_m is not None and not (
            0.5 * self.defect_length_m < self.defect_x_m < self.specimen_width_m - 0.5 * self.defect_length_m
        ):
            raise ValueError("defect_x_m places the defect outside specimen_width_m.")
        if self.crack_height_m >= 0.85 * self.specimen_height_m:
            raise ValueError("crack_height_m must be smaller than 85% of specimen_height_m.")
        if self.plate_thickness_m >= self.plate_width_m:
            raise ValueError("plate_thickness_m must be strictly smaller than plate_width_m.")
        for f in self.lamb_frequencies_Hz:
            if not math.isfinite(f) or f <= 0.0:
                raise ValueError(f"lamb_frequencies_Hz entries must be positive finite numbers (got {f!r}).")
        return self


@dataclass(slots=True)
class ModelSummary:
    """Lightweight summary metadata for an open COMSOL model."""

    model_id: str
    name: str
    dim: int
    component_tag: str
    geom_tag: str
    solved: bool = False


@dataclass(slots=True)
class JobRecord:
    """In-memory state of an asynchronous study solve job."""

    job_id: str
    model_id: str
    study_tag: str
    status: Literal["queued", "running", "succeeded", "failed"] = "queued"
    started_at: float | None = None
    finished_at: float | None = None
    elapsed_sec: float | None = None
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
