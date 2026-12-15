"""Parametric water electrolyzer builders, auxiliary-sweep analysis, and publication plots."""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.cm import ScalarMappable
from matplotlib.collections import PolyCollection
from matplotlib.colors import Normalize
from matplotlib.tri import LinearTriInterpolator, Triangulation
from pydantic import ValidationError

from comsol_mcp.backends.postprocess import file_sha256, model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import ElectrolyzerSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

FARADAY_C_PER_MOL = 96485.33212
THERMONEUTRAL_HHV_V = 1.481
THERMONEUTRAL_LHV_V = 1.253
H2_MOLAR_MASS_KG = 0.00201588
STP_MOLAR_VOL_M3 = 0.022414

SUPPORTED_TOPOLOGIES: tuple[str, ...] = (
    "pem_1d",
    "alkaline_2d",
    "scd_thermal_2d",
    "rib_channel_2d",
    "rib_channel_3d",
)

ELECTROLYZER_STEPS: list[dict[str, Any]] = [
    {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
    {"tag": "stat", "type": "Stationary", "params": {}},
]


def _unwrap(resp: dict[str, Any], action: str) -> dict[str, Any]:
    if not resp.get("ok"):
        raise RuntimeError(f"{action} failed: {'; '.join(resp.get('errors') or ['unknown error'])}")
    return dict(resp.get("data") or {})


def _find_entity(entries: list[dict[str, Any]], label: str) -> int:
    for item in entries:
        if label in item.get("labels", []):
            return int(item["id"])
    raise RuntimeError(f"Could not find entity with label '{label}'")


def _parse_first_float(raw: Any, default: float) -> float:
    match = re.match(r"^\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", str(raw))
    return float(match.group(1)) if match else default


def _extract_frame_stats(eval_data: dict[str, Any], expected_len: int) -> list[dict[str, Any]]:
    frame_stats = eval_data.get("frame_stats")
    if isinstance(frame_stats, list) and len(frame_stats) == expected_len:
        return [dict(item) for item in frame_stats]
    stat = dict(eval_data.get("stats") or {})
    return [stat for _ in range(expected_len)]


def _extract_series(integ_data: dict[str, Any], expected_len: int) -> list[float]:
    values = integ_data.get("values")
    if isinstance(values, list) and len(values) == expected_len:
        return [float(v) for v in values]
    val = float(integ_data.get("value", 0.0))
    return [val for _ in range(expected_len)]


def _build_pem_1d(backend: ComsolBackend, name: str, spec: ElectrolyzerSpec) -> tuple[str, dict[str, Any]]:
    l_gdl = spec.gdl_thickness_m if spec.gdl_thickness_m is not None else 200e-6
    l_mem = spec.membrane_thickness_m if spec.membrane_thickness_m is not None else 180e-6
    t_op = spec.temperature_K if spec.temperature_K is not None else 353.15
    sigma = spec.electrolyte_conductivity_S_m if spec.electrolyte_conductivity_S_m is not None else 10.0
    i0_cat = spec.i0_cathode_A_m2 if spec.i0_cathode_A_m2 is not None else 100.0
    i0_ano = spec.i0_anode_A_m2 if spec.i0_anode_A_m2 is not None else 1e-2
    mat_preset = spec.material_preset or "nafion_117"
    mesh_preset = spec.mesh_preset or "fine"

    model_id = str(_unwrap(backend.model_create(name, dim=1), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "L_gdl": f"{l_gdl:g} [m]",
                    "L_mem": f"{l_mem:g} [m]",
                    "E_cell": f"{spec.cell_voltage_V:g} [V]",
                    "T_op": f"{t_op:g} [K]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Interval",
                "i1",
                {"specify": "coord", "coord": ["0", "L_gdl", "L_gdl+L_mem", "2*L_gdl+L_mem"]},
            ),
            "geom_add_primitive",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        domains = built["domains"]
        dom_h2 = _find_entity(domains, "x_min_domain")
        dom_mem = _find_entity(domains, "x_interior_domain")
        dom_o2 = _find_entity(domains, "x_max_domain")

        pts = sorted(built["boundaries"], key=lambda b: b["centroid"][0])
        pt_h2_ext, pt_h2_cl, pt_o2_cl, pt_o2_ext = [int(p["id"]) for p in pts]

        mat_props = {"sigmal": f"{sigma:g} [S/m]"} if spec.electrolyte_conductivity_S_m is not None else {}
        _unwrap(
            backend.material_define(model_id, "mat_mem", "Membrane Electrolyte", mat_props, preset=mat_preset),
            "material_define",
        )
        _unwrap(
            backend.physics_add(
                model_id,
                "we",
                "WaterElectrolyzer",
                properties={
                    "DefaultElectrodeReactionSettings": {"OperationMode": "Electrolyzer"},
                    "H2GasMixture": {"H2O": "1", "H2O_l": "1"},
                    "O2GasMixture": {"H2O": "1", "H2O_l": "1"},
                },
            ),
            "physics_add",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "we",
                "icph1",
                "ElectrolytePhase",
                1,
                {"sigmal": f"{sigma:g} [S/m]", "minput_temperature": "T_op"},
                mode="update",
            ),
            "boundary_add(icph1)",
        )
        for ftag, ftype, did, props in [
            ("h2gdl1", "H2GasDiffusionLayer", dom_h2, {"sigmas": "1000 [S/m]"}),
            ("mem1", "Membrane", dom_mem, {}),
            ("o2gdl1", "O2GasDiffusionLayer", dom_o2, {"sigmas": "1000 [S/m]"}),
        ]:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "we",
                    ftag,
                    ftype,
                    1,
                    props,
                    selection_mode="entities",
                    entities=[did],
                ),
                f"boundary_add({ftag})",
            )
        for gde_tag, gde_type, rxn_tag, rxn_type, pid, i0_val in [
            ("th2gde1", "ThinH2GasDiffusionElectrode", "th2gder1", "ThinH2GasDiffusionElectrodeReaction", pt_h2_cl, i0_cat),
            ("to2gde1", "ThinO2GasDiffusionElectrode", "to2gder1", "ThinO2GasDiffusionElectrodeReaction", pt_o2_cl, i0_ano),
        ]:
            _unwrap(
                backend.boundary_add(
                    model_id, "we", gde_tag, gde_type, 0, {}, selection_mode="entities", entities=[pid]
                ),
                f"boundary_add({gde_tag})",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "we",
                    rxn_tag,
                    rxn_type,
                    0,
                    {"i0_ref": f"{i0_val:g} [A/m^2]"},
                    parent_feature=gde_tag,
                    mode="update",
                ),
                f"boundary_add({rxn_tag})",
            )
        _unwrap(
            backend.boundary_add(
                model_id,
                "we",
                "egnd1",
                "ElectricGround",
                0,
                {},
                selection_mode="entities",
                entities=[pt_h2_ext],
                parent_feature="ecph1",
                mode="create",
            ),
            "boundary_add(egnd1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "we",
                "pot1",
                "ElectricPotential",
                0,
                {"phisbnd": "E_cell"},
                selection_mode="entities",
                entities=[pt_o2_ext],
                parent_feature="ecph1",
                mode="create",
            ),
            "boundary_add(pot1)",
        )
        _unwrap(backend.mesh_build(model_id, preset=mesh_preset), "mesh_build")
        return model_id, {
            "topology": "pem_1d",
            "dim": 1,
            "physics_tag": "we",
            "heat_tag": None,
            "voltage_param": "E_cell",
            "mesh_preset": mesh_preset,
            "thermal": False,
            "Eeq_anode_V": None,
            "Eeq_cathode_V": None,
            "temperature_K": t_op,
            "electrolyte_conductivity_S_m": sigma,
            "geometry": {"l_gdl_m": l_gdl, "l_mem_m": l_mem},
            "roles": {
                "cathode_entities": [pt_h2_ext],
                "anode_entities": [pt_o2_ext],
                "cooling_entities": [],
                "domain_entities": [dom_h2, dom_mem, dom_o2],
                "electrode_dim": 0,
                "cooling_dim": None,
                "domain_dim": 1,
                "h2_cl_entity": pt_h2_cl,
                "o2_cl_entity": pt_o2_cl,
            },
            "expressions": {
                "current_expr": "we.Isx",
                "current_op": "point",
                "total_current_expr": "we.Isx",
                "potential_expr": "we.phil",
                "jnorm_expr": "abs(we.Ilx)",
                "ilx_expr": "we.Ilx",
                "ily_expr": None,
                "eeq_o2_expr": "we.Eeq_to2gder1",
                "eeq_h2_expr": "we.Eeq_th2gder1",
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_alkaline_2d(
    backend: ComsolBackend, name: str, spec: ElectrolyzerSpec
) -> tuple[str, dict[str, Any]]:
    w_ch = spec.gdl_thickness_m if spec.gdl_thickness_m is not None else 2.0e-3
    w_sep = spec.membrane_thickness_m if spec.membrane_thickness_m is not None else 0.5e-3
    h_cell = spec.cell_height_m if spec.cell_height_m is not None else 20.0e-3
    t_op = spec.temperature_K if spec.temperature_K is not None else 333.15
    sigma = spec.electrolyte_conductivity_S_m if spec.electrolyte_conductivity_S_m is not None else 60.0
    i0_cat = spec.i0_cathode_A_m2 if spec.i0_cathode_A_m2 is not None else 10.0
    i0_ano = spec.i0_anode_A_m2 if spec.i0_anode_A_m2 is not None else 1e-2
    mat_preset = spec.material_preset or "koh_30wt"
    mesh_preset = spec.mesh_preset or "normal"

    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_ch": f"{w_ch:g} [m]",
                    "W_sep": f"{w_sep:g} [m]",
                    "H_cell": f"{h_cell:g} [m]",
                    "E_cell": f"{spec.cell_voltage_V:g} [V]",
                    "T_op": f"{t_op:g} [K]",
                },
            ),
            "param_set",
        )
        for tag, w_expr, x_expr in [
            ("r_h2", "W_ch", "0"),
            ("r_sep", "W_sep", "W_ch"),
            ("r_o2", "W_ch", "W_ch+W_sep"),
        ]:
            _unwrap(
                backend.geom_add_primitive(
                    model_id, "Rectangle", tag, {"size": [w_expr, "H_cell"], "pos": [x_expr, "0"]}
                ),
                f"geom_add_primitive({tag})",
            )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        domains = built["domains"]
        boundaries = built["boundaries"]
        dom_h2 = _find_entity(domains, "x_min_domain")
        dom_sep = _find_entity(domains, "x_interior_domain")
        dom_o2 = _find_entity(domains, "x_max_domain")
        bnd_cat = _find_entity(boundaries, "x_min")
        bnd_ano = _find_entity(boundaries, "x_max")

        mat_props = {"sigmal": f"{sigma:g} [S/m]"} if spec.electrolyte_conductivity_S_m is not None else {}
        _unwrap(
            backend.material_define(model_id, "mat_koh", "KOH 30wt%", mat_props, preset=mat_preset),
            "material_define",
        )
        _unwrap(
            backend.physics_add(
                model_id,
                "we",
                "WaterElectrolyzer",
                properties={
                    "DefaultElectrodeReactionSettings": {
                        "ChargeCarryingIon": "Hydroxide",
                        "Phase": "Liquid",
                    },
                    "H2GasMixture": {"H2O_l": "1"},
                    "O2GasMixture": {"H2O_l": "1"},
                },
            ),
            "physics_add",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "we",
                "icph1",
                "ElectrolytePhase",
                2,
                {"minput_temperature": "T_op"},
                mode="update",
            ),
            "boundary_add(icph1)",
        )
        for ftag, ftype, did, props in [
            ("h2gec1", "H2GasElectrolyteCompartment", dom_h2, {}),
            ("sep1", "Separator", dom_sep, {"epsl": f"{spec.porosity:g}"}),
            ("o2gec1", "O2GasElectrolyteCompartment", dom_o2, {}),
        ]:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "we",
                    ftag,
                    ftype,
                    2,
                    props,
                    selection_mode="entities",
                    entities=[did],
                ),
                f"boundary_add({ftag})",
            )
        for es_tag, es_type, rxn_tag, rxn_type, bid, v_expr, i0_val in [
            ("h2es1", "H2ElectrodeSurface", "h2er1", "H2ElectrodeReaction", bnd_cat, "0 [V]", i0_cat),
            ("o2es1", "O2ElectrodeSurface", "o2er1", "O2ElectrodeReaction", bnd_ano, "E_cell", i0_ano),
        ]:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "we",
                    es_tag,
                    es_type,
                    1,
                    {"phisext0": v_expr},
                    selection_mode="entities",
                    entities=[bid],
                ),
                f"boundary_add({es_tag})",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "we",
                    rxn_tag,
                    rxn_type,
                    1,
                    {"i0_ref": f"{i0_val:g} [A/m^2]"},
                    parent_feature=es_tag,
                    mode="update",
                ),
                f"boundary_add({rxn_tag})",
            )
        _unwrap(backend.mesh_build(model_id, preset=mesh_preset), "mesh_build")
        return model_id, {
            "topology": "alkaline_2d",
            "dim": 2,
            "physics_tag": "we",
            "heat_tag": None,
            "voltage_param": "E_cell",
            "mesh_preset": mesh_preset,
            "thermal": False,
            "Eeq_anode_V": None,
            "Eeq_cathode_V": None,
            "temperature_K": t_op,
            "electrolyte_conductivity_S_m": sigma,
            "geometry": {"w_ch_m": w_ch, "w_sep_m": w_sep, "h_cell_m": h_cell},
            "roles": {
                "cathode_entities": [bnd_cat],
                "anode_entities": [bnd_ano],
                "cooling_entities": [],
                "domain_entities": [dom_h2, dom_sep, dom_o2],
                "electrode_dim": 1,
                "cooling_dim": None,
                "domain_dim": 2,
                "h2_cl_entity": None,
                "o2_cl_entity": None,
            },
            "expressions": {
                "current_expr": "we.itot",
                "current_op": "average",
                "total_current_expr": "we.itot",
                "potential_expr": "we.phil",
                "jnorm_expr": "sqrt(we.Ilx^2+we.Ily^2)",
                "ilx_expr": "we.Ilx",
                "ily_expr": "we.Ily",
                "eeq_o2_expr": "we.Eeq_o2er1",
                "eeq_h2_expr": "we.Eeq_h2er1",
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_scd_thermal_2d(
    backend: ComsolBackend, name: str, spec: ElectrolyzerSpec
) -> tuple[str, dict[str, Any]]:
    w_cell = spec.membrane_thickness_m if spec.membrane_thickness_m is not None else 2.0e-3
    h_cell = spec.cell_height_m if spec.cell_height_m is not None else 10.0e-3
    t_cool = spec.temperature_K if spec.temperature_K is not None else 333.15
    sigma = spec.electrolyte_conductivity_S_m if spec.electrolyte_conductivity_S_m is not None else 10.0
    i0_cat = spec.i0_cathode_A_m2 if spec.i0_cathode_A_m2 is not None else 10.0
    i0_ano = spec.i0_anode_A_m2 if spec.i0_anode_A_m2 is not None else 1e-2
    couple_thermal = True if spec.couple_thermal is None else bool(spec.couple_thermal)
    mat_preset = spec.material_preset or "nafion_117"
    mesh_preset = spec.mesh_preset or "normal"

    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_cell": f"{w_cell:g} [m]",
                    "H_cell": f"{h_cell:g} [m]",
                    "E_cell": f"{spec.cell_voltage_V:g} [V]",
                    "T_cool": f"{t_cool:g} [K]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r1", {"size": ["W_cell", "H_cell"], "pos": ["0", "0"]}
            ),
            "geom_add_primitive",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_id = int(built["domains"][0]["id"])
        boundaries = built["boundaries"]
        bnd_cat = _find_entity(boundaries, "x_min")
        bnd_ano = _find_entity(boundaries, "x_max")
        bnd_bot = _find_entity(boundaries, "y_min")
        bnd_top = _find_entity(boundaries, "y_max")

        mat_props = {"sigmal": f"{sigma:g} [S/m]"} if spec.electrolyte_conductivity_S_m is not None else {}
        _unwrap(
            backend.material_define(model_id, "mat1", "Electrolyte Membrane", mat_props, preset=mat_preset),
            "material_define",
        )
        _unwrap(backend.physics_add(model_id, "cd", "SecondaryCurrentDistribution"), "physics_add(cd)")
        if not couple_thermal:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "cd",
                    "ice1",
                    "Electrolyte",
                    2,
                    {"minput_temperature": "T_cool"},
                    mode="update",
                ),
                "boundary_add(ice1)",
            )
        for es_tag, bid, v_expr, eeq_v, i0_val in [
            ("es_cat", bnd_cat, "0 [V]", spec.Eeq_cathode_V, i0_cat),
            ("es_ano", bnd_ano, "E_cell", spec.Eeq_anode_V, i0_ano),
        ]:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "cd",
                    es_tag,
                    "ElectrodeSurface",
                    1,
                    {"phisext0": v_expr},
                    selection_mode="entities",
                    entities=[bid],
                ),
                f"boundary_add({es_tag})",
            )
            rxn_props: dict[str, Any] = {
                "Eeq": f"{eeq_v:g} [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": f"{i0_val:g} [A/m^2]",
                "alphaa": f"{spec.alpha_a:g}",
                "alphac": f"{spec.alpha_c:g}",
            }
            if not couple_thermal:
                rxn_props["minput_temperature"] = "T_cool"
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "cd",
                    "er1",
                    "ElectrodeReaction",
                    1,
                    rxn_props,
                    parent_feature=es_tag,
                    mode="update",
                ),
                f"boundary_add({es_tag}/er1)",
            )

        if couple_thermal:
            _unwrap(backend.physics_add(model_id, "ht", "HeatTransfer"), "physics_add(ht)")
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "ht",
                    "temp_cool",
                    "TemperatureBoundary",
                    1,
                    {"T0": "T_cool"},
                    selection_mode="entities",
                    entities=[bnd_bot, bnd_top],
                ),
                "boundary_add(temp_cool)",
            )
            _unwrap(
                backend.multiphysics_add(model_id, "ech1", "ElectrochemicalHeating"),
                "multiphysics_add(ech1)",
            )

        _unwrap(backend.mesh_build(model_id, preset=mesh_preset), "mesh_build")
        return model_id, {
            "topology": "scd_thermal_2d",
            "dim": 2,
            "physics_tag": "cd",
            "heat_tag": "ht" if couple_thermal else None,
            "voltage_param": "E_cell",
            "mesh_preset": mesh_preset,
            "thermal": couple_thermal,
            "Eeq_anode_V": spec.Eeq_anode_V,
            "Eeq_cathode_V": spec.Eeq_cathode_V,
            "temperature_K": t_cool,
            "electrolyte_conductivity_S_m": sigma,
            "geometry": {"w_cell_m": w_cell, "h_cell_m": h_cell},
            "roles": {
                "cathode_entities": [bnd_cat],
                "anode_entities": [bnd_ano],
                "cooling_entities": [bnd_bot, bnd_top] if couple_thermal else [],
                "domain_entities": [dom_id],
                "electrode_dim": 1,
                "cooling_dim": 1 if couple_thermal else None,
                "domain_dim": 2,
                "h2_cl_entity": None,
                "o2_cl_entity": None,
            },
            "expressions": {
                "current_expr": "cd.itot",
                "current_op": "average",
                "total_current_expr": "cd.itot",
                "potential_expr": "phil",
                "jnorm_expr": "sqrt(cd.Ilx^2+cd.Ily^2)",
                "ilx_expr": "cd.Ilx",
                "ily_expr": "cd.Ily",
                "eeq_o2_expr": None,
                "eeq_h2_expr": None,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_rib_channel(
    backend: ComsolBackend, name: str, spec: ElectrolyzerSpec, dim: int
) -> tuple[str, dict[str, Any]]:
    w_rib = spec.rib_width_m if spec.rib_width_m is not None else 1.8e-3
    w_ch = spec.channel_width_m if spec.channel_width_m is not None else 2.4e-3
    h_gap = spec.cell_height_m if spec.cell_height_m is not None else 2.4e-3
    l_depth = spec.cell_depth_m if spec.cell_depth_m is not None else 8.0e-3
    t_cool = spec.temperature_K if spec.temperature_K is not None else 333.15
    sigma = spec.electrolyte_conductivity_S_m if spec.electrolyte_conductivity_S_m is not None else 15.0
    i0_cat = spec.i0_cathode_A_m2 if spec.i0_cathode_A_m2 is not None else 100.0
    i0_ano = spec.i0_anode_A_m2 if spec.i0_anode_A_m2 is not None else 1.0
    e_cell = spec.cell_voltage_V if "cell_voltage_V" in spec.model_fields_set else 2.0
    couple_thermal = True if spec.couple_thermal is None else bool(spec.couple_thermal)
    mesh_preset = spec.mesh_preset or "normal"
    topology = "rib_channel_2d" if dim == 2 else "rib_channel_3d"

    model_id = str(_unwrap(backend.model_create(name, dim=dim), "model_create")["model_id"])
    try:
        params: dict[str, str] = {
            "W_rib": f"{w_rib:g} [m]",
            "W_ch": f"{w_ch:g} [m]",
            "H_gap": f"{h_gap:g} [m]",
            "E_cell": f"{e_cell:g} [V]",
            "T_cool": f"{t_cool:g} [K]",
        }
        if dim == 3:
            params["L_depth"] = f"{l_depth:g} [m]"
        _unwrap(backend.param_set(model_id, params), "param_set")

        segments = [
            ("r1" if dim == 2 else "b1", "W_rib", "0"),
            ("r2" if dim == 2 else "b2", "W_ch", "W_rib"),
            ("r3" if dim == 2 else "b3", "W_rib", "W_rib+W_ch"),
        ]
        for tag, w_expr, x_expr in segments:
            if dim == 2:
                shape, props = "Rectangle", {"size": [w_expr, "H_gap"], "pos": [x_expr, "0"]}
            else:
                shape, props = "Block", {"size": [w_expr, "L_depth", "H_gap"], "pos": [x_expr, "0", "0"]}
            _unwrap(backend.geom_add_primitive(model_id, shape, tag, props), f"geom_add_primitive({tag})")

        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_ids = [int(d["id"]) for d in built["domains"]]
        min_label = "y_min" if dim == 2 else "z_min"
        max_label = "y_max" if dim == 2 else "z_max"
        cat_bnds, ano_bnds, cool_bnds = [], [], []
        for bnd in built["boundaries"]:
            bid = int(bnd["id"])
            cx = float(bnd["centroid"][0])
            labels = bnd.get("labels", [])
            if min_label in labels:
                if cx < w_rib or cx > (w_rib + w_ch):
                    cat_bnds.append(bid)
                else:
                    cool_bnds.append(bid)
            elif max_label in labels:
                if w_rib < cx < (w_rib + w_ch):
                    ano_bnds.append(bid)
                else:
                    cool_bnds.append(bid)

        if spec.material_preset:
            mat_props = {"sigmal": f"{sigma:g} [S/m]"}
            _unwrap(
                backend.material_define(model_id, "mat1", "MEA Electrolyte", mat_props, preset=spec.material_preset),
                "material_define",
            )
        else:
            _unwrap(
                backend.material_define(
                    model_id,
                    "mat1",
                    "MEA Electrolyte",
                    {
                        "density": "1980 [kg/m^3]",
                        "thermalconductivity": "0.35 [W/(m*K)]",
                        "heatcapacity": "1050 [J/(kg*K)]",
                        "sigmal": f"{sigma:g} [S/m]",
                    },
                ),
                "material_define",
            )

        _unwrap(backend.physics_add(model_id, "cd", "SecondaryCurrentDistribution"), "physics_add(cd)")
        if not couple_thermal:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "cd",
                    "ice1",
                    "Electrolyte",
                    dim,
                    {"minput_temperature": "T_cool"},
                    mode="update",
                ),
                "boundary_add(ice1)",
            )
        bdim = dim - 1
        for es_tag, ents, v_expr, eeq_v, i0_val in [
            ("es_cat", cat_bnds, "0 [V]", spec.Eeq_cathode_V, i0_cat),
            ("es_ano", ano_bnds, "E_cell", spec.Eeq_anode_V, i0_ano),
        ]:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "cd",
                    es_tag,
                    "ElectrodeSurface",
                    bdim,
                    {"phisext0": v_expr},
                    selection_mode="entities",
                    entities=ents,
                ),
                f"boundary_add({es_tag})",
            )
            rxn_props: dict[str, Any] = {
                "Eeq": f"{eeq_v:g} [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": f"{i0_val:g} [A/m^2]",
                "alphaa": f"{spec.alpha_a:g}",
                "alphac": f"{spec.alpha_c:g}",
            }
            if not couple_thermal:
                rxn_props["minput_temperature"] = "T_cool"
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "cd",
                    "er1",
                    "ElectrodeReaction",
                    bdim,
                    rxn_props,
                    parent_feature=es_tag,
                    mode="update",
                ),
                f"boundary_add({es_tag}/er1)",
            )

        if couple_thermal:
            _unwrap(backend.physics_add(model_id, "ht", "HeatTransfer"), "physics_add(ht)")
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "ht",
                    "t_cool",
                    "TemperatureBoundary",
                    bdim,
                    {"T0": "T_cool"},
                    selection_mode="entities",
                    entities=cool_bnds,
                ),
                "boundary_add(t_cool)",
            )
            _unwrap(
                backend.multiphysics_add(model_id, "ech1", "ElectrochemicalHeating"),
                "multiphysics_add(ech1)",
            )

        _unwrap(backend.mesh_build(model_id, preset=mesh_preset), "mesh_build")
        jnorm_expr = (
            "sqrt(cd.Ilx^2+cd.Ily^2)" if dim == 2 else "sqrt(cd.Ilx^2+cd.Ily^2+cd.Ilz^2)"
        )
        return model_id, {
            "topology": topology,
            "dim": dim,
            "physics_tag": "cd",
            "heat_tag": "ht" if couple_thermal else None,
            "voltage_param": "E_cell",
            "mesh_preset": mesh_preset,
            "thermal": couple_thermal,
            "Eeq_anode_V": spec.Eeq_anode_V,
            "Eeq_cathode_V": spec.Eeq_cathode_V,
            "temperature_K": t_cool,
            "electrolyte_conductivity_S_m": sigma,
            "geometry": {
                "w_rib_m": w_rib,
                "w_ch_m": w_ch,
                "h_gap_m": h_gap,
                "l_depth_m": l_depth if dim == 3 else None,
            },
            "roles": {
                "cathode_entities": cat_bnds,
                "anode_entities": ano_bnds,
                "cooling_entities": cool_bnds if couple_thermal else [],
                "domain_entities": dom_ids,
                "electrode_dim": bdim,
                "cooling_dim": bdim if couple_thermal else None,
                "domain_dim": dim,
                "h2_cl_entity": None,
                "o2_cl_entity": None,
            },
            "expressions": {
                "current_expr": "cd.itot",
                "current_op": "average",
                "total_current_expr": "cd.itot",
                "potential_expr": "phil",
                "jnorm_expr": jnorm_expr,
                "ilx_expr": "cd.Ilx",
                "ily_expr": "cd.Ily",
                "eeq_o2_expr": None,
                "eeq_h2_expr": None,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_electrolyzer(
    backend: ComsolBackend,
    topology: str,
    name: str | None = None,
    spec: dict[str, Any] | ElectrolyzerSpec | None = None,
) -> dict[str, Any]:
    """Build and mesh a validated parametric water electrolyzer model."""
    if topology not in SUPPORTED_TOPOLOGIES:
        return err_response(
            f"Unsupported electrolyzer topology '{topology}'. Choose one of {list(SUPPORTED_TOPOLOGIES)}."
        )
    try:
        parsed = (
            spec
            if isinstance(spec, ElectrolyzerSpec)
            else ElectrolyzerSpec.model_validate(spec or {})
        )
    except ValidationError as exc:
        return err_response(f"Invalid electrolyzer params: {exc}")

    default_names = {
        "pem_1d": "PEMWE_1D",
        "alkaline_2d": "Alkaline_2D",
        "scd_thermal_2d": "SCD_Thermal_2D",
        "rib_channel_2d": "RibChannel_2D",
        "rib_channel_3d": "RibChannel_3D",
    }
    model_name = (name or default_names[topology]).strip() or default_names[topology]

    try:
        if topology == "pem_1d":
            model_id, meta = _build_pem_1d(backend, model_name, parsed)
        elif topology == "alkaline_2d":
            model_id, meta = _build_alkaline_2d(backend, model_name, parsed)
        elif topology == "scd_thermal_2d":
            model_id, meta = _build_scd_thermal_2d(backend, model_name, parsed)
        elif topology == "rib_channel_2d":
            model_id, meta = _build_rib_channel(backend, model_name, parsed, dim=2)
        else:
            model_id, meta = _build_rib_channel(backend, model_name, parsed, dim=3)
    except Exception as exc:
        return err_response(f"Failed to build electrolyzer '{topology}': {exc}")

    backend.set_electrolyzer_meta(model_id, meta)
    tree = backend.get_model_tree(model_id)
    blocking, preflight_warnings = run_preflight(tree)
    payload = {
        "model_id": model_id,
        "topology": topology,
        "dim": meta["dim"],
        "physics_tag": meta["physics_tag"],
        "heat_tag": meta["heat_tag"],
        "thermal": meta["thermal"],
        "voltage_param": meta["voltage_param"],
        "roles": meta["roles"],
        "ready_to_solve": len(blocking) == 0,
        "blocking_issues": blocking,
        "model_fingerprint": model_tree_fingerprint(tree),
    }
    if blocking:
        return err_response(blocking, data=payload, warnings=preflight_warnings)
    return ok_response(
        payload,
        warnings=preflight_warnings,
        next_steps=[
            f"Call electrolyzer_analyze(model_id='{model_id}', voltages=[1.5, 1.6, 1.7, 1.8, 1.9, 2.0]) "
            "to run a native auxiliary sweep and extract polarization & conservation KPIs."
        ],
    )


def _plot_polarization_breakdown(rows: list[dict[str, Any]], topology: str, out_png: Path) -> None:
    js = np.array([row["current_density_A_cm2"] for row in rows], dtype=float)
    vs = np.array([row["cell_voltage_V"] for row in rows], dtype=float)
    e_rev = np.array([row["reversible_voltage_V"] for row in rows], dtype=float)
    dphi = np.array([row["ohmic_loss_V"] for row in rows], dtype=float)
    effs = np.array([row["voltage_efficiency_hhv_pct"] for row in rows], dtype=float)

    order = np.argsort(js)
    js, vs, e_rev, dphi, effs = js[order], vs[order], e_rev[order], dphi[order], effs[order]

    fig, ax1 = plt.subplots(figsize=(7.4, 4.6), dpi=160)
    try:
        if js.size >= 2:
            ax1.fill_between(js, 0.0, e_rev, color="#cbd5e1", alpha=0.55, label="Reversible Voltage (E_rev)")
            ax1.fill_between(js, e_rev, np.minimum(vs, e_rev + dphi), color="#0d9488", alpha=0.35, label="Ohmic Loss (dphi_l)")
            ax1.fill_between(js, np.minimum(vs, e_rev + dphi), vs, color="#f59e0b", alpha=0.35, label="Activation Overpotential")
        ax1.plot(js, vs, marker="o", linewidth=2.2, color="#0f172a", label="Cell Voltage (V)")
        ax1.set_xlabel("Current Density [A/cm^2]", fontsize=10)
        ax1.set_ylabel("Cell Voltage [V]", fontsize=10, color="#0f172a")
        ax1.set_ylim(0.0, max(2.2, float(np.max(vs)) * 1.12))
        ax1.grid(True, linestyle="--", alpha=0.35)

        ax2 = ax1.twinx()
        ax2.plot(js, effs, marker="s", linestyle="--", linewidth=1.8, color="#b45309", label="HHV Efficiency (%)")
        ax2.set_ylabel("HHV Voltage Efficiency [%]", fontsize=10, color="#b45309")
        ax2.set_ylim(55.0, 105.0)
        ax2.tick_params(axis="y", labelcolor="#b45309")

        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax1.legend(h1 + h2, l1 + l2, loc="lower left", fontsize=8.0, frameon=True, facecolor="#ffffff", framealpha=0.92)
        ax1.set_title(f"Electrolyzer Polarization & Loss Breakdown ({topology})", fontsize=11.5, fontweight="bold")
        fig.tight_layout()
        fig.savefig(out_png)
    finally:
        plt.close(fig)


def _load_2d_tri(csv_path: Path, scale: float = 1.0) -> tuple[Triangulation, np.ndarray]:
    arr = np.loadtxt(csv_path, delimiter=",", skiprows=1)
    mask = np.isfinite(arr[:, 0]) & np.isfinite(arr[:, 1]) & np.isfinite(arr[:, 2])
    xy = arr[mask, :2] * 1e3
    vals = arr[mask, 2] * scale
    _, uniq_idx = np.unique(np.round(xy, 7), axis=0, return_index=True)
    uniq_idx = np.sort(uniq_idx)
    return Triangulation(xy[uniq_idx, 0], xy[uniq_idx, 1]), vals[uniq_idx]


def _add_comsol_cbar(fig: Any, mappable: Any, ax: Any, label: str, vmin: float, vmax: float) -> None:
    cbar = fig.colorbar(mappable, ax=ax, pad=0.045, fraction=0.048)
    cbar.set_label(label, fontsize=9.0, color="#1e293b")
    cbar.ax.tick_params(labelsize=8.0, colors="#334155")
    for spine in cbar.ax.spines.values():
        spine.set_edgecolor("#475569")
        spine.set_linewidth(0.75)
    cbar.ax.text(0.0, 1.03, f"\u25b2 {vmax:.4g}", transform=cbar.ax.transAxes, ha="left", va="bottom", fontsize=8.0, fontweight="bold", color="#0f172a")
    cbar.ax.text(0.0, -0.045, f"\u25bc {vmin:.4g}", transform=cbar.ax.transAxes, ha="left", va="top", fontsize=8.0, fontweight="bold", color="#0f172a")


def _safe_tricontourf(ax: Any, tri: Triangulation, vals: np.ndarray, cmap: str) -> Any:
    vmin = float(np.min(vals))
    vmax = float(np.max(vals))
    if vmax - vmin > 1e-12:
        return ax.tricontourf(tri, vals, levels=32, cmap=cmap)
    return ax.tripcolor(tri, vals, cmap=cmap, vmin=vmin - 0.5, vmax=vmax + 0.5)


def _export_temp_csv(
    backend: ComsolBackend,
    model_id: str,
    expr: str,
    unit: str,
    path: Path,
    solution_index: int,
) -> int:
    data = _unwrap(
        backend.result_export(
            model_id, expr, str(path), fmt="csv", unit=unit, solution_index=solution_index
        ),
        f"result_export({expr})",
    )
    return int(data.get("rows", 0))


def _render_dashboard(
    backend: ComsolBackend,
    model_id: str,
    meta: dict[str, Any],
    rows: list[dict[str, Any]],
    out_png: Path,
    work_dir: Path,
) -> None:
    topology = str(meta["topology"])
    sol_idx = len(rows)
    exprs = meta["expressions"]
    last_v = float(rows[-1]["cell_voltage_V"])

    if topology == "pem_1d":
        phil_csv = work_dir / "pem1d_phil.csv"
        _export_temp_csv(backend, model_id, exprs["potential_expr"], "V", phil_csv, sol_idx)
        arr = np.loadtxt(phil_csv, delimiter=",", skiprows=1)
        mask = np.isfinite(arr[:, 0]) & np.isfinite(arr[:, 1])
        xs_um = arr[mask, 0] * 1e6
        phis = arr[mask, 1]
        order = np.argsort(xs_um)

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.6), dpi=160, facecolor="#ffffff")
        try:
            ax1.plot(xs_um[order], phis[order], linewidth=2.2, color="#0f766e")
            ax1.set_xlabel("x [um]", fontsize=9.5)
            ax1.set_ylabel("Electrolyte Potential [V]", fontsize=9.5)
            ax1.set_title(f"1D Membrane Potential Profile (E_cell = {last_v:g} V)", fontsize=11.0, fontweight="bold")
            ax1.grid(True, linestyle="--", alpha=0.35)

            js = np.array([r["current_density_A_cm2"] for r in rows])
            vs = np.array([r["cell_voltage_V"] for r in rows])
            e_rev = np.array([r["reversible_voltage_V"] for r in rows])
            dphi = np.array([r["ohmic_loss_V"] for r in rows])
            o2 = np.argsort(js)
            if js.size >= 2:
                ax2.fill_between(js[o2], 0.0, e_rev[o2], color="#cbd5e1", alpha=0.55, label="E_rev")
                ax2.fill_between(js[o2], e_rev[o2], np.minimum(vs[o2], e_rev[o2] + dphi[o2]), color="#0d9488", alpha=0.35, label="Ohmic Loss")
                ax2.fill_between(js[o2], np.minimum(vs[o2], e_rev[o2] + dphi[o2]), vs[o2], color="#f59e0b", alpha=0.35, label="Activation Loss")
            ax2.plot(js[o2], vs[o2], marker="o", linewidth=2.2, color="#0f172a", label="Cell Voltage")
            ax2.set_xlabel("Current Density [A/cm^2]", fontsize=9.5)
            ax2.set_ylabel("Cell Voltage [V]", fontsize=9.5)
            ax2.set_title("PEMWE Polarization & Loss Breakdown", fontsize=11.0, fontweight="bold")
            ax2.grid(True, linestyle="--", alpha=0.35)
            ax2.legend(loc="lower right", fontsize=8.0, frameon=True)
            fig.tight_layout()
            fig.savefig(out_png, dpi=160, facecolor="#ffffff")
        finally:
            plt.close(fig)
        return

    if meta["dim"] == 3:
        j_csv = work_dir / "rib3d_jnorm.csv"
        third_expr = "T" if meta["thermal"] else exprs["potential_expr"]
        third_unit = "K" if meta["thermal"] else "V"
        _export_temp_csv(backend, model_id, exprs["jnorm_expr"], "A/m^2", j_csv, sol_idx)
        t_csv = work_dir / "rib3d_t.csv"
        n_nodes = _export_temp_csv(backend, model_id, third_expr, third_unit, t_csv, sol_idx)

        geom = meta["geometry"]
        w_rib = float(geom["w_rib_m"]) * 1e3
        w_ch = float(geom["w_ch_m"]) * 1e3
        x_max = 2.0 * w_rib + w_ch
        y_max = float(geom["l_depth_m"]) * 1e3
        z_max = float(geom["h_gap_m"]) * 1e3

        paper, ink, muted, frame = "#f0f6ff", "#131b23", "#34495c", "#8da1b4"
        fig = plt.figure(figsize=(13.2, 5.8), dpi=160, facecolor=paper)
        try:
            fig.text(0.048, 0.905, "3D Rib-Channel Water Electrolyzer", color=ink, fontsize=22, weight="normal")
            fig.text(0.048, 0.838, f"E_cell = {last_v:g} V  |  {topology}  |  {n_nodes:,} mesh nodes", fontsize=11.2, color=muted)
            fig.add_artist(plt.Line2D([0.048, 0.952], [0.785, 0.785], color=frame, lw=0.9))

            elevation, azimuth = np.deg2rad([25, -62])
            view = np.array([
                [-np.sin(azimuth), -np.sin(elevation) * np.cos(azimuth)],
                [np.cos(azimuth), -np.sin(elevation) * np.sin(azimuth)],
                [0.0, np.cos(elevation)],
            ])

            def _draw_3d(left: float, csv_p: Path, title: str, cmap_name: str, scale: float) -> None:
                pts = np.loadtxt(csv_p, delimiter=",", skiprows=1)
                xyz = pts[:, :3] * 1e3
                vals = pts[:, 3] * scale
                vmin, vmax = float(np.nanmin(vals)), float(np.nanmax(vals))
                if abs(vmax - vmin) < 1e-12:
                    vmax = vmin + 1.0
                fig.text(left, 0.700, title, fontsize=14.0, weight="normal", color=ink)
                ax = fig.add_axes((left, 0.164, 0.355, 0.495), facecolor=paper)
                ax.set_axis_off()
                ax.set_aspect("equal")
                tris, scalars = [], []
                cmap = matplotlib.colormaps[cmap_name]
                norm = Normalize(vmin, vmax, clip=True)
                for axis, bound in ((0, x_max), (1, 0.0), (2, z_max)):
                    face = np.isclose(xyz[:, axis], bound, rtol=0, atol=1e-4)
                    if int(np.sum(face)) < 3:
                        continue
                    fc = xyz[face].copy()
                    fc[:, axis] = bound
                    fv = vals[face]
                    plane = np.delete(fc, axis, axis=1)
                    _, uidx = np.unique(np.round(plane, 7), axis=0, return_index=True)
                    uidx = np.sort(uidx)
                    fc, fv, plane = fc[uidx], fv[uidx], plane[uidx]
                    if len(np.unique(plane[:, 0])) < 2 or len(np.unique(plane[:, 1])) < 2:
                        continue
                    mt = Triangulation(plane[:, 0], plane[:, 1]).triangles
                    tris.extend(fc[mt])
                    scalars.extend(fv[mt].mean(axis=1))
                if tris:
                    proj = np.asarray(tris) @ view
                    ax.add_collection(PolyCollection(proj, facecolors=cmap(norm(scalars)), edgecolors="none", antialiased=False))
                    xy_min, xy_max = proj.min(axis=(0, 1)), proj.max(axis=(0, 1))
                    ax.set(xlim=(xy_min[0] - 0.35, xy_max[0] + 0.35), ylim=(xy_min[1] - 0.35, xy_max[1] + 0.35))
                cax = fig.add_axes((left + 0.36, 0.18, 0.010, 0.46))
                ticks = np.linspace(vmin, vmax, 5)
                cbar = fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="vertical", ticks=ticks)
                cbar.ax.set_yticklabels([f"{t:.3g}" for t in ticks])
                cbar.ax.tick_params(labelsize=10.0, color=muted, labelcolor=ink)
                for spine in cbar.ax.spines.values():
                    spine.set_edgecolor(frame)

            j_pts = np.loadtxt(j_csv, delimiter=",", skiprows=1)
            use_ma = float(np.nanmax(j_pts[:, 3]) * 1e-4) < 0.5
            _draw_3d(0.048, j_csv, f"Current density |J| ({'mA/cm²' if use_ma else 'A/cm²'})", "turbo", 0.1 if use_ma else 1e-4)
            _draw_3d(0.525, t_csv, "Coupled temperature (K)" if meta["thermal"] else "Electrolyte potential (V)", "inferno" if meta["thermal"] else "turbo", 1.0)
            fig.add_artist(plt.Line2D([0.048, 0.952], [0.118, 0.118], color=frame, lw=0.9))
            fig.text(0.048, 0.065, f"{x_max:.1f} x {y_max:.1f} x {z_max:.1f} mm  |  T_cool = {meta['temperature_K']:g} K", color=muted, fontsize=10.5)
            fig.savefig(out_png, dpi=160, facecolor=paper)
        finally:
            plt.close(fig)
        return

    # 2D white-canvas 2x2 multiphysics dashboard
    phil_csv = work_dir / "c2d_phil.csv"
    j_csv = work_dir / "c2d_jnorm.csv"
    ilx_csv = work_dir / "c2d_ilx.csv"
    ily_csv = work_dir / "c2d_ily.csv"
    third_csv = work_dir / "c2d_third.csv"
    _export_temp_csv(backend, model_id, exprs["potential_expr"], "V", phil_csv, sol_idx)
    _export_temp_csv(backend, model_id, exprs["jnorm_expr"], "A/m^2", j_csv, sol_idx)
    _export_temp_csv(backend, model_id, exprs["ilx_expr"], "A/m^2", ilx_csv, sol_idx)
    _export_temp_csv(backend, model_id, exprs["ily_expr"], "A/m^2", ily_csv, sol_idx)
    third_expr = "T" if meta["thermal"] else exprs["ilx_expr"]
    third_unit = "K" if meta["thermal"] else "A/m^2"
    _export_temp_csv(backend, model_id, third_expr, third_unit, third_csv, sol_idx)

    tri_phi, phil = _load_2d_tri(phil_csv, 1.0)
    tri_j, j_acm2 = _load_2d_tri(j_csv, 1e-4)
    use_ma = float(np.max(j_acm2)) < 0.5
    j_vals = j_acm2 * 1e3 if use_ma else j_acm2
    j_unit = "mA/cm^2" if use_ma else "A/cm^2"
    tri_ilx, ilx = _load_2d_tri(ilx_csv, 1.0)
    tri_ily, ily = _load_2d_tri(ily_csv, 1.0)
    tri_3, third_vals = _load_2d_tri(third_csv, 1.0 if meta["thermal"] else 1e-4)

    fig, axes = plt.subplots(2, 2, figsize=(13.6, 8.6), dpi=160, facecolor="#ffffff")
    try:
        fig.suptitle(f"Water Electrolyzer Multiphysics Dashboard ({topology}, E_cell = {last_v:g} V)", fontsize=15, fontweight="bold", color="#0f172a", y=0.97)
        ax1, ax2, ax3, ax4 = axes[0, 0], axes[0, 1], axes[1, 0], axes[1, 1]

        cf1 = _safe_tricontourf(ax1, tri_phi, phil, "turbo")
        try:
            ix, iy = LinearTriInterpolator(tri_ilx, ilx), LinearTriInterpolator(tri_ily, ily)
            xmin, xmax = float(np.min(tri_phi.x)), float(np.max(tri_phi.x))
            ymin, ymax = float(np.min(tri_phi.y)), float(np.max(tri_phi.y))
            gx, gy = np.meshgrid(np.linspace(xmin + 1e-3, xmax - 1e-3, 40), np.linspace(ymin + 1e-3, ymax - 1e-3, 24))
            ug, vg = np.ma.masked_invalid(ix(gx, gy)), np.ma.masked_invalid(iy(gx, gy))
            if np.any(~ug.mask) and np.any(~vg.mask):
                ax1.streamplot(gx, gy, np.nan_to_num(ug.filled(0.0)), np.nan_to_num(vg.filled(0.0)), color="#ffffff", density=0.9, linewidth=0.9)
        except Exception:
            pass
        ax1.set_title("Electrolyte Potential & Current Streamlines", fontsize=11, fontweight="bold")
        ax1.set_xlabel("x [mm]")
        ax1.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf1, ax1, "phil [V]", float(np.min(phil)), float(np.max(phil)))

        cf2 = _safe_tricontourf(ax2, tri_j, j_vals, "turbo")
        ax2.set_title(f"Current Density Magnitude |J| ({j_unit})", fontsize=11, fontweight="bold")
        ax2.set_xlabel("x [mm]")
        ax2.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf2, ax2, f"|J| [{j_unit}]", float(np.min(j_vals)), float(np.max(j_vals)))

        cf3 = _safe_tricontourf(ax3, tri_3, third_vals, "inferno" if meta["thermal"] else "viridis")
        ax3.set_title("Coupled Temperature (K)" if meta["thermal"] else "Axial Current Density Jx (A/cm^2)", fontsize=11, fontweight="bold")
        ax3.set_xlabel("x [mm]")
        ax3.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf3, ax3, "T [K]" if meta["thermal"] else "Jx [A/cm^2]", float(np.min(third_vals)), float(np.max(third_vals)))

        js = np.array([r["current_density_A_cm2"] for r in rows])
        vs = np.array([r["cell_voltage_V"] for r in rows])
        e_rev = np.array([r["reversible_voltage_V"] for r in rows])
        dphi = np.array([r["ohmic_loss_V"] for r in rows])
        o4 = np.argsort(js)
        if js.size >= 2:
            ax4.fill_between(js[o4], 0.0, e_rev[o4], color="#cbd5e1", alpha=0.55, label="E_rev")
            ax4.fill_between(js[o4], e_rev[o4], np.minimum(vs[o4], e_rev[o4] + dphi[o4]), color="#0d9488", alpha=0.35, label="Ohmic Loss")
            ax4.fill_between(js[o4], np.minimum(vs[o4], e_rev[o4] + dphi[o4]), vs[o4], color="#f59e0b", alpha=0.35, label="Activation Loss")
        ax4.plot(js[o4], vs[o4], marker="o", linewidth=2.2, color="#0f172a", label="Cell Voltage")
        ax4.set_xlabel("Current Density [A/cm^2]")
        ax4.set_ylabel("Cell Voltage [V]")
        ax4.set_title("Polarization & Overpotential Breakdown", fontsize=11, fontweight="bold")
        ax4.grid(True, linestyle="--", alpha=0.35)
        ax4.legend(loc="lower right", fontsize=8.0, frameon=True)

        fig.subplots_adjust(left=0.055, right=0.94, top=0.90, bottom=0.075, wspace=0.28, hspace=0.32)
        fig.savefig(out_png, dpi=160, facecolor="#ffffff")
    finally:
        plt.close(fig)


def analyze_electrolyzer(
    backend: ComsolBackend,
    model_id: str,
    voltages: list[float] | None = None,
    study_tag: str = "std1",
    output_dir: str | None = None,
    export_dashboard: bool = True,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve (via native auxiliary sweep when voltages given) and compute electrolyzer KPIs."""
    try:
        meta = backend.get_electrolyzer_meta(model_id)
        tree = backend.get_model_tree(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")

    if meta is None:
        return err_response(
            f"Model '{model_id}' does not carry electrolyzer metadata. "
            "Build it with electrolyzer_build first, or call study_solve + field_integrate directly."
        )

    validated_targets: dict[str, Path] = {}
    if output_dir is not None:
        base_out = Path(output_dir)
        file_specs = {
            "csv": (base_out / "polarization_curve.csv", {".csv"}),
            "curve_png": (base_out / "polarization_curve.png", {".png"}),
            "script": (base_out / "reproduce_electrolyzer.py", {".py"}),
        }
        if export_dashboard:
            file_specs["dashboard_png"] = (base_out / "electrolyzer_dashboard.png", {".png"})
        try:
            for key, (path_obj, suffixes) in file_specs.items():
                validated_targets[key] = validate_file_path(
                    str(path_obj),
                    workspace_dir=workspace_dir,
                    allowed_suffixes=suffixes,
                    must_exist=False,
                )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

    sweep_voltages: list[float]
    if voltages is not None:
        if not voltages:
            return err_response("'voltages' cannot be empty when provided.")
        sweep_voltages = []
        for v in voltages:
            if isinstance(v, bool):
                return err_response("Voltages must be numeric, not booleans.")
            fv = float(v)
            if not math.isfinite(fv) or fv <= 0.0:
                return err_response(f"Cell voltage must be finite and positive (got {v!r}).")
            sweep_voltages.append(fv)

        solved = backend.study_solve(
            model_id,
            study_tag=study_tag,
            steps=ELECTROLYZER_STEPS,
            auxiliary_sweep={
                "param": meta["voltage_param"],
                "values": sweep_voltages,
                "unit": "V",
                "continuation": "last",
            },
        )
        if not solved.get("ok"):
            return err_response(
                solved.get("errors") or ["Electrolyzer auxiliary sweep solve failed."],
                warnings=solved.get("warnings"),
            )
    else:
        if not tree.get("solved"):
            return err_response(
                "Model has not been solved yet. Pass 'voltages' or run study_solve first."
            )
        studies = tree.get("studies") or []
        last_sweep = studies[-1].get("auxiliary_sweep") if studies else None
        if isinstance(last_sweep, dict) and last_sweep.get("values"):
            sweep_voltages = [float(v) for v in last_sweep["values"]]
        else:
            raw_v = (tree.get("params") or {}).get(meta["voltage_param"], "1.8 [V]")
            sweep_voltages = [_parse_first_float(raw_v, 1.8)]

    n_pts = len(sweep_voltages)
    roles = meta["roles"]
    exprs = meta["expressions"]
    edim = int(roles["electrode_dim"])

    prefetch_fn = getattr(backend, "prefetch_postprocess", None)
    if callable(prefetch_fn):
        eval_reqs: list[dict[str, Any]] = [{"expr": exprs["potential_expr"], "unit": "V"}]
        integ_reqs: list[dict[str, Any]] = [
            {
                "expr": exprs["current_expr"],
                "operation": exprs["current_op"],
                "entity_dim": edim,
                "unit": "A/m^2",
                "selection_mode": "entities",
                "entities": roles["anode_entities"],
            }
        ]
        if meta["dim"] in (2, 3):
            integ_reqs.extend(
                [
                    {
                        "expr": exprs["total_current_expr"],
                        "operation": "integral",
                        "entity_dim": edim,
                        "selection_mode": "entities",
                        "entities": roles["anode_entities"],
                    },
                    {
                        "expr": exprs["total_current_expr"],
                        "operation": "integral",
                        "entity_dim": edim,
                        "selection_mode": "entities",
                        "entities": roles["cathode_entities"],
                    },
                    {
                        "expr": exprs["current_expr"],
                        "operation": "average",
                        "entity_dim": edim,
                        "unit": "A/m^2",
                        "selection_mode": "entities",
                        "entities": roles["cathode_entities"],
                    },
                ]
            )
        if exprs.get("eeq_o2_expr") and exprs.get("eeq_h2_expr"):
            o2_ent = [roles["o2_cl_entity"]] if roles.get("o2_cl_entity") else roles["anode_entities"]
            h2_ent = [roles["h2_cl_entity"]] if roles.get("h2_cl_entity") else roles["cathode_entities"]
            op_eeq = "point" if meta["dim"] == 1 else "average"
            integ_reqs.extend(
                [
                    {
                        "expr": exprs["eeq_o2_expr"],
                        "operation": op_eeq,
                        "entity_dim": edim,
                        "unit": "V",
                        "selection_mode": "entities",
                        "entities": o2_ent,
                    },
                    {
                        "expr": exprs["eeq_h2_expr"],
                        "operation": op_eeq,
                        "entity_dim": edim,
                        "unit": "V",
                        "selection_mode": "entities",
                        "entities": h2_ent,
                    },
                ]
            )
        if meta["thermal"]:
            eval_reqs.append({"expr": "T", "unit": "K"})
            integ_reqs.extend(
                [
                    {
                        "expr": "ht.Q",
                        "operation": "integral",
                        "entity_dim": int(roles["domain_dim"]),
                        "selection_mode": "entities",
                        "entities": roles["domain_entities"],
                    },
                    {
                        "expr": "ht.ntflux",
                        "operation": "integral",
                        "entity_dim": int(roles["cooling_dim"]),
                        "selection_mode": "entities",
                        "entities": roles["cooling_entities"],
                    },
                ]
            )
        if meta["topology"] in {"rib_channel_2d", "rib_channel_3d"}:
            eval_reqs.append({"expr": exprs["jnorm_expr"], "unit": "A/m^2", "solution_index": n_pts})
        if output_dir is not None and export_dashboard:
            if meta["topology"] == "pem_1d":
                eval_reqs.append({"expr": exprs["potential_expr"], "unit": "V", "solution_index": n_pts})
            elif meta["dim"] == 3:
                third_expr = "T" if meta["thermal"] else exprs["potential_expr"]
                third_unit = "K" if meta["thermal"] else "V"
                eval_reqs.extend(
                    [
                        {"expr": exprs["jnorm_expr"], "unit": "A/m^2", "solution_index": n_pts},
                        {"expr": third_expr, "unit": third_unit, "solution_index": n_pts},
                    ]
                )
            else:
                third_expr = "T" if meta["thermal"] else exprs["ilx_expr"]
                third_unit = "K" if meta["thermal"] else "A/m^2"
                eval_reqs.extend(
                    [
                        {"expr": exprs["potential_expr"], "unit": "V", "solution_index": n_pts},
                        {"expr": exprs["jnorm_expr"], "unit": "A/m^2", "solution_index": n_pts},
                        {"expr": exprs["ilx_expr"], "unit": "A/m^2", "solution_index": n_pts},
                        {"expr": exprs["ily_expr"], "unit": "A/m^2", "solution_index": n_pts},
                        {"expr": third_expr, "unit": third_unit, "solution_index": n_pts},
                    ]
                )
        try:
            prefetch_fn(model_id, evaluations=eval_reqs, integrations=integ_reqs)
        except Exception:
            pass

    try:
        j_ano_data = _unwrap(
            backend.field_integrate(
                model_id,
                exprs["current_expr"],
                operation=exprs["current_op"],
                entity_dim=edim,
                unit="A/m^2",
                selection_mode="entities",
                entities=roles["anode_entities"],
            ),
            "field_integrate(j_ano)",
        )
        j_ano_series = [abs(v) for v in _extract_series(j_ano_data, n_pts)]

        i_ano_series: list[float] | None = None
        i_cat_series: list[float] | None = None
        j_cat_series: list[float] | None = None
        if meta["dim"] in (2, 3):
            i_ano_data = _unwrap(
                backend.field_integrate(
                    model_id,
                    exprs["total_current_expr"],
                    operation="integral",
                    entity_dim=edim,
                    selection_mode="entities",
                    entities=roles["anode_entities"],
                ),
                "field_integrate(I_ano)",
            )
            i_cat_data = _unwrap(
                backend.field_integrate(
                    model_id,
                    exprs["total_current_expr"],
                    operation="integral",
                    entity_dim=edim,
                    selection_mode="entities",
                    entities=roles["cathode_entities"],
                ),
                "field_integrate(I_cat)",
            )
            j_cat_data = _unwrap(
                backend.field_integrate(
                    model_id,
                    exprs["current_expr"],
                    operation="average",
                    entity_dim=edim,
                    unit="A/m^2",
                    selection_mode="entities",
                    entities=roles["cathode_entities"],
                ),
                "field_integrate(j_cat)",
            )
            i_ano_series = [abs(v) for v in _extract_series(i_ano_data, n_pts)]
            i_cat_series = [abs(v) for v in _extract_series(i_cat_data, n_pts)]
            j_cat_series = [abs(v) for v in _extract_series(j_cat_data, n_pts)]

        phil_eval = _unwrap(
            backend.field_evaluate(model_id, exprs["potential_expr"], unit="V", stats_only=True),
            "field_evaluate(phil)",
        )
        phil_frames = _extract_frame_stats(phil_eval, n_pts)

        if exprs.get("eeq_o2_expr") and exprs.get("eeq_h2_expr"):
            o2_ent = [roles["o2_cl_entity"]] if roles.get("o2_cl_entity") else roles["anode_entities"]
            h2_ent = [roles["h2_cl_entity"]] if roles.get("h2_cl_entity") else roles["cathode_entities"]
            op_eeq = "point" if meta["dim"] == 1 else "average"
            e_o2_series = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id, exprs["eeq_o2_expr"], operation=op_eeq, entity_dim=edim, unit="V",
                        selection_mode="entities", entities=o2_ent,
                    ),
                    "field_integrate(Eeq_O2)",
                ),
                n_pts,
            )
            e_h2_series = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id, exprs["eeq_h2_expr"], operation=op_eeq, entity_dim=edim, unit="V",
                        selection_mode="entities", entities=h2_ent,
                    ),
                    "field_integrate(Eeq_H2)",
                ),
                n_pts,
            )
            e_rev_series = [abs(eo - eh) for eo, eh in zip(e_o2_series, e_h2_series, strict=True)]
        else:
            base_rev = abs(float(meta["Eeq_anode_V"]) - float(meta["Eeq_cathode_V"]))
            e_rev_series = [base_rev for _ in range(n_pts)]

        t_frames: list[dict[str, Any]] | None = None
        q_ohm_series: list[float] | None = None
        q_cool_series: list[float] | None = None
        if meta["thermal"]:
            t_eval = _unwrap(
                backend.field_evaluate(model_id, "T", unit="K", stats_only=True),
                "field_evaluate(T)",
            )
            t_frames = _extract_frame_stats(t_eval, n_pts)
            q_ohm_series = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "ht.Q",
                        operation="integral",
                        entity_dim=int(roles["domain_dim"]),
                        selection_mode="entities",
                        entities=roles["domain_entities"],
                    ),
                    "field_integrate(ht.Q)",
                ),
                n_pts,
            )
            q_cool_series = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "ht.ntflux",
                        operation="integral",
                        entity_dim=int(roles["cooling_dim"]),
                        selection_mode="entities",
                        entities=roles["cooling_entities"],
                    ),
                    "field_integrate(ht.ntflux)",
                ),
                n_pts,
            )

        nonuniformity_ratio: float | None = None
        if meta["topology"] in {"rib_channel_2d", "rib_channel_3d"}:
            jnorm_eval = _unwrap(
                backend.field_evaluate(
                    model_id, exprs["jnorm_expr"], unit="A/m^2", stats_only=True, solution_index=n_pts
                ),
                "field_evaluate(jnorm)",
            )
            j_stats = jnorm_eval.get("stats") or {}
            j_mean = float(j_stats.get("mean") or 0.0)
            j_max = float(j_stats.get("max") or 0.0)
            if j_mean > 0:
                nonuniformity_ratio = j_max / j_mean
    except Exception as exc:
        return err_response(f"Electrolyzer post-processing failed: {exc}")

    rows: list[dict[str, Any]] = []
    charge_errors: list[float] = []
    energy_errors: list[float] = []
    for idx, v_cell in enumerate(sweep_voltages):
        j_m2 = j_ano_series[idx]
        j_cm2 = j_m2 / 1e4
        h2_flux = j_m2 / (2.0 * FARADAY_C_PER_MOL)
        h2_nm3_h_m2 = h2_flux * STP_MOLAR_VOL_M3 * 3600.0
        specific_energy = (v_cell * 2.0 * FARADAY_C_PER_MOL) / (H2_MOLAR_MASS_KG * 3.6e6)
        eta_hhv = min(100.0, (THERMONEUTRAL_HHV_V / v_cell) * 100.0)
        eta_lhv = min(100.0, (THERMONEUTRAL_LHV_V / v_cell) * 100.0)
        p_stat = phil_frames[idx]
        p_max = p_stat.get("max")
        p_min = p_stat.get("min")
        dphi = float(p_max) - float(p_min) if (p_max is not None and p_min is not None) else 0.0
        e_rev = e_rev_series[idx]
        eta_act = max(v_cell - e_rev - dphi, 0.0)

        row: dict[str, Any] = {
            "solution_index": idx + 1,
            "cell_voltage_V": v_cell,
            "current_density_A_m2": j_m2,
            "current_density_A_cm2": j_cm2,
            "h2_flux_mol_m2_s": h2_flux,
            "h2_rate_Nm3_h_m2": h2_nm3_h_m2,
            "specific_energy_kWh_kg_H2": specific_energy,
            "voltage_efficiency_hhv_pct": eta_hhv,
            "voltage_efficiency_lhv_pct": eta_lhv,
            "reversible_voltage_V": e_rev,
            "ohmic_loss_V": dphi,
            "activation_overpotential_V": eta_act,
        }
        if i_ano_series is not None and i_cat_series is not None and j_cat_series is not None:
            ia, ic = i_ano_series[idx], i_cat_series[idx]
            cb_err = abs(ia - ic) / max(ia, ic, 1e-12)
            charge_errors.append(cb_err)
            row["cathode_current_density_A_m2"] = j_cat_series[idx]
            row["charge_balance_rel_error"] = cb_err

        if t_frames is not None and q_ohm_series is not None and q_cool_series is not None:
            ts = t_frames[idx]
            t_min = float(ts.get("min") or meta["temperature_K"])
            t_max = float(ts.get("max") or meta["temperature_K"])
            q_cool = abs(q_cool_series[idx])
            q_ohm = abs(q_ohm_series[idx])
            if i_ano_series is not None:
                q_theo = i_ano_series[idx] * max(v_cell - e_rev, 0.0)
            else:
                q_theo = j_m2 * max(v_cell - e_rev, 0.0)
            e_err = abs(q_cool - q_theo) / max(abs(q_theo), 1e-12)
            if q_theo > 1e-6:
                energy_errors.append(e_err)
            row["T_min_K"] = t_min
            row["T_max_K"] = t_max
            row["delta_T_K"] = t_max - t_min
            row["ohmic_heat_W"] = q_ohm
            row["cooling_heat_flux_W"] = q_cool
            row["theoretical_waste_heat_W"] = q_theo
            row["energy_balance_rel_error"] = e_err

        rows.append(row)

    monotonic = True
    if len(rows) >= 2:
        paired = sorted(zip(sweep_voltages, j_ano_series, strict=True))
        for a, b in zip(paired[:-1], paired[1:], strict=True):
            if b[0] > a[0] and b[0] > (e_rev_series[0] + 0.02) and b[1] <= a[1]:
                monotonic = False
                break

    max_cb_err = max(charge_errors) if charge_errors else None
    max_eb_err = max(energy_errors) if energy_errors else None
    passed = (
        monotonic
        and (max_cb_err is None or max_cb_err < 0.02)
        and (max_eb_err is None or max_eb_err < 0.02)
    )
    conservation = {
        "monotonic_polarization": monotonic,
        "max_charge_balance_rel_error": max_cb_err,
        "max_energy_balance_rel_error": max_eb_err,
        "current_nonuniformity_ratio": nonuniformity_ratio,
        "passed": passed,
    }

    artifacts: dict[str, Any] = {}
    if output_dir is not None:
        out_dir = validated_targets["csv"].parent
        out_dir.mkdir(parents=True, exist_ok=True)

        csv_path = validated_targets["csv"]
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        artifacts["polarization_csv"] = {
            "path": str(csv_path),
            "sha256": file_sha256(csv_path),
        }

        curve_path = validated_targets["curve_png"]
        _plot_polarization_breakdown(rows, str(meta["topology"]), curve_path)
        artifacts["polarization_png"] = {
            "path": str(curve_path),
            "sha256": file_sha256(curve_path),
        }

        if export_dashboard:
            dash_path = validated_targets["dashboard_png"]
            with TemporaryDirectory(dir=out_dir) as tmp_sub:
                _render_dashboard(backend, model_id, meta, rows, dash_path, Path(tmp_sub))
            artifacts["dashboard_png"] = {
                "path": str(dash_path),
                "sha256": file_sha256(dash_path),
            }

        script_path = validated_targets["script"]
        script_path.write_text(backend.get_model_script(model_id), encoding="utf-8")
        artifacts["reproduce_script"] = {
            "path": str(script_path),
            "sha256": file_sha256(script_path),
        }

    return ok_response(
        {
            "model_id": model_id,
            "topology": meta["topology"],
            "study_tag": study_tag,
            "voltages_V": sweep_voltages,
            "points": rows,
            "conservation_checks": conservation,
            "artifacts": artifacts,
            "model_fingerprint": model_tree_fingerprint(backend.get_model_tree(model_id)),
        }
    )
