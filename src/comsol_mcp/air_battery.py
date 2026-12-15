"""Parametric air-battery cathode mass-transport builders, analytical checks, and plots."""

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
from comsol_mcp.models import AirCathodeSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

FARADAY_C_PER_MOL = 96485.33212
GAS_CONSTANT_J_MOL_K = 8.314462618
ELECTRONS_PER_O2 = 4.0

SUPPORTED_AIR_TOPOLOGIES: tuple[str, ...] = (
    "air_cathode_1d",
    "air_cathode_2d",
    "air_cathode_3d",
)

AIR_CATHODE_STEPS: list[dict[str, Any]] = [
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


def _solve_anode_eta(j_val: float, i0_ano: float, alpha_a: float, alpha_c: float, b: float) -> float:
    if j_val <= 0.0:
        return 0.0
    lo, hi = 0.0, 2.0
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        val = i0_ano * (math.exp(alpha_a * mid / b) - math.exp(-alpha_c * mid / b))
        if val < j_val:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _solve_cathode_eta_neg(
    j_val: float,
    c_ratio: float,
    i0_cat: float,
    alpha_a: float,
    alpha_c: float,
    b: float,
) -> float:
    """Return cathode activation overpotential magnitude |eta_c| >= 0 for discharge j >= 0."""
    if j_val <= 0.0 and c_ratio >= 1.0 - 1e-15:
        return 0.0
    # -j = i0_cat * (exp(-alpha_a * mag / b) - c_ratio * exp(alpha_c * mag / b))
    # => c_ratio * exp(alpha_c * mag / b) - exp(-alpha_a * mag / b) = j / i0_cat
    ratio_safe = max(c_ratio, 1e-12)
    target = j_val / max(i0_cat, 1e-12)
    lo = 0.0 if ratio_safe >= 1.0 - 1e-12 else -1.0
    hi = 3.0
    for _ in range(140):
        mid = 0.5 * (lo + hi)
        rhs = ratio_safe * math.exp(min(alpha_c * mid / b, 80.0)) - math.exp(
            max(min(-alpha_a * mid / b, 80.0), -80.0)
        )
        if rhs < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def solve_air_cathode_1d_analytical(
    cell_voltage_V: float,
    *,
    temperature_K: float = 298.15,
    gdl_thickness_m: float = 300e-6,
    electrolyte_thickness_m: float = 500e-6,
    o2_diffusivity_m2_s: float = 3.5e-7,
    o2_inlet_conc_mol_m3: float = 8.58,
    electrolyte_conductivity_S_m: float = 20.0,
    i0_cathode_A_m2: float = 25.0,
    i0_anode_A_m2: float = 1000.0,
    Eeq_cathode_V: float = 1.40,
    Eeq_anode_V: float = 0.0,
    alpha_a: float = 0.5,
    alpha_c: float = 0.5,
    concentration_coupling: bool = True,
) -> dict[str, float]:
    """Solve coupled 1D O2 Fick diffusion + concentration-dependent ORR + Ohm's law."""
    b = GAS_CONSTANT_J_MOL_K * temperature_K / FARADAY_C_PER_MOL
    e_rev = abs(Eeq_cathode_V - Eeq_anode_V)
    j_lim = (
        ELECTRONS_PER_O2
        * FARADAY_C_PER_MOL
        * o2_diffusivity_m2_s
        * o2_inlet_conc_mol_m3
        / gdl_thickness_m
    )

    if cell_voltage_V >= e_rev - 1e-12:
        return {
            "j_A_m2": 0.0,
            "j_lim_A_m2": j_lim,
            "c_cat_mol_m3": o2_inlet_conc_mol_m3,
            "ohmic_loss_V": 0.0,
            "eta_cat_V": 0.0,
            "eta_ano_V": 0.0,
            "eta_conc_V": 0.0,
            "power_W_cm2": 0.0,
            "o2_flux_mol_m2_s": 0.0,
        }

    def _cell_potential_for_j(j_val: float) -> tuple[float, float, float, float, float]:
        c_ratio = (
            max(1.0 - j_val / j_lim, 1e-9 / o2_inlet_conc_mol_m3)
            if concentration_coupling
            else 1.0
        )
        eta_cat_mag = _solve_cathode_eta_neg(
            j_val, c_ratio, i0_cathode_A_m2, alpha_a, alpha_c, b
        )
        eta_ano = _solve_anode_eta(j_val, i0_anode_A_m2, alpha_a, alpha_c, b)
        ohm = j_val * electrolyte_thickness_m / electrolyte_conductivity_S_m
        v_pred = e_rev - eta_cat_mag - eta_ano - ohm
        return v_pred, c_ratio * o2_inlet_conc_mol_m3, eta_cat_mag, eta_ano, ohm

    lo = 0.0
    hi = j_lim * (1.0 - 1e-11) if concentration_coupling else max(j_lim * 20.0, 2.0e5)
    while not concentration_coupling and _cell_potential_for_j(hi)[0] > cell_voltage_V:
        hi *= 2.0
        if hi > 1e8:
            break

    for _ in range(140):
        mid = 0.5 * (lo + hi)
        v_pred, _, _, _, _ = _cell_potential_for_j(mid)
        if v_pred > cell_voltage_V:
            lo = mid
        else:
            hi = mid

    j_sol = 0.5 * (lo + hi)
    _, c_cat, eta_cat_mag, eta_ano, ohm = _cell_potential_for_j(j_sol)
    eta_cat_no_conc = _solve_cathode_eta_neg(
        j_sol, 1.0, i0_cathode_A_m2, alpha_a, alpha_c, b
    )
    eta_conc = max(eta_cat_mag - eta_cat_no_conc, 0.0)
    return {
        "j_A_m2": j_sol,
        "j_lim_A_m2": j_lim,
        "c_cat_mol_m3": c_cat,
        "ohmic_loss_V": ohm,
        "eta_cat_V": eta_cat_mag,
        "eta_ano_V": eta_ano,
        "eta_conc_V": eta_conc,
        "power_W_cm2": cell_voltage_V * j_sol * 1e-4,
        "o2_flux_mol_m2_s": j_sol / (ELECTRONS_PER_O2 * FARADAY_C_PER_MOL),
    }


def _common_params(spec: AirCathodeSpec) -> dict[str, str]:
    return {
        "L_gdl": f"{spec.gdl_thickness_m:g} [m]",
        "L_el": f"{spec.electrolyte_thickness_m:g} [m]",
        "L_depth": f"{spec.cell_depth_m:g} [m]",
        "W_rib": f"{spec.rib_width_m:g} [m]",
        "W_ch": f"{spec.channel_width_m:g} [m]",
        "D_eff": f"{spec.o2_diffusivity_m2_s:g} [m^2/s]",
        "c_air": f"{spec.o2_inlet_conc_mol_m3:g} [mol/m^3]",
        "sigma_l": f"{spec.electrolyte_conductivity_S_m:g} [S/m]",
        "T_op": f"{spec.temperature_K:g} [K]",
        "E_cell": f"{spec.cell_voltage_V:g} [V]",
        "i0_cat": f"{spec.i0_cathode_A_m2:g} [A/m^2]",
        "i0_ano": f"{spec.i0_anode_A_m2:g} [A/m^2]",
    }


def _configure_air_physics(
    backend: ComsolBackend,
    model_id: str,
    spec: AirCathodeSpec,
    *,
    bdim: int,
    dom_el: list[int],
    dom_gdl: list[int],
    b_cat: list[int],
    b_ano: list[int],
    b_air: list[int],
    inspection_id: str | None = None,
) -> None:
    _unwrap(
        backend.material_define(
            model_id,
            "mat_gdl",
            "Carbon GDL",
            {},
            preset="carbon_gdl",
            selection_mode="entities",
            entities=dom_gdl,
        ),
        "material_define(mat_gdl)",
    )
    _unwrap(
        backend.material_define(
            model_id,
            "mat_el",
            "Alkaline Electrolyte",
            {"sigmal": f"{spec.electrolyte_conductivity_S_m:g} [S/m]"},
            preset="koh_30wt",
            selection_mode="entities",
            entities=dom_el,
        ),
        "material_define(mat_el)",
    )

    _unwrap(
        backend.physics_add(
            model_id,
            "cd",
            "SecondaryCurrentDistribution",
            selection_mode="entities",
            entities=dom_el,
        ),
        "physics_add(cd)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "cd",
            "ice1",
            "Electrolyte",
            bdim + 1,
            {
                "sigmal": "sigma_l",
                "editModelInputs": True,
                "minput_temperature": "T_op",
            },
            mode="update",
        ),
        "boundary_add(ice1)",
    )

    co_expr = "max(c, 1e-9 [mol/m^3])/c_air" if spec.concentration_coupling else "1"
    _unwrap(
        backend.boundary_add(
            model_id,
            "cd",
            "es_cat",
            "ElectrodeSurface",
            bdim,
            {
                "phisext0": "E_cell",
                "er1.ElectrodeKinetics": "ConcentrationDependentKinetics",
                "er1.Eeq": f"{spec.Eeq_cathode_V:g} [V]",
                "er1.i0": "i0_cat",
                "er1.alphaa": f"{spec.alpha_a:g}",
                "er1.alphac": f"{spec.alpha_c:g}",
                "er1.CO": co_expr,
                "er1.CR": "1",
                "er1.editModelInputs": True,
                "er1.minput_temperature": "T_op",
            },
            selection_mode="entities",
            entities=b_cat,
            inspection_id=inspection_id,
        ),
        "boundary_add(es_cat)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "cd",
            "es_ano",
            "ElectrodeSurface",
            bdim,
            {
                "phisext0": "0 [V]",
                "er1.ElectrodeKinetics": "ButlerVolmer",
                "er1.Eeq": f"{spec.Eeq_anode_V:g} [V]",
                "er1.i0": "i0_ano",
                "er1.alphaa": f"{spec.alpha_a:g}",
                "er1.alphac": f"{spec.alpha_c:g}",
                "er1.editModelInputs": True,
                "er1.minput_temperature": "T_op",
            },
            selection_mode="entities",
            entities=b_ano,
            inspection_id=inspection_id,
        ),
        "boundary_add(es_ano)",
    )

    _unwrap(
        backend.physics_add(
            model_id,
            "tds",
            "DilutedSpecies",
            selection_mode="entities",
            entities=dom_gdl,
        ),
        "physics_add(tds)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "tds",
            "cdm1",
            "Fluid",
            bdim + 1,
            {"D_c": "D_eff"},
            mode="update",
        ),
        "boundary_add(cdm1)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "tds",
            "init1",
            "init",
            bdim + 1,
            {"initc": ["c_air"]},
            mode="update",
        ),
        "boundary_add(init1)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "tds",
            "conc1",
            "Concentration",
            bdim,
            {"species": ["1"], "c0": ["c_air"]},
            selection_mode="entities",
            entities=b_air,
            inspection_id=inspection_id,
        ),
        "boundary_add(conc1)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "tds",
            "flx1",
            "FluxBoundary",
            bdim,
            {"species": ["1"], "J0": ["cd.iloc_er1/(4*F_const)"]},
            selection_mode="entities",
            entities=b_cat,
            inspection_id=inspection_id,
        ),
        "boundary_add(flx1)",
    )


def _build_air_cathode_1d(
    backend: ComsolBackend, name: str, spec: AirCathodeSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=1), "model_create")["model_id"])
    try:
        _unwrap(backend.param_set(model_id, _common_params(spec)), "param_set")
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Interval",
                "i1",
                {"specify": "coord", "coord": ["0", "L_gdl", "L_gdl+L_el"]},
            ),
            "geom_add_primitive",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        domains = built["domains"]
        dom_gdl = _find_entity(domains, "x_min_domain")
        dom_el = _find_entity(domains, "x_max_domain")

        pts = sorted(built["boundaries"], key=lambda b: b["centroid"][0])
        pt_air, pt_cat, pt_ano = [int(p["id"]) for p in pts]

        _configure_air_physics(
            backend,
            model_id,
            spec,
            bdim=0,
            dom_el=[dom_el],
            dom_gdl=[dom_gdl],
            b_cat=[pt_cat],
            b_ano=[pt_ano],
            b_air=[pt_air],
        )
        _unwrap(backend.mesh_build(model_id, preset=spec.mesh_preset or "fine"), "mesh_build")

        return model_id, {
            "topology": "air_cathode_1d",
            "dim": 1,
            "physics_tag": "cd",
            "species_tag": "tds",
            "voltage_param": "E_cell",
            "spec": spec.model_dump(),
            "geometry": {
                "l_gdl_m": spec.gdl_thickness_m,
                "l_el_m": spec.electrolyte_thickness_m,
            },
            "roles": {
                "electrode_dim": 0,
                "domain_dim": 1,
                "dom_el": [dom_el],
                "dom_gdl": [dom_gdl],
                "cathode_entities": [pt_cat],
                "anode_entities": [pt_ano],
                "air_inlet_entities": [pt_air],
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_air_cathode_2d(
    backend: ComsolBackend, name: str, spec: AirCathodeSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(backend.param_set(model_id, _common_params(spec)), "param_set")
        cols = [
            ("l", "0", "W_rib"),
            ("c", "W_rib", "W_ch"),
            ("r", "W_rib+W_ch", "W_rib"),
        ]
        for suffix, x0, width in cols:
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Rectangle",
                    f"el_{suffix}",
                    {"size": [width, "L_el"], "pos": [x0, "0"]},
                ),
                f"geom_add_primitive(el_{suffix})",
            )
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Rectangle",
                    f"gdl_{suffix}",
                    {"size": [width, "L_gdl"], "pos": [x0, "L_el"]},
                ),
                f"geom_add_primitive(gdl_{suffix})",
            )
        built = _unwrap(backend.geom_build(model_id), "geom_build")

        dom_el: list[int] = []
        dom_gdl: list[int] = []
        for dom in built["domains"]:
            if float(dom["centroid"][1]) < spec.electrolyte_thickness_m:
                dom_el.append(int(dom["id"]))
            else:
                dom_gdl.append(int(dom["id"]))

        insp = _unwrap(backend.boundary_inspect(model_id), "boundary_inspect")
        inspection_id = str(insp["inspection_id"])
        tol = max(spec.electrolyte_thickness_m, spec.gdl_thickness_m) * 1e-3
        y_cat = spec.electrolyte_thickness_m
        y_top = spec.electrolyte_thickness_m + spec.gdl_thickness_m

        b_ano: list[int] = []
        b_cat: list[int] = []
        b_air: list[int] = []
        for bnd in insp["boundaries"]:
            bbox = bnd["bbox"]
            xc = float(bnd["centroid"][0])
            y0, y1 = float(bbox[2]), float(bbox[3])
            if abs(y0) <= tol and abs(y1) <= tol:
                b_ano.append(int(bnd["id"]))
            elif abs(y0 - y_cat) <= tol and abs(y1 - y_cat) <= tol:
                b_cat.append(int(bnd["id"]))
            elif (
                abs(y0 - y_top) <= tol
                and abs(y1 - y_top) <= tol
                and (spec.rib_width_m - tol) < xc < (spec.rib_width_m + spec.channel_width_m + tol)
            ):
                b_air.append(int(bnd["id"]))

        if len(b_ano) != 3 or len(b_cat) != 3 or len(b_air) != 1:
            raise RuntimeError(
                f"Unexpected 2D air-cathode edge counts: b_ano={b_ano}, b_cat={b_cat}, b_air={b_air}"
            )

        _configure_air_physics(
            backend,
            model_id,
            spec,
            bdim=1,
            dom_el=dom_el,
            dom_gdl=dom_gdl,
            b_cat=b_cat,
            b_ano=b_ano,
            b_air=b_air,
            inspection_id=inspection_id,
        )
        _unwrap(backend.mesh_build(model_id, preset=spec.mesh_preset or "fine"), "mesh_build")

        return model_id, {
            "topology": "air_cathode_2d",
            "dim": 2,
            "physics_tag": "cd",
            "species_tag": "tds",
            "voltage_param": "E_cell",
            "spec": spec.model_dump(),
            "geometry": {
                "w_rib_m": spec.rib_width_m,
                "w_ch_m": spec.channel_width_m,
                "w_tot_m": 2.0 * spec.rib_width_m + spec.channel_width_m,
                "l_gdl_m": spec.gdl_thickness_m,
                "l_el_m": spec.electrolyte_thickness_m,
            },
            "roles": {
                "electrode_dim": 1,
                "domain_dim": 2,
                "dom_el": dom_el,
                "dom_gdl": dom_gdl,
                "cathode_entities": b_cat,
                "anode_entities": b_ano,
                "air_inlet_entities": b_air,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_air_cathode_3d(
    backend: ComsolBackend, name: str, spec: AirCathodeSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        _unwrap(backend.param_set(model_id, _common_params(spec)), "param_set")
        cols = [
            ("l", "0", "W_rib"),
            ("c", "W_rib", "W_ch"),
            ("r", "W_rib+W_ch", "W_rib"),
        ]
        for suffix, x0, width in cols:
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Block",
                    f"el_{suffix}",
                    {"size": [width, "L_depth", "L_el"], "pos": [x0, "0", "0"]},
                ),
                f"geom_add_primitive(el_{suffix})",
            )
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Block",
                    f"gdl_{suffix}",
                    {"size": [width, "L_depth", "L_gdl"], "pos": [x0, "0", "L_el"]},
                ),
                f"geom_add_primitive(gdl_{suffix})",
            )
        built = _unwrap(backend.geom_build(model_id), "geom_build")

        dom_el: list[int] = []
        dom_gdl: list[int] = []
        for dom in built["domains"]:
            if float(dom["centroid"][2]) < spec.electrolyte_thickness_m:
                dom_el.append(int(dom["id"]))
            else:
                dom_gdl.append(int(dom["id"]))

        insp = _unwrap(backend.boundary_inspect(model_id), "boundary_inspect")
        inspection_id = str(insp["inspection_id"])
        tol = max(spec.electrolyte_thickness_m, spec.gdl_thickness_m) * 1e-3
        z_cat = spec.electrolyte_thickness_m
        z_top = spec.electrolyte_thickness_m + spec.gdl_thickness_m

        b_ano: list[int] = []
        b_cat: list[int] = []
        b_air: list[int] = []
        for bnd in insp["boundaries"]:
            bbox = bnd["bbox"]
            xc = float(bnd["centroid"][0])
            z0, z1 = float(bbox[4]), float(bbox[5])
            if abs(z0) <= tol and abs(z1) <= tol:
                b_ano.append(int(bnd["id"]))
            elif abs(z0 - z_cat) <= tol and abs(z1 - z_cat) <= tol:
                b_cat.append(int(bnd["id"]))
            elif (
                abs(z0 - z_top) <= tol
                and abs(z1 - z_top) <= tol
                and (spec.rib_width_m - tol) < xc < (spec.rib_width_m + spec.channel_width_m + tol)
            ):
                b_air.append(int(bnd["id"]))

        if len(b_ano) != 3 or len(b_cat) != 3 or len(b_air) != 1:
            raise RuntimeError(
                f"Unexpected 3D air-cathode face counts: b_ano={b_ano}, b_cat={b_cat}, b_air={b_air}"
            )

        _configure_air_physics(
            backend,
            model_id,
            spec,
            bdim=2,
            dom_el=dom_el,
            dom_gdl=dom_gdl,
            b_cat=b_cat,
            b_ano=b_ano,
            b_air=b_air,
            inspection_id=inspection_id,
        )
        _unwrap(backend.mesh_build(model_id, preset=spec.mesh_preset or "normal"), "mesh_build")

        return model_id, {
            "topology": "air_cathode_3d",
            "dim": 3,
            "physics_tag": "cd",
            "species_tag": "tds",
            "voltage_param": "E_cell",
            "spec": spec.model_dump(),
            "geometry": {
                "w_rib_m": spec.rib_width_m,
                "w_ch_m": spec.channel_width_m,
                "w_tot_m": 2.0 * spec.rib_width_m + spec.channel_width_m,
                "l_depth_m": spec.cell_depth_m,
                "l_gdl_m": spec.gdl_thickness_m,
                "l_el_m": spec.electrolyte_thickness_m,
            },
            "roles": {
                "electrode_dim": 2,
                "domain_dim": 3,
                "dom_el": dom_el,
                "dom_gdl": dom_gdl,
                "cathode_entities": b_cat,
                "anode_entities": b_ano,
                "air_inlet_entities": b_air,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_air_cathode(
    backend: ComsolBackend,
    topology: str,
    name: str | None = None,
    spec: dict[str, Any] | AirCathodeSpec | None = None,
) -> dict[str, Any]:
    """Build and mesh a parametric air-battery cathode mass-transport model."""
    if topology not in SUPPORTED_AIR_TOPOLOGIES:
        return err_response(
            f"Unsupported air-cathode topology '{topology}'. "
            f"Choose one of {list(SUPPORTED_AIR_TOPOLOGIES)}."
        )
    try:
        parsed = (
            spec
            if isinstance(spec, AirCathodeSpec)
            else AirCathodeSpec.model_validate(spec or {})
        )
    except ValidationError as exc:
        return err_response(f"Invalid air-cathode params: {exc}")

    default_names = {
        "air_cathode_1d": "AirCathode_1D",
        "air_cathode_2d": "AirCathode_2D",
        "air_cathode_3d": "AirCathode_3D",
    }
    model_name = (name or default_names[topology]).strip() or default_names[topology]

    try:
        if topology == "air_cathode_1d":
            model_id, meta = _build_air_cathode_1d(backend, model_name, parsed)
        elif topology == "air_cathode_2d":
            model_id, meta = _build_air_cathode_2d(backend, model_name, parsed)
        else:
            model_id, meta = _build_air_cathode_3d(backend, model_name, parsed)
    except Exception as exc:
        return err_response(f"Failed to build air cathode '{topology}': {exc}")

    backend.set_air_cathode_meta(model_id, meta)
    tree = backend.get_model_tree(model_id)
    blocking, preflight_warnings = run_preflight(tree)
    payload = {
        "model_id": model_id,
        "topology": topology,
        "dim": meta["dim"],
        "physics_tag": meta["physics_tag"],
        "species_tag": meta["species_tag"],
        "concentration_coupling": parsed.concentration_coupling,
        "voltage_param": meta["voltage_param"],
        "roles": meta["roles"],
        "ready_to_solve": len(blocking) == 0,
        "blocking_issues": blocking,
        "model_fingerprint": model_tree_fingerprint(tree),
    }
    if blocking:
        return err_response(blocking, data=payload, warnings=preflight_warnings)
    if topology == "air_cathode_1d":
        default_vs = [1.35, 1.25, 1.15, 1.05, 0.95, 0.85, 0.70, 0.55]
    elif topology == "air_cathode_2d":
        default_vs = [1.30, 1.15, 1.00, 0.85, 0.70, 0.55]
    else:
        default_vs = [1.30, 1.00, 0.70]
    return ok_response(
        payload,
        warnings=preflight_warnings,
        next_steps=[
            f"Call air_cathode_analyze(model_id='{model_id}', voltages={default_vs}) "
            "to run a native auxiliary sweep and extract limiting current & O2 mass balance."
        ],
    )


def _plot_air_polarization(
    rows: list[dict[str, Any]],
    topology: str,
    j_lim_m2: float,
    out_png: Path,
) -> None:
    js = np.array([row["current_density_A_cm2"] for row in rows], dtype=float)
    vs = np.array([row["cell_voltage_V"] for row in rows], dtype=float)
    ps = np.array([row["power_density_W_cm2"] for row in rows], dtype=float)
    order = np.argsort(js)
    js, vs, ps = js[order], vs[order], ps[order]

    fig, ax1 = plt.subplots(figsize=(7.6, 4.7), dpi=160)
    try:
        ax1.plot(js, vs, marker="o", linewidth=2.3, color="#0f172a", label="Cell Voltage (V)")
        j_lim_cm2 = j_lim_m2 * 1e-4
        if np.max(js) <= j_lim_cm2 * 1.4:
            ax1.axvline(
                j_lim_cm2,
                color="#dc2626",
                linestyle=":",
                linewidth=1.7,
                label=f"Analytical j_lim = {j_lim_cm2:.3f} A/cm^2",
            )
        ax1.set_xlabel("Current Density [A/cm^2]", fontsize=10)
        ax1.set_ylabel("Cell Voltage [V]", fontsize=10, color="#0f172a")
        ax1.set_ylim(0.0, max(1.55, float(np.max(vs)) * 1.12))
        ax1.grid(True, linestyle="--", alpha=0.35)

        ax2 = ax1.twinx()
        ax2.plot(
            js,
            ps,
            marker="s",
            linestyle="--",
            linewidth=2.0,
            color="#0284c7",
            label="Power Density (W/cm^2)",
        )
        ax2.set_ylabel("Power Density [W/cm^2]", fontsize=10, color="#0284c7")
        ax2.set_ylim(0.0, max(0.05, float(np.max(ps)) * 1.2))
        ax2.tick_params(axis="y", labelcolor="#0284c7")

        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax1.legend(
            h1 + h2,
            l1 + l2,
            loc="lower left",
            fontsize=8.2,
            frameon=True,
            facecolor="#ffffff",
            framealpha=0.92,
        )
        ax1.set_title(
            f"Air-Battery Cathode Discharge & Power Density ({topology})",
            fontsize=11.5,
            fontweight="bold",
        )
        fig.tight_layout()
        fig.savefig(out_png)
    finally:
        plt.close(fig)


def _load_2d_tri(csv_path: Path, scale: float = 1.0) -> tuple[Triangulation, np.ndarray]:
    arr = np.loadtxt(csv_path, delimiter=",", skiprows=1)
    mask = np.isfinite(arr[:, 0]) & np.isfinite(arr[:, 1]) & np.isfinite(arr[:, 2])
    xy = arr[mask, :2] * 1e3
    vals = arr[mask, 2] * scale
    _, uidx = np.unique(np.round(xy, 7), axis=0, return_index=True)
    uidx = np.sort(uidx)
    return Triangulation(xy[uidx, 0], xy[uidx, 1]), vals[uidx]


def _safe_tricontourf(
    ax: Any,
    tri: Triangulation,
    vals: np.ndarray,
    cmap: str,
    *,
    line_color: str = "#0f172a",
    line_alpha: float = 0.25,
) -> Any:
    vmin = float(np.min(vals))
    vmax = float(np.max(vals))
    if vmax - vmin > 1e-12:
        cf = ax.tricontourf(tri, vals, levels=36, cmap=cmap)
        ax.tricontour(tri, vals, levels=12, colors=line_color, linewidths=0.45, alpha=line_alpha)
        return cf
    return ax.tripcolor(tri, vals, cmap=cmap, vmin=vmin - 0.5, vmax=vmax + 0.5)


def _select_cloud_frame_index(rows: list[dict[str, Any]]) -> int:
    """Pick the active sweep frame with rich O2 depletion gradients (closest to ~75% depletion)."""
    candidates = [
        (abs(float(r["o2_depletion_pct"]) - 75.0), int(r["solution_index"]))
        for r in rows
        if 15.0 <= float(r["o2_depletion_pct"]) <= 92.0
    ]
    if candidates:
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]
    return len(rows)


def _add_comsol_cbar(fig: Any, mappable: Any, ax: Any, label: str, vmin: float, vmax: float) -> None:
    cbar = fig.colorbar(mappable, ax=ax, pad=0.045, fraction=0.048)
    cbar.set_label(label, fontsize=9.0, color="#1e293b")
    cbar.ax.tick_params(labelsize=8.0, colors="#334155")
    for spine in cbar.ax.spines.values():
        spine.set_edgecolor("#475569")
        spine.set_linewidth(0.75)
    cbar.ax.text(
        0.0,
        1.03,
        f"\u25b2 {vmax:.4g}",
        transform=cbar.ax.transAxes,
        ha="left",
        va="bottom",
        fontsize=8.0,
        fontweight="bold",
        color="#0f172a",
    )
    cbar.ax.text(
        0.0,
        -0.045,
        f"\u25bc {vmin:.4g}",
        transform=cbar.ax.transAxes,
        ha="left",
        va="top",
        fontsize=8.0,
        fontweight="bold",
        color="#0f172a",
    )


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


def _render_air_dashboard(
    backend: ComsolBackend,
    model_id: str,
    meta: dict[str, Any],
    rows: list[dict[str, Any]],
    j_lim_m2: float,
    out_png: Path,
    work_dir: Path,
) -> None:
    topology = str(meta["topology"])
    sol_idx = _select_cloud_frame_index(rows)
    plot_v = float(rows[sol_idx - 1]["cell_voltage_V"])
    spec = meta["spec"]
    c_air = float(spec["o2_inlet_conc_mol_m3"])

    if meta["dim"] == 1:
        c_csv = work_dir / "air1d_c.csv"
        _export_temp_csv(backend, model_id, "c", "mol/m^3", c_csv, sol_idx)
        arr = np.loadtxt(c_csv, delimiter=",", skiprows=1)
        mask = np.isfinite(arr[:, 0]) & np.isfinite(arr[:, 1])
        xs_um = arr[mask, 0] * 1e6
        cs = arr[mask, 1]
        order = np.argsort(xs_um)

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.7), dpi=160, facecolor="#ffffff")
        try:
            ax1.plot(xs_um[order], cs[order], linewidth=2.3, color="#0284c7", label="COMSOL O2 (c)")
            ax1.axvline(
                float(spec["gdl_thickness_m"]) * 1e6,
                color="#475569",
                linestyle="--",
                linewidth=1.2,
                label="GDL / Catalyst Interface",
            )
            ax1.set_xlabel("x [um]", fontsize=9.5)
            ax1.set_ylabel("O2 Concentration [mol/m^3]", fontsize=9.5)
            ax1.set_ylim(-0.2, c_air * 1.1)
            ax1.set_title(
                f"1D GDL O2 Depletion Profile (E_cell = {plot_v:g} V)",
                fontsize=11.0,
                fontweight="bold",
            )
            ax1.grid(True, linestyle="--", alpha=0.35)
            ax1.legend(loc="upper right", fontsize=8.0, frameon=True)

            js = np.array([r["current_density_A_cm2"] for r in rows])
            vs = np.array([r["cell_voltage_V"] for r in rows])
            ps = np.array([r["power_density_W_cm2"] for r in rows])
            o2 = np.argsort(js)
            ax2.plot(js[o2], vs[o2], marker="o", linewidth=2.2, color="#0f172a", label="Cell Voltage")
            j_lim_cm2 = j_lim_m2 * 1e-4
            if np.max(js) <= j_lim_cm2 * 1.4:
                ax2.axvline(
                    j_lim_cm2,
                    color="#dc2626",
                    linestyle=":",
                    linewidth=1.6,
                    label=f"j_lim = {j_lim_cm2:.3f} A/cm^2",
                )
            ax2.set_xlabel("Current Density [A/cm^2]", fontsize=9.5)
            ax2.set_ylabel("Cell Voltage [V]", fontsize=9.5)
            ax2.set_title("1D Air-Cathode Polarization & Power", fontsize=11.0, fontweight="bold")
            ax2.grid(True, linestyle="--", alpha=0.35)
            ax2_r = ax2.twinx()
            ax2_r.plot(
                js[o2],
                ps[o2],
                marker="s",
                linestyle="--",
                linewidth=1.8,
                color="#0284c7",
                label="Power Density",
            )
            ax2_r.set_ylabel("Power Density [W/cm^2]", fontsize=9.5, color="#0284c7")
            ax2_r.tick_params(axis="y", labelcolor="#0284c7")
            h1, l1 = ax2.get_legend_handles_labels()
            h2, l2 = ax2_r.get_legend_handles_labels()
            ax2.legend(h1 + h2, l1 + l2, loc="lower left", fontsize=8.0, frameon=True)
            fig.tight_layout()
            fig.savefig(out_png, dpi=160, facecolor="#ffffff")
        finally:
            plt.close(fig)
        return

    geom = meta["geometry"]
    w_rib_mm = float(geom["w_rib_m"]) * 1e3
    w_ch_mm = float(geom["w_ch_m"]) * 1e3
    w_tot_mm = float(geom["w_tot_m"]) * 1e3
    l_el_mm = float(geom["l_el_m"]) * 1e3
    l_gdl_mm = float(geom["l_gdl_m"]) * 1e3

    if meta["dim"] == 3:
        c_csv = work_dir / "air3d_c.csv"
        j_csv = work_dir / "air3d_jnorm.csv"
        n_nodes = _export_temp_csv(backend, model_id, "c", "mol/m^3", c_csv, sol_idx)
        _export_temp_csv(backend, model_id, "sqrt(cd.Ilx^2+cd.Ily^2+cd.Ilz^2)", "A/m^2", j_csv, sol_idx)

        y_max = float(geom["l_depth_m"]) * 1e3
        z_top_mm = l_el_mm + l_gdl_mm

        paper, ink, muted, frame = "#f0f6ff", "#131b23", "#34495c", "#8da1b4"
        fig = plt.figure(figsize=(13.6, 6.0), dpi=180, facecolor=paper)
        try:
            fig.text(
                0.048,
                0.908,
                "3D Rib-Channel Air-Battery Cathode",
                color=ink,
                fontsize=21.5,
                weight="normal",
            )
            fig.text(
                0.048,
                0.842,
                f"COMSOL Multiphysics ({topology})  |  E_cell = {plot_v:g} V  |  {n_nodes:,} mesh nodes  |  Under-rib O2 starvation",
                fontsize=10.8,
                color=muted,
            )
            fig.add_artist(plt.Line2D([0.048, 0.952], [0.790, 0.790], color=frame, lw=0.9))

            elevation, azimuth = np.deg2rad([25, -62])
            view = np.array([
                [-np.sin(azimuth), -np.sin(elevation) * np.cos(azimuth)],
                [np.cos(azimuth), -np.sin(elevation) * np.sin(azimuth)],
                [0.0, np.cos(elevation)],
            ])

            def _draw_3d_slab(
                left: float,
                csv_p: Path,
                title: str,
                cmap_name: str,
                scale: float,
                z_lo: float,
                z_hi: float,
                z_stretch: float,
            ) -> None:
                raw = np.loadtxt(csv_p, delimiter=",", skiprows=1)
                mask = (
                    np.isfinite(raw[:, 0])
                    & np.isfinite(raw[:, 1])
                    & np.isfinite(raw[:, 2])
                    & np.isfinite(raw[:, 3])
                )
                pts = raw[mask]
                xyz = pts[:, :3] * 1e3
                vals = pts[:, 3] * scale
                vmin, vmax = float(np.nanmin(vals)), float(np.nanmax(vals))
                if abs(vmax - vmin) < 1e-12:
                    vmax = vmin + 1.0
                fig.text(left, 0.705, title, fontsize=13.0, weight="normal", color=ink)
                ax = fig.add_axes((left, 0.164, 0.355, 0.495), facecolor=paper)
                ax.set_axis_off()
                ax.set_aspect("equal")

                xyz_vis = xyz.copy()
                xyz_vis[:, 2] = (xyz[:, 2] - z_lo) * z_stretch
                z_vis_hi = (z_hi - z_lo) * z_stretch

                tris, scalars = [], []
                cmap = matplotlib.colormaps[cmap_name]
                norm = Normalize(vmin, vmax, clip=True)
                for axis, bound in ((0, w_tot_mm), (1, 0.0), (2, z_hi)):
                    face = np.isclose(xyz[:, axis], bound, rtol=0, atol=1e-4)
                    if int(np.sum(face)) < 3:
                        continue
                    fc = xyz_vis[face].copy()
                    fc[:, axis] = bound if axis != 2 else z_vis_hi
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
                    ax.add_collection(
                        PolyCollection(
                            proj,
                            facecolors=cmap(norm(scalars)),
                            edgecolors="none",
                            antialiased=False,
                        )
                    )
                    edges_3d = [
                        ([0.0, w_tot_mm], [0.0, 0.0], [0.0, 0.0]),
                        ([0.0, w_tot_mm], [0.0, 0.0], [z_vis_hi, z_vis_hi]),
                        ([w_tot_mm, w_tot_mm], [0.0, y_max], [0.0, 0.0]),
                        ([w_tot_mm, w_tot_mm], [0.0, y_max], [z_vis_hi, z_vis_hi]),
                        ([0.0, w_tot_mm], [y_max, y_max], [z_vis_hi, z_vis_hi]),
                        ([0.0, 0.0], [0.0, y_max], [z_vis_hi, z_vis_hi]),
                        ([0.0, 0.0], [0.0, 0.0], [0.0, z_vis_hi]),
                        ([w_tot_mm, w_tot_mm], [0.0, 0.0], [0.0, z_vis_hi]),
                        ([w_tot_mm, w_tot_mm], [y_max, y_max], [0.0, z_vis_hi]),
                    ]
                    for ex, ey, ez in edges_3d:
                        ep = np.column_stack([ex, ey, ez]) @ view
                        ax.plot(ep[:, 0], ep[:, 1], color="#1b2736", lw=0.75, alpha=0.8)
                    for x_split in (w_rib_mm, w_rib_mm + w_ch_mm):
                        sp_top = np.column_stack([[x_split, x_split], [0.0, y_max], [z_vis_hi, z_vis_hi]]) @ view
                        ax.plot(sp_top[:, 0], sp_top[:, 1], color="#24384d", lw=0.8, ls="--", alpha=0.75)
                        sp_front = np.column_stack([[x_split, x_split], [0.0, 0.0], [0.0, z_vis_hi]]) @ view
                        ax.plot(sp_front[:, 0], sp_front[:, 1], color="#24384d", lw=0.8, ls="--", alpha=0.75)

                    xy_min, xy_max = proj.min(axis=(0, 1)), proj.max(axis=(0, 1))
                    ax.set(
                        xlim=(xy_min[0] - 0.18, xy_max[0] + 0.18),
                        ylim=(xy_min[1] - 0.18, xy_max[1] + 0.18),
                    )
                cax = fig.add_axes((left + 0.36, 0.18, 0.010, 0.46))
                ticks = np.linspace(vmin, vmax, 5)
                cbar = fig.colorbar(
                    ScalarMappable(norm=norm, cmap=cmap),
                    cax=cax,
                    orientation="vertical",
                    ticks=ticks,
                )
                cbar.ax.set_yticklabels([f"{t:.3g}" for t in ticks])
                cbar.ax.tick_params(labelsize=10.0, color=muted, labelcolor=ink)
                for spine in cbar.ax.spines.values():
                    spine.set_edgecolor(frame)

            j_raw = np.loadtxt(j_csv, delimiter=",", skiprows=1)
            j_fin = j_raw[np.isfinite(j_raw[:, 3]), 3]
            use_ma = float(np.nanmax(j_fin) * 1e-4) < 0.5
            _draw_3d_slab(
                0.048,
                c_csv,
                "Oxygen concentration in GDL (mol/m³)",
                "turbo",
                1.0,
                l_el_mm,
                z_top_mm,
                2.5,
            )
            _draw_3d_slab(
                0.525,
                j_csv,
                f"Electrolyte current density ({'mA/cm²' if use_ma else 'A/cm²'})",
                "turbo",
                0.1 if use_ma else 1e-4,
                0.0,
                l_el_mm,
                1.8,
            )
            fig.add_artist(plt.Line2D([0.048, 0.952], [0.118, 0.118], color=frame, lw=0.9))
            fig.text(
                0.048,
                0.065,
                f"Cell: {w_tot_mm:.1f} x {y_max:.1f} mm  |  GDL: {l_gdl_mm:.2f} mm (z x2.5)  |  Electrolyte: {l_el_mm:.2f} mm (z x1.8)  |  Rib/Channel/Rib: {w_rib_mm:.1f}/{w_ch_mm:.1f}/{w_rib_mm:.1f} mm",
                color=muted,
                fontsize=10.0,
            )
            fig.savefig(out_png, dpi=180, facecolor=paper)
        finally:
            plt.close(fig)
        return

    # 2D 2x2 FULL-BLEED COMSOL-style contour cloud maps (zero empty gray boxes)
    c_csv = work_dir / "air2d_c.csv"
    nx_csv = work_dir / "air2d_nx.csv"
    ny_csv = work_dir / "air2d_ny.csv"
    nmag_csv = work_dir / "air2d_nmag.csv"
    phil_csv = work_dir / "air2d_phil.csv"
    j_csv = work_dir / "air2d_jnorm.csv"
    ilx_csv = work_dir / "air2d_ilx.csv"
    ily_csv = work_dir / "air2d_ily.csv"

    _export_temp_csv(backend, model_id, "c", "mol/m^3", c_csv, sol_idx)
    _export_temp_csv(backend, model_id, "tds.tflux_cx", "mol/(m^2*s)", nx_csv, sol_idx)
    _export_temp_csv(backend, model_id, "tds.tflux_cy", "mol/(m^2*s)", ny_csv, sol_idx)
    _export_temp_csv(backend, model_id, "sqrt(tds.tflux_cx^2+tds.tflux_cy^2)", "mol/(m^2*s)", nmag_csv, sol_idx)
    _export_temp_csv(backend, model_id, "phil", "V", phil_csv, sol_idx)
    _export_temp_csv(backend, model_id, "sqrt(cd.Ilx^2+cd.Ily^2)", "A/m^2", j_csv, sol_idx)
    _export_temp_csv(backend, model_id, "cd.Ilx", "A/m^2", ilx_csv, sol_idx)
    _export_temp_csv(backend, model_id, "cd.Ily", "A/m^2", ily_csv, sol_idx)

    tri_c, c_vals = _load_2d_tri(c_csv, 1.0)
    tri_nx, nx_vals = _load_2d_tri(nx_csv, 1.0)
    tri_ny, ny_vals = _load_2d_tri(ny_csv, 1.0)
    tri_nmag, nmag_mmol = _load_2d_tri(nmag_csv, 1e3)
    tri_phi, phil_vals = _load_2d_tri(phil_csv, 1.0)
    tri_j, j_acm2 = _load_2d_tri(j_csv, 1e-4)
    use_ma = float(np.max(j_acm2)) < 0.5
    j_vals = j_acm2 * 1e3 if use_ma else j_acm2
    j_unit = "mA/cm^2" if use_ma else "A/cm^2"
    tri_ilx, ilx_vals = _load_2d_tri(ilx_csv, 1.0)
    tri_ily, ily_vals = _load_2d_tri(ily_csv, 1.0)

    y_top_mm = l_el_mm + l_gdl_mm

    def _add_rib_channel_markers(ax: Any, y_lo: float, y_hi: float, show_top_bars: bool) -> None:
        for x_split in (w_rib_mm, w_rib_mm + w_ch_mm):
            ax.axvline(x_split, color="#ffffff" if show_top_bars else "#0f172a", ls="--", lw=0.85, alpha=0.65)
        if show_top_bars:
            trans = ax.get_xaxis_transform()
            ax.plot([0.0, w_rib_mm], [1.015, 1.015], transform=trans, color="#dc2626", lw=3.2, clip_on=False)
            ax.plot([w_rib_mm + w_ch_mm, w_tot_mm], [1.015, 1.015], transform=trans, color="#dc2626", lw=3.2, clip_on=False)
            ax.plot([w_rib_mm, w_rib_mm + w_ch_mm], [1.015, 1.015], transform=trans, color="#0284c7", lw=3.2, clip_on=False)
            ax.text(0.5 * w_rib_mm, 1.032, "Rib", transform=trans, ha="center", va="bottom", fontsize=8.0, color="#dc2626", fontweight="bold", clip_on=False)
            ax.text(w_rib_mm + 0.5 * w_ch_mm, 1.032, "Air Channel (c_air)", transform=trans, ha="center", va="bottom", fontsize=8.0, color="#0284c7", fontweight="bold", clip_on=False)
            ax.text(w_rib_mm + w_ch_mm + 0.5 * w_rib_mm, 1.032, "Rib", transform=trans, ha="center", va="bottom", fontsize=8.0, color="#dc2626", fontweight="bold", clip_on=False)
        ax.set_xlim(0.0, w_tot_mm)
        ax.set_ylim(y_lo, y_hi)

    fig, axes = plt.subplots(2, 2, figsize=(14.2, 8.6), dpi=180, facecolor="#ffffff")
    try:
        fig.suptitle(
            f"Air-Battery Cathode Mass Transport Field Contours ({topology}, E_cell = {plot_v:g} V)",
            fontsize=15.0,
            fontweight="bold",
            color="#0f172a",
            y=0.975,
        )
        fig.text(
            0.5,
            0.935,
            f"COMSOL Multiphysics  |  Porous GDL ({l_gdl_mm:.2f} mm) & Alkaline Electrolyte ({l_el_mm:.2f} mm)  |  Rib/Channel/Rib ({w_rib_mm:.1f}/{w_ch_mm:.1f}/{w_rib_mm:.1f} mm)",
            ha="center",
            fontsize=9.5,
            color="#475569",
        )
        ax1, ax2, ax3, ax4 = axes[0, 0], axes[0, 1], axes[1, 0], axes[1, 1]

        # Panel (a): Full-bleed GDL O2 Concentration + Flux Streamlines
        cf1 = _safe_tricontourf(ax1, tri_c, c_vals, "turbo", line_color="#0f172a", line_alpha=0.22)
        try:
            fx = LinearTriInterpolator(tri_nx, nx_vals)
            fy = LinearTriInterpolator(tri_ny, ny_vals)
            gx, gy = np.meshgrid(
                np.linspace(0.015, w_tot_mm - 0.015, 42),
                np.linspace(l_el_mm + 0.008, y_top_mm - 0.008, 20),
            )
            ug, vg = np.ma.masked_invalid(fx(gx, gy)), np.ma.masked_invalid(fy(gx, gy))
            if np.any(~ug.mask) and np.any(~vg.mask):
                ax1.streamplot(
                    gx,
                    gy,
                    np.nan_to_num(ug.filled(0.0)),
                    np.nan_to_num(vg.filled(0.0)),
                    color="#ffffff",
                    density=0.95,
                    linewidth=0.95,
                )
        except Exception:
            pass
        _add_rib_channel_markers(ax1, l_el_mm, y_top_mm, show_top_bars=True)
        ax1.set_title("Porous GDL: O2 Concentration & Flux Streamlines", fontsize=11.0, fontweight="bold", pad=22)
        ax1.set_xlabel("x [mm]")
        ax1.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf1, ax1, "c_O2 [mol/m^3]", float(np.min(c_vals)), float(np.max(c_vals)))

        # Panel (b): Full-bleed GDL O2 Diffusive Flux Magnitude |N_O2|
        cf2 = _safe_tricontourf(ax2, tri_nmag, nmag_mmol, "inferno", line_color="#ffffff", line_alpha=0.30)
        _add_rib_channel_markers(ax2, l_el_mm, y_top_mm, show_top_bars=True)
        ax2.set_title("Porous GDL: O2 Diffusive Flux Magnitude |N_O2|", fontsize=11.0, fontweight="bold", pad=22)
        ax2.set_xlabel("x [mm]")
        ax2.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf2, ax2, "|N_O2| [mmol/(m^2*s)]", float(np.min(nmag_mmol)), float(np.max(nmag_mmol)))

        # Panel (c): Full-bleed Electrolyte Potential & Current Streamlines
        cf3 = _safe_tricontourf(ax3, tri_phi, phil_vals, "turbo", line_color="#0f172a", line_alpha=0.22)
        try:
            ix = LinearTriInterpolator(tri_ilx, ilx_vals)
            iy = LinearTriInterpolator(tri_ily, ily_vals)
            gx2, gy2 = np.meshgrid(
                np.linspace(0.015, w_tot_mm - 0.015, 42),
                np.linspace(0.010, l_el_mm - 0.010, 22),
            )
            ug2, vg2 = np.ma.masked_invalid(ix(gx2, gy2)), np.ma.masked_invalid(iy(gx2, gy2))
            if np.any(~ug2.mask) and np.any(~vg2.mask):
                ax3.streamplot(
                    gx2,
                    gy2,
                    np.nan_to_num(ug2.filled(0.0)),
                    np.nan_to_num(vg2.filled(0.0)),
                    color="#ffffff",
                    density=0.95,
                    linewidth=0.95,
                )
        except Exception:
            pass
        _add_rib_channel_markers(ax3, 0.0, l_el_mm, show_top_bars=False)
        ax3.set_title("Electrolyte: Potential & Ionic Current Streamlines", fontsize=11.0, fontweight="bold", pad=10)
        ax3.set_xlabel("x [mm]")
        ax3.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf3, ax3, "phil [V]", float(np.min(phil_vals)), float(np.max(phil_vals)))

        # Panel (d): Full-bleed Electrolyte Current Density Magnitude |J|
        cf4 = _safe_tricontourf(ax4, tri_j, j_vals, "turbo", line_color="#0f172a", line_alpha=0.22)
        _add_rib_channel_markers(ax4, 0.0, l_el_mm, show_top_bars=False)
        ax4.set_title(f"Electrolyte: Current Density |J| ({j_unit})", fontsize=11.0, fontweight="bold", pad=10)
        ax4.set_xlabel("x [mm]")
        ax4.set_ylabel("y [mm]")
        _add_comsol_cbar(fig, cf4, ax4, f"|J| [{j_unit}]", float(np.min(j_vals)), float(np.max(j_vals)))

        fig.subplots_adjust(left=0.055, right=0.935, top=0.845, bottom=0.075, wspace=0.28, hspace=0.36)
        fig.savefig(out_png, dpi=180, facecolor="#ffffff")
    finally:
        plt.close(fig)


def analyze_air_cathode(
    backend: ComsolBackend,
    model_id: str,
    voltages: list[float] | None = None,
    study_tag: str = "std1",
    output_dir: str | None = None,
    export_dashboard: bool = True,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve (via native auxiliary sweep when voltages given) and evaluate O2 mass transport KPIs."""
    try:
        meta = backend.get_air_cathode_meta(model_id)
        tree = backend.get_model_tree(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")

    if meta is None:
        return err_response(
            f"Model '{model_id}' does not carry air-cathode metadata. "
            "Build it with air_cathode_build first."
        )

    validated_targets: dict[str, Path] = {}
    if output_dir is not None:
        base_out = Path(output_dir)
        file_specs = {
            "csv": (base_out / "air_cathode_polarization.csv", {".csv"}),
            "curve_png": (base_out / "air_cathode_polarization.png", {".png"}),
            "script": (base_out / "reproduce_air_cathode.py", {".py"}),
        }
        if export_dashboard:
            file_specs["dashboard_png"] = (base_out / "air_cathode_dashboard.png", {".png"})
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
            steps=AIR_CATHODE_STEPS,
            auxiliary_sweep={
                "param": meta["voltage_param"],
                "values": sweep_voltages,
                "unit": "V",
                "continuation": "last",
            },
        )
        if not solved.get("ok"):
            return err_response(
                solved.get("errors") or ["Air-cathode auxiliary sweep solve failed."],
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
            raw_v = (tree.get("params") or {}).get(meta["voltage_param"], "1.15 [V]")
            sweep_voltages = [_parse_first_float(raw_v, 1.15)]

    n_pts = len(sweep_voltages)
    roles = meta["roles"]
    spec = meta["spec"]
    edim = int(roles["electrode_dim"])
    c_air = float(spec["o2_inlet_conc_mol_m3"])
    j_lim_1d = (
        ELECTRONS_PER_O2
        * FARADAY_C_PER_MOL
        * float(spec["o2_diffusivity_m2_s"])
        * c_air
        / float(spec["gdl_thickness_m"])
    )

    prefetch_fn = getattr(backend, "prefetch_postprocess", None)
    if callable(prefetch_fn):
        eval_reqs: list[dict[str, Any]] = [{"expr": "phil", "unit": "V"}]
        integ_reqs: list[dict[str, Any]] = []
        if meta["dim"] == 1:
            integ_reqs.extend(
                [
                    {
                        "expr": "cd.iloc_er1",
                        "operation": "point",
                        "entity_dim": 0,
                        "unit": "A/m^2",
                        "selection_mode": "entities",
                        "entities": roles["cathode_entities"],
                    },
                    {
                        "expr": "c",
                        "operation": "point",
                        "entity_dim": 0,
                        "unit": "mol/m^3",
                        "selection_mode": "entities",
                        "entities": roles["cathode_entities"],
                    },
                    {
                        "expr": "tds.tflux_cx",
                        "operation": "point",
                        "entity_dim": 0,
                        "unit": "mol/(m^2*s)",
                        "selection_mode": "entities",
                        "entities": roles["air_inlet_entities"],
                    },
                ]
            )
        else:
            eval_reqs.append({"expr": "c", "unit": "mol/m^3"})
            integ_reqs.extend(
                [
                    {
                        "expr": "cd.itot",
                        "operation": "integral",
                        "entity_dim": edim,
                        "selection_mode": "entities",
                        "entities": roles["cathode_entities"],
                    },
                    {
                        "expr": "cd.itot",
                        "operation": "integral",
                        "entity_dim": edim,
                        "selection_mode": "entities",
                        "entities": roles["anode_entities"],
                    },
                    {
                        "expr": "c",
                        "operation": "average",
                        "entity_dim": edim,
                        "unit": "mol/m^3",
                        "selection_mode": "entities",
                        "entities": roles["cathode_entities"],
                    },
                    {
                        "expr": "tds.ntflux_c",
                        "operation": "integral",
                        "entity_dim": edim,
                        "selection_mode": "entities",
                        "entities": roles["air_inlet_entities"],
                    },
                ]
            )
        try:
            prefetch_fn(model_id, evaluations=eval_reqs, integrations=integ_reqs)
        except Exception:
            pass

    try:
        if meta["dim"] == 1:
            j_cat_series = [
                abs(v)
                for v in _extract_series(
                    _unwrap(
                        backend.field_integrate(
                            model_id,
                            "cd.iloc_er1",
                            operation="point",
                            entity_dim=0,
                            unit="A/m^2",
                            selection_mode="entities",
                            entities=roles["cathode_entities"],
                        ),
                        "field_integrate(j_cat)",
                    ),
                    n_pts,
                )
            ]
            c_cat_series = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "c",
                        operation="point",
                        entity_dim=0,
                        unit="mol/m^3",
                        selection_mode="entities",
                        entities=roles["cathode_entities"],
                    ),
                    "field_integrate(c_cat)",
                ),
                n_pts,
            )
            n_o2_series = [
                abs(v)
                for v in _extract_series(
                    _unwrap(
                        backend.field_integrate(
                            model_id,
                            "tds.tflux_cx",
                            operation="point",
                            entity_dim=0,
                            unit="mol/(m^2*s)",
                            selection_mode="entities",
                            entities=roles["air_inlet_entities"],
                        ),
                        "field_integrate(N_O2)",
                    ),
                    n_pts,
                )
            ]
            i_cat_series: list[float] | None = None
            i_ano_series: list[float] | None = None
            c_min_series: list[float] | None = None
        else:
            w_tot = float(meta["geometry"]["w_tot_m"])
            l_depth = float(meta["geometry"].get("l_depth_m", 1.0))
            active_area = w_tot if meta["dim"] == 2 else w_tot * l_depth
            i_cat_series = [
                abs(v)
                for v in _extract_series(
                    _unwrap(
                        backend.field_integrate(
                            model_id,
                            "cd.itot",
                            operation="integral",
                            entity_dim=edim,
                            selection_mode="entities",
                            entities=roles["cathode_entities"],
                        ),
                        "field_integrate(I_cat)",
                    ),
                    n_pts,
                )
            ]
            i_ano_series = [
                abs(v)
                for v in _extract_series(
                    _unwrap(
                        backend.field_integrate(
                            model_id,
                            "cd.itot",
                            operation="integral",
                            entity_dim=edim,
                            selection_mode="entities",
                            entities=roles["anode_entities"],
                        ),
                        "field_integrate(I_ano)",
                    ),
                    n_pts,
                )
            ]
            j_cat_series = [i_val / active_area for i_val in i_cat_series]
            c_cat_series = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "c",
                        operation="average",
                        entity_dim=edim,
                        unit="mol/m^3",
                        selection_mode="entities",
                        entities=roles["cathode_entities"],
                    ),
                    "field_integrate(c_cat_avg)",
                ),
                n_pts,
            )
            n_o2_series = [
                abs(v)
                for v in _extract_series(
                    _unwrap(
                        backend.field_integrate(
                            model_id,
                            "tds.ntflux_c",
                            operation="integral",
                            entity_dim=edim,
                            selection_mode="entities",
                            entities=roles["air_inlet_entities"],
                        ),
                        "field_integrate(O2_inlet_ntflux)",
                    ),
                    n_pts,
                )
            ]
            c_eval = _unwrap(
                backend.field_evaluate(model_id, "c", unit="mol/m^3", stats_only=True),
                "field_evaluate(c)",
            )
            c_frames = _extract_frame_stats(c_eval, n_pts)
            c_min_series = []
            for i, fs in enumerate(c_frames):
                raw_min = fs.get("min")
                c_min_series.append(float(raw_min) if raw_min is not None else c_cat_series[i])

        phil_eval = _unwrap(
            backend.field_evaluate(model_id, "phil", unit="V", stats_only=True),
            "field_evaluate(phil)",
        )
        phil_frames = _extract_frame_stats(phil_eval, n_pts)
    except Exception as exc:
        return err_response(f"Air-cathode post-processing failed: {exc}")

    rows: list[dict[str, Any]] = []
    mass_errors: list[float] = []
    charge_errors: list[float] = []
    c_abs_errors: list[float] = []
    j_rel_errors: list[float] = []

    for idx, v_cell in enumerate(sweep_voltages):
        j_m2 = j_cat_series[idx]
        j_cm2 = j_m2 * 1e-4
        power_w_cm2 = v_cell * j_cm2
        c_cat = c_cat_series[idx]
        o2_depletion_pct = max(0.0, min(100.0, (1.0 - c_cat / c_air) * 100.0))

        p_stat = phil_frames[idx]
        p_max, p_min = p_stat.get("max"), p_stat.get("min")
        dphi = float(p_max) - float(p_min) if (p_max is not None and p_min is not None) else 0.0

        n_o2_meas = n_o2_series[idx]
        if meta["dim"] == 1:
            n_faraday = j_m2 / (ELECTRONS_PER_O2 * FARADAY_C_PER_MOL)
        else:
            assert i_cat_series is not None
            n_faraday = i_cat_series[idx] / (ELECTRONS_PER_O2 * FARADAY_C_PER_MOL)
        mass_err = abs(n_o2_meas - n_faraday) / max(n_faraday, 1e-12)
        if n_faraday > 1e-9:
            mass_errors.append(mass_err)

        row: dict[str, Any] = {
            "solution_index": idx + 1,
            "cell_voltage_V": v_cell,
            "current_density_A_m2": j_m2,
            "current_density_A_cm2": j_cm2,
            "power_density_W_cm2": power_w_cm2,
            "limiting_current_1d_A_m2": j_lim_1d,
            "limiting_current_fraction": j_m2 / j_lim_1d,
            "c_o2_cathode_mol_m3": c_cat,
            "o2_depletion_pct": o2_depletion_pct,
            "ohmic_loss_V": dphi,
            "o2_faraday_flux": n_faraday,
            "o2_measured_flux": n_o2_meas,
            "o2_mass_balance_rel_error": mass_err,
        }

        if meta["dim"] == 1:
            ana = solve_air_cathode_1d_analytical(
                v_cell,
                temperature_K=float(spec["temperature_K"]),
                gdl_thickness_m=float(spec["gdl_thickness_m"]),
                electrolyte_thickness_m=float(spec["electrolyte_thickness_m"]),
                o2_diffusivity_m2_s=float(spec["o2_diffusivity_m2_s"]),
                o2_inlet_conc_mol_m3=c_air,
                electrolyte_conductivity_S_m=float(spec["electrolyte_conductivity_S_m"]),
                i0_cathode_A_m2=float(spec["i0_cathode_A_m2"]),
                i0_anode_A_m2=float(spec["i0_anode_A_m2"]),
                Eeq_cathode_V=float(spec["Eeq_cathode_V"]),
                Eeq_anode_V=float(spec["Eeq_anode_V"]),
                alpha_a=float(spec["alpha_a"]),
                alpha_c=float(spec["alpha_c"]),
                concentration_coupling=bool(spec["concentration_coupling"]),
            )
            c_err = abs(c_cat - ana["c_cat_mol_m3"])
            j_err = abs(j_m2 - ana["j_A_m2"]) / max(ana["j_A_m2"], 1e-12)
            c_abs_errors.append(c_err)
            if ana["j_A_m2"] > 1e-3:
                j_rel_errors.append(j_err)
            row["j_analytical_A_m2"] = ana["j_A_m2"]
            row["j_rel_error"] = j_err
            row["c_o2_analytical_mol_m3"] = ana["c_cat_mol_m3"]
            row["c_o2_abs_error_mol_m3"] = c_err
            row["concentration_overpotential_V"] = ana["eta_conc_V"]
        else:
            assert i_cat_series is not None and i_ano_series is not None and c_min_series is not None
            ic, ia = i_cat_series[idx], i_ano_series[idx]
            cb_err = abs(ic - ia) / max(ic, ia, 1e-12)
            charge_errors.append(cb_err)
            row["c_o2_min_mol_m3"] = c_min_series[idx]
            row["under_rib_min_pct"] = max(0.0, min(100.0, (c_min_series[idx] / c_air) * 100.0))
            row["charge_balance_rel_error"] = cb_err

        rows.append(row)

    monotonic = True
    if len(rows) >= 2:
        # Discharge: as E_cell decreases, j increases (or levels off at j_lim)
        paired = sorted(zip(sweep_voltages, j_cat_series, strict=True), reverse=True)
        for a, b in zip(paired[:-1], paired[1:], strict=True):
            if b[0] < a[0] and b[1] < a[1] * (1.0 - 1e-6):
                monotonic = False
                break

    max_mass_err = max(mass_errors) if mass_errors else None
    max_cb_err = max(charge_errors) if charge_errors else None
    max_c_err = max(c_abs_errors) if c_abs_errors else None
    max_j_err = max(j_rel_errors) if j_rel_errors else None
    peak_power = max(r["power_density_W_cm2"] for r in rows)

    passed = (
        monotonic
        and (max_mass_err is None or max_mass_err < 1e-2)
        and (max_cb_err is None or max_cb_err < 1e-2)
        and (max_c_err is None or max_c_err < 1e-2)
    )

    conservation = {
        "monotonic_discharge": monotonic,
        "limiting_current_1d_A_m2": j_lim_1d,
        "peak_power_density_W_cm2": peak_power,
        "max_o2_mass_balance_rel_error": max_mass_err,
        "max_charge_balance_rel_error": max_cb_err,
        "max_c_o2_abs_error_mol_m3": max_c_err,
        "max_j_analytical_rel_error": max_j_err,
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
        _plot_air_polarization(rows, str(meta["topology"]), j_lim_1d, curve_path)
        artifacts["polarization_png"] = {
            "path": str(curve_path),
            "sha256": file_sha256(curve_path),
        }

        if export_dashboard:
            dash_path = validated_targets["dashboard_png"]
            if callable(prefetch_fn):
                cloud_idx = _select_cloud_frame_index(rows)
                if meta["dim"] == 1:
                    dash_evals = [{"expr": "c", "unit": "mol/m^3", "solution_index": cloud_idx}]
                elif meta["dim"] == 3:
                    dash_evals = [
                        {"expr": "c", "unit": "mol/m^3", "solution_index": cloud_idx},
                        {
                            "expr": "sqrt(cd.Ilx^2+cd.Ily^2+cd.Ilz^2)",
                            "unit": "A/m^2",
                            "solution_index": cloud_idx,
                        },
                    ]
                else:
                    dash_evals = [
                        {"expr": "c", "unit": "mol/m^3", "solution_index": cloud_idx},
                        {"expr": "tds.tflux_cx", "unit": "mol/(m^2*s)", "solution_index": cloud_idx},
                        {"expr": "tds.tflux_cy", "unit": "mol/(m^2*s)", "solution_index": cloud_idx},
                        {
                            "expr": "sqrt(tds.tflux_cx^2+tds.tflux_cy^2)",
                            "unit": "mol/(m^2*s)",
                            "solution_index": cloud_idx,
                        },
                        {"expr": "phil", "unit": "V", "solution_index": cloud_idx},
                        {
                            "expr": "sqrt(cd.Ilx^2+cd.Ily^2)",
                            "unit": "A/m^2",
                            "solution_index": cloud_idx,
                        },
                        {"expr": "cd.Ilx", "unit": "A/m^2", "solution_index": cloud_idx},
                        {"expr": "cd.Ily", "unit": "A/m^2", "solution_index": cloud_idx},
                    ]
                try:
                    prefetch_fn(model_id, evaluations=dash_evals, integrations=[])
                except Exception:
                    pass
            with TemporaryDirectory(dir=out_dir) as tmp_sub:
                _render_air_dashboard(
                    backend, model_id, meta, rows, j_lim_1d, dash_path, Path(tmp_sub)
                )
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
            "concentration_coupling": bool(spec["concentration_coupling"]),
            "voltages_V": sweep_voltages,
            "points": rows,
            "conservation_checks": conservation,
            "artifacts": artifacts,
            "model_fingerprint": model_tree_fingerprint(backend.get_model_tree(model_id)),
        }
    )
