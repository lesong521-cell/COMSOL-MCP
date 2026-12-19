"""Parametric COMSOL 6.4 electrostatic force & MEMS pull-in builders, analytical checks, and plots."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from pydantic import ValidationError

from comsol_mcp.backends.postprocess import file_sha256, model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import ElectrostaticForceSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

EPS0_F_M = 8.854187817e-12

SUPPORTED_ES_TOPOLOGIES: tuple[str, ...] = (
    "es_parallel_plate_3d",
    "es_cantilever_3d",
    "es_pull_in_2d",
)


def _unwrap(resp: dict[str, Any], action: str) -> dict[str, Any]:
    if not resp.get("ok"):
        raise RuntimeError(f"{action} failed: {'; '.join(resp.get('errors') or ['unknown error'])}")
    return dict(resp.get("data") or {})


def _extract_series(integ_data: dict[str, Any], expected_len: int) -> list[float]:
    values = integ_data.get("values")
    if isinstance(values, list) and len(values) == expected_len:
        return [float(v) for v in values]
    val = float(integ_data.get("value", 0.0))
    return [val for _ in range(expected_len)]


def solve_parallel_plate_analytical(
    voltage_V: float,
    area_m2: float,
    gap_m: float,
    *,
    eps_r: float = 1.0,
) -> dict[str, float]:
    """Exact 1D parallel-plate capacitor electrostatics and downward force on top plate."""
    eps = EPS0_F_M * float(eps_r)
    v = float(voltage_V)
    a = float(area_m2)
    g = float(gap_m)
    cap_F = eps * a / g
    energy_J = 0.5 * cap_F * (v**2)
    efield_V_m = abs(v) / g
    fz_N = -0.5 * eps * a * (v**2) / (g**2)
    return {
        "capacitance_F": cap_F,
        "energy_J": energy_J,
        "efield_V_m": efield_V_m,
        "force_z_N": fz_N,
        "force_density_Pa": fz_N / a,
    }


def solve_cantilever_eb_analytical(
    voltage_V: float,
    length_m: float,
    width_m: float,
    thickness_m: float,
    gap_m: float,
    *,
    youngs_modulus_Pa: float = 153.0e9,
    poissons_ratio: float = 0.23,
    eps_r: float = 1.0,
    include_gap_closure: bool = True,
) -> dict[str, float]:
    """Euler-Bernoulli plate-modulus cantilever deflection under electrostatic pressure."""
    e_eff = youngs_modulus_Pa / (1.0 - poissons_ratio**2)
    eps = EPS0_F_M * float(eps_r)
    L = float(length_m)
    t = float(thickness_m)
    g = float(gap_m)
    v = float(voltage_V)
    # Uniform load q = 0.5 * eps * V^2 / g_eff^2 -> w_tip = q * L^4 / (8 * D_bar), D_bar = E_eff * t^3 / 12
    d_bar = e_eff * (t**3) / 12.0
    v_pi_est = math.sqrt((18.0 / 5.0) * d_bar * (g**3) / (eps * (L**4)))
    if not include_gap_closure:
        q = 0.5 * eps * (v**2) / (g**2)
        w_tip = q * (L**4) / (8.0 * d_bar)
    else:
        # 1D distributed-gap Gauss-Legendre integration with fixed-point iteration
        xi = np.array([0.04691008, 0.23076534, 0.5, 0.76923466, 0.95308992])
        wt = np.array([0.11846344, 0.23931434, 0.28444444, 0.23931434, 0.11846344])
        # Green's function for tip deflection from unit point force at s = xi * L
        # G_tip(xi) = (L^3 / (6*d_bar)) * xi^2 * (3 - xi)
        w_tip = 0.0
        for _ in range(40):
            # Cantilever deflection shape phi(xi) = (1/3)*(6*xi^2 - 4*xi^3 + xi^4)
            phi = (1.0 / 3.0) * (6.0 * xi**2 - 4.0 * xi**3 + xi**4)
            local_gap = np.maximum(g - w_tip * phi, 0.05 * g)
            q_xi = 0.5 * eps * (v**2) / (local_gap**2)
            g_tip = (L**4 / (6.0 * d_bar)) * (xi**2) * (3.0 - xi)
            w_new = float(np.sum(wt * q_xi * g_tip))
            w_tip = 0.5 * w_tip + 0.5 * min(w_new, 0.6 * g)
    sigma_max = 6.0 * (0.5 * eps * (v**2) / max(g - 0.5 * w_tip, 0.1 * g) ** 2) * (L**2) / (2.0 * t**2)
    cap_half = eps * float(width_m) * 0.5 * L / max(g - 0.35 * w_tip, 0.1 * g)
    energy_half = 0.5 * cap_half * (v**2)
    return {
        "tip_deflection_m": -w_tip,
        "tip_deflection_um": -w_tip * 1e6,
        "mises_peak_Pa": sigma_max,
        "capacitance_half_F": cap_half,
        "energy_half_J": energy_half,
        "pull_in_voltage_est_V": v_pi_est,
    }


def solve_pull_in_fixed_beam_analytical(
    half_length_m: float,
    thickness_m: float,
    electrode_half_length_m: float,
    gap_m: float,
    *,
    vrel: float = -0.30,
    youngs_modulus_Pa: float = 160.0e9,
    poissons_ratio: float = 0.22,
    eps_r: float = 1.0,
) -> dict[str, float]:
    """Lumped spring-capacitor estimate for a doubly-clamped 2D MEMS resonator pull-in branch."""
    eps = EPS0_F_M * float(eps_r)
    L_full = 2.0 * float(half_length_m)
    l_e_full = 2.0 * float(electrode_half_length_m)
    g = float(gap_m)
    t = float(thickness_m)
    e_eff = youngs_modulus_Pa / (1.0 - poissons_ratio**2)
    # Effective bending stiffness per unit out-of-plane width (N/m / m) for center load
    i_bar = (t**3) / 12.0
    # Correction factor (~0.88) for partial central electrode covering l_e / L
    c_load = 1.0 - 0.45 * (l_e_full / L_full) ** 2
    k_eff = (192.0 * e_eff * i_bar / (L_full**3)) / max(c_load, 0.4)
    # Lumped fold bifurcation: V^2 = 2 * k_eff * g^3 * |vrel| * (1 - |vrel|)^2 / (eps * l_e_full)
    # Exact pull-in peak occurs at vrel = -1/3 (~ -0.333, or ~ -0.37 for flexible clamped beam)
    r = min(max(abs(float(vrel)), 1e-4), 0.90)
    v_dc = math.sqrt(2.0 * k_eff * (g**3) * r * ((1.0 - r) ** 2) / (eps * l_e_full))
    v_pi = math.sqrt((8.0 / 27.0) * k_eff * (g**3) / (eps * l_e_full))
    c_per_m = eps * l_e_full / max(g * (1.0 - r), 0.05 * g)
    return {
        "voltage_V": v_dc,
        "pull_in_voltage_V": v_pi,
        "capacitance_F_m": c_per_m,
        "energy_J_m": 0.5 * c_per_m * (v_dc**2),
        "force_y_N_m": -0.5 * eps * l_e_full * (v_dc**2) / (max(g * (1.0 - r), 0.05 * g) ** 2),
        "mid_disp_m": -r * g,
    }


def estimate_electrostatic_force_response(
    meta: dict[str, Any],
    *,
    sweep_value: float,
) -> dict[str, Any]:
    """Analytical estimate used by MockBackend and cross-check summaries."""
    spec = ElectrostaticForceSpec.model_validate(dict(meta.get("spec") or {}))
    topo = str(meta.get("topology", "es_parallel_plate_3d"))
    if topo == "es_parallel_plate_3d":
        area = spec.plate_length_m * spec.plate_width_m
        an = solve_parallel_plate_analytical(
            sweep_value,
            area,
            spec.air_gap_m,
            eps_r=spec.dielectric_relative_permittivity,
        )
        e_mod = spec.youngs_modulus_Pa or 169.0e9
        w_plate = an["force_z_N"] * spec.plate_thickness_m / (e_mod * area)
        return {
            "topology": topo,
            "voltage_V": float(sweep_value),
            "efield_V_m": an["efield_V_m"],
            "peak_disp_m": float(w_plate),
            "mises_Pa": abs(an["force_density_Pa"]),
            "force_N": an["force_z_N"],
            "capacitance_F": an["capacitance_F"],
            "energy_J": an["energy_J"],
        }
    if topo == "es_cantilever_3d":
        e_mod = spec.youngs_modulus_Pa or 153.0e9
        nu = spec.poissons_ratio or 0.23
        an = solve_cantilever_eb_analytical(
            sweep_value,
            spec.beam_length_m,
            spec.beam_width_m,
            spec.beam_thickness_m,
            spec.cantilever_gap_m,
            youngs_modulus_Pa=e_mod,
            poissons_ratio=nu,
            eps_r=spec.dielectric_relative_permittivity,
            include_gap_closure=spec.include_moving_mesh,
        )
        area_half = spec.beam_length_m * 0.5 * spec.beam_width_m
        fz_est = -0.5 * EPS0_F_M * spec.dielectric_relative_permittivity * area_half * (
            sweep_value**2
        ) / (max(spec.cantilever_gap_m + 0.35 * an["tip_deflection_m"], 0.2 * spec.cantilever_gap_m) ** 2)
        return {
            "topology": topo,
            "voltage_V": float(sweep_value),
            "efield_V_m": abs(sweep_value) / spec.cantilever_gap_m,
            "peak_disp_m": an["tip_deflection_m"],
            "mises_Pa": an["mises_peak_Pa"],
            "force_N": fz_est,
            "capacitance_F": an["capacitance_half_F"],
            "energy_J": an["energy_half_J"],
        }
    # es_pull_in_2d
    e_mod = spec.youngs_modulus_Pa or 160.0e9
    nu = spec.poissons_ratio or 0.22
    if spec.pull_in_mode == "displacement_controlled":
        an2 = solve_pull_in_fixed_beam_analytical(
            spec.resonator_half_length_m,
            spec.resonator_thickness_m,
            spec.electrode_half_length_m,
            spec.resonator_gap_m,
            vrel=sweep_value,
            youngs_modulus_Pa=e_mod,
            poissons_ratio=nu,
            eps_r=spec.dielectric_relative_permittivity,
        )
        return {
            "topology": topo,
            "voltage_V": an2["voltage_V"],
            "efield_V_m": an2["voltage_V"] / max(spec.resonator_gap_m * (1.0 - abs(sweep_value)), 1e-9),
            "peak_disp_m": an2["mid_disp_m"],
            "mises_Pa": 2.5e7 * abs(sweep_value),
            "force_N": an2["force_y_N_m"],
            "capacitance_F": an2["capacitance_F_m"],
            "energy_J": an2["energy_J_m"],
        }
    # voltage_sweep pre-pull-in branch
    an_ref = solve_pull_in_fixed_beam_analytical(
        spec.resonator_half_length_m,
        spec.resonator_thickness_m,
        spec.electrode_half_length_m,
        spec.resonator_gap_m,
        vrel=-0.333,
        youngs_modulus_Pa=e_mod,
        poissons_ratio=nu,
        eps_r=spec.dielectric_relative_permittivity,
    )
    ratio = min(abs(sweep_value) / max(an_ref["pull_in_voltage_V"], 1.0), 0.99)
    r_est = 0.33 * (ratio**2) * (0.65 + 0.35 * ratio)
    an2 = solve_pull_in_fixed_beam_analytical(
        spec.resonator_half_length_m,
        spec.resonator_thickness_m,
        spec.electrode_half_length_m,
        spec.resonator_gap_m,
        vrel=-r_est,
        youngs_modulus_Pa=e_mod,
        poissons_ratio=nu,
        eps_r=spec.dielectric_relative_permittivity,
    )
    return {
        "topology": topo,
        "voltage_V": float(sweep_value),
        "efield_V_m": abs(sweep_value) / max(spec.resonator_gap_m * (1.0 - r_est), 1e-9),
        "peak_disp_m": -r_est * spec.resonator_gap_m,
        "mises_Pa": 2.5e7 * r_est,
        "force_N": an2["force_y_N_m"],
        "capacitance_F": an2["capacitance_F_m"],
        "energy_J": an2["energy_J_m"],
    }


def _inspect_position_faces(
    backend: ComsolBackend,
    model_id: str,
    position: str,
    *,
    allow_subset: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    resp = _unwrap(
        backend.boundary_inspect(
            model_id,
            position=position,
            allow_subset=allow_subset,
        ),
        f"boundary_inspect({position})",
    )
    return list(resp["boundaries"]), str(resp["inspection_id"])


def _build_es_parallel_plate_3d(
    backend: ComsolBackend, name: str, spec: ElectrostaticForceSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        lp, wp, tp, gap = (
            spec.plate_length_m,
            spec.plate_width_m,
            spec.plate_thickness_m,
            spec.air_gap_m,
        )
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "L_plate": f"{lp:g} [m]",
                    "W_plate": f"{wp:g} [m]",
                    "t_plate": f"{tp:g} [m]",
                    "g_air": f"{gap:g} [m]",
                    "eps_r": f"{spec.dielectric_relative_permittivity:g}",
                    "V_app": f"{spec.voltage_V:g} [V]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk_gap",
                {"size": ["L_plate", "W_plate", "g_air"], "pos": ["0", "0", "0"]},
            ),
            "geom_add_primitive(blk_gap)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk_plate",
                {"size": ["L_plate", "W_plate", "t_plate"], "pos": ["0", "0", "g_air"]},
            ),
            "geom_add_primitive(blk_plate)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        air_doms = [int(d["id"]) for d in doms if float(d["centroid"][2]) < gap]
        plate_doms = [int(d["id"]) for d in doms if float(d["centroid"][2]) >= gap]
        if not air_doms or not plate_doms:
            raise RuntimeError("Failed to classify air gap and top plate domains.")

        all_insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect(all)")
        insp_id = str(all_insp["inspection_id"])
        all_bnds = list(all_insp["boundaries"])
        z_bot = [int(b["id"]) for b in all_bnds if "z_min" in b.get("labels", [])]
        z_top = [int(b["id"]) for b in all_bnds if "z_max" in b.get("labels", [])]
        z_mid = [
            int(b["id"])
            for b in all_bnds
            if abs(float(b["bbox"][4]) - gap) < 1e-9 and abs(float(b["bbox"][5]) - gap) < 1e-9
        ]
        air_sides = [
            int(b["id"])
            for b in all_bnds
            if b["id"] not in z_bot
            and b["id"] not in z_top
            and b["id"] not in z_mid
            and float(b["bbox"][5]) <= gap + 1e-9
        ]

        _unwrap(
            backend.material_define(
                model_id,
                "mat_gap",
                "Dielectric Gap",
                {"relativepermittivity": "eps_r"},
                selection_mode="entities",
                entities=air_doms,
            ),
            "material_define(mat_gap)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_plate",
                "Silicon Plate",
                {
                    "relativepermittivity": "1",
                    "youngsmodulus": f"{spec.youngs_modulus_Pa or 169.0e9:g} [Pa]",
                    "poissonsratio": f"{spec.poissons_ratio or 0.28:g}",
                    "density": f"{spec.density_kg_m3 or 2329.0:g} [kg/m^3]",
                },
                selection_mode="entities",
                entities=plate_doms,
            ),
            "material_define(mat_plate)",
        )

        _unwrap(backend.physics_add(model_id, "es", "Electrostatics"), "physics_add(es)")
        if abs(spec.dielectric_relative_permittivity - 1.0) > 1e-6:
            # COMSOL 6.4 Electrostatics defaults to FreeSpace (eps_r=1), ignoring material permittivity.
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "ccns_gap",
                    "ChargeConservationSolid",
                    3,
                    {"epsilonr_mat": "userdef", "epsilonr": "eps_r"},
                    selection_mode="entities",
                    entities=air_doms,
                ),
                "boundary_add(ccns_gap)",
            )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "gnd1",
                "Ground",
                2,
                {},
                selection_mode="entities",
                entities=z_bot,
                inspection_id=insp_id,
            ),
            "boundary_add(gnd1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "term1",
                "DomainTerminal",
                3,
                {"TerminalName": "1", "TerminalType": "Voltage", "V0": "V_app"},
                selection_mode="entities",
                entities=plate_doms,
            ),
            "boundary_add(term1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "fc1",
                "ForceCalculation",
                3,
                {"ForceName": "plate"},
                selection_mode="entities",
                entities=plate_doms,
            ),
            "boundary_add(fc1)",
        )

        _unwrap(
            backend.physics_add(
                model_id,
                "solid",
                "SolidMechanics",
                selection_mode="entities",
                entities=plate_doms,
            ),
            "physics_add(solid)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "fix1",
                "Fixed",
                2,
                {},
                selection_mode="entities",
                entities=z_top,
                inspection_id=insp_id,
            ),
            "boundary_add(fix1)",
        )

        mp_opts: dict[str, Any] = {"solid_tag": "solid", "es_tag": "es"}
        if spec.include_moving_mesh:
            mp_opts["deforming_domains"] = air_doms
            mp_opts["mesh_symmetry_boundaries"] = air_sides
            mp_opts["smoothing_type"] = "hyperelastic"
        _unwrap(
            backend.multiphysics_add(model_id, "eme1", "ElectromechanicalForces", options=mp_opts),
            "multiphysics_add(eme1)",
        )

        hmax = max(min(lp, wp) / 10.0, 1e-6)
        _unwrap(
            backend.mesh_build(
                model_id,
                hmax=f"{hmax:g} [m]",
                method="swept",
                source_faces=z_top,
                sweep_layers=spec.sweep_layers,
            ),
            "mesh_build(swept)",
        )
        return model_id, {
            "topology": "es_parallel_plate_3d",
            "dim": 3,
            "sweep_param": "V_app",
            "sweep_unit": "V",
            "default_sweep_value": spec.voltage_V,
            "force_var": "es.Forcez_plate",
            "spec": spec.model_dump(),
            "geometry": {
                "plate_area_m2": lp * wp,
                "air_gap_m": gap,
                "air_volume_m3": lp * wp * gap,
                "eps_r": spec.dielectric_relative_permittivity,
            },
            "roles": {
                "air_domains": air_doms,
                "solid_domains": plate_doms,
                "ground_boundaries": z_bot,
                "interface_boundaries": z_mid,
                "top_fixed_boundaries": z_top,
                "air_side_boundaries": air_sides,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_es_cantilever_3d(
    backend: ComsolBackend, name: str, spec: ElectrostaticForceSpec
) -> tuple[str, dict[str, Any]]:
    L = spec.beam_length_m
    W_half = 0.5 * spec.beam_width_m
    t = spec.beam_thickness_m
    g = spec.cantilever_gap_m
    pad_x = spec.air_pad_x_m
    pad_y = spec.air_pad_y_m
    H_air = spec.air_height_m
    e_mod = spec.youngs_modulus_Pa or 153.0e9
    nu = spec.poissons_ratio or 0.23
    rho = spec.density_kg_m3 or 2330.0

    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "L_beam": f"{L:g} [m]",
                    "W_half": f"{W_half:g} [m]",
                    "t_beam": f"{t:g} [m]",
                    "g_air": f"{g:g} [m]",
                    "pad_x": f"{pad_x:g} [m]",
                    "pad_y": f"{pad_y:g} [m]",
                    "H_air": f"{H_air:g} [m]",
                    "V0": f"{spec.voltage_V:g} [V]",
                },
            ),
            "param_set",
        )
        # Official half-symmetry domain partition matching electrostatically_actuated_cantilever.mph
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Block", "blk_beam", {"size": ["L_beam", "W_half", "t_beam"], "pos": ["0", "0", "g_air"]}
            ),
            "geom(blk_beam)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk_air_total",
                {"size": ["L_beam+pad_x", "W_half+pad_y", "H_air"], "pos": ["0", "0", "0"]},
            ),
            "geom(blk_air_total)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk_air_tip",
                {"size": ["pad_x", "W_half+pad_y", "H_air"], "pos": ["L_beam", "0", "0"]},
            ),
            "geom(blk_air_tip)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk_air_col",
                {"size": ["L_beam", "W_half", "H_air"], "pos": ["0", "0", "0"]},
            ),
            "geom(blk_air_col)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        beam_doms = [
            int(d["id"])
            for d in doms
            if float(d["bbox"][0]) >= -1e-9
            and float(d["bbox"][1]) <= L + 1e-9
            and float(d["bbox"][3]) <= W_half + 1e-9
            and float(d["bbox"][4]) >= g - 1e-9
            and float(d["bbox"][5]) <= g + t + 1e-9
        ]
        air_doms = [int(d["id"]) for d in doms if int(d["id"]) not in set(beam_doms)]
        if len(beam_doms) != 1 or not air_doms:
            raise RuntimeError(f"Expected 1 beam domain + air domains, got beam={beam_doms}, air={air_doms}")

        all_insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect(all)")
        insp_id = str(all_insp["inspection_id"])
        all_bnds = list(all_insp["boundaries"])
        beam_root = [
            int(b["id"])
            for b in all_bnds
            if abs(float(b["bbox"][0])) < 1e-9
            and abs(float(b["bbox"][1])) < 1e-9
            and float(b["bbox"][4]) >= g - 1e-9
            and float(b["bbox"][5]) <= g + t + 1e-9
            and float(b["bbox"][3]) <= W_half + 1e-9
        ]
        beam_sym = [
            int(b["id"])
            for b in all_bnds
            if abs(float(b["bbox"][2])) < 1e-9
            and abs(float(b["bbox"][3])) < 1e-9
            and float(b["bbox"][4]) >= g - 1e-9
            and float(b["bbox"][5]) <= g + t + 1e-9
            and float(b["bbox"][1]) <= L + 1e-9
        ]
        ground_faces = [int(b["id"]) for b in all_bnds if "z_min" in b.get("labels", [])]
        air_sym = [
            int(b["id"])
            for b in all_bnds
            if abs(float(b["bbox"][2])) < 1e-9
            and abs(float(b["bbox"][3])) < 1e-9
            and int(b["id"]) not in set(beam_sym)
        ]

        _unwrap(
            backend.material_define(
                model_id,
                "mat_air",
                "Air",
                {"relativepermittivity": f"{spec.dielectric_relative_permittivity:g}"},
                selection_mode="entities",
                entities=air_doms,
            ),
            "material_define(mat_air)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_beam",
                "Polysilicon Beam",
                {
                    "relativepermittivity": "1",
                    "youngsmodulus": f"{e_mod:g} [Pa]",
                    "poissonsratio": f"{nu:g}",
                    "density": f"{rho:g} [kg/m^3]",
                },
                selection_mode="entities",
                entities=beam_doms,
            ),
            "material_define(mat_beam)",
        )

        _unwrap(backend.physics_add(model_id, "es", "Electrostatics"), "physics_add(es)")
        if abs(spec.dielectric_relative_permittivity - 1.0) > 1e-6:
            # COMSOL 6.4 Electrostatics defaults to FreeSpace (eps_r=1), ignoring material permittivity.
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "ccns_gap",
                    "ChargeConservationSolid",
                    3,
                    {"epsilonr_mat": "userdef", "epsilonr": f"{spec.dielectric_relative_permittivity:g}"},
                    selection_mode="entities",
                    entities=air_doms,
                ),
                "boundary_add(ccns_gap)",
            )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "gnd1",
                "Ground",
                2,
                {},
                selection_mode="entities",
                entities=ground_faces,
                inspection_id=insp_id,
            ),
            "boundary_add(gnd1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "term1",
                "DomainTerminal",
                3,
                {"TerminalName": "1", "TerminalType": "Voltage", "V0": "V0"},
                selection_mode="entities",
                entities=beam_doms,
            ),
            "boundary_add(term1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "fc1",
                "ForceCalculation",
                3,
                {"ForceName": "cantilever"},
                selection_mode="entities",
                entities=beam_doms,
            ),
            "boundary_add(fc1)",
        )

        _unwrap(
            backend.physics_add(
                model_id,
                "solid",
                "SolidMechanics",
                selection_mode="entities",
                entities=beam_doms,
            ),
            "physics_add(solid)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "fix1",
                "Fixed",
                2,
                {},
                selection_mode="entities",
                entities=beam_root,
                inspection_id=insp_id,
            ),
            "boundary_add(fix1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "sym1",
                "SymmetrySolid",
                2,
                {},
                selection_mode="entities",
                entities=beam_sym,
                inspection_id=insp_id,
            ),
            "boundary_add(sym1)",
        )

        mp_opts: dict[str, Any] = {"solid_tag": "solid", "es_tag": "es"}
        if spec.include_moving_mesh:
            mp_opts["deforming_domains"] = air_doms
            mp_opts["mesh_symmetry_boundaries"] = air_sym
            mp_opts["smoothing_type"] = "hyperelastic"
        _unwrap(
            backend.multiphysics_add(model_id, "eme1", "ElectromechanicalForces", options=mp_opts),
            "multiphysics_add(eme1)",
        )

        gap_doms = [
            int(d["id"])
            for d in doms
            if int(d["id"]) in set(air_doms)
            and float(d["bbox"][5]) <= g + 1e-9
            and float(d["bbox"][1]) <= L + 1e-9
            and float(d["bbox"][3]) <= W_half + 1e-9
        ]
        preset_h = {"coarse": 28e-6, "normal": 22e-6, "fine": 16e-6, "finer": 12e-6}[spec.mesh_preset]
        beam_h = {"coarse": 12e-6, "normal": 8e-6, "fine": 6e-6, "finer": 4.5e-6}[spec.mesh_preset]
        _unwrap(
            backend.mesh_build(
                model_id,
                preset=spec.mesh_preset,
                hmax=f"{preset_h:g} [m]",
                local_refinements=[
                    {
                        "tag": "loc_beam",
                        "hmax": f"{beam_h:g} [m]",
                        "entities": sorted(set(beam_doms) | set(gap_doms)),
                    }
                ],
            ),
            "mesh_build(free)",
        )
        return model_id, {
            "topology": "es_cantilever_3d",
            "dim": 3,
            "sweep_param": "V0",
            "sweep_unit": "V",
            "default_sweep_value": spec.voltage_V,
            "force_var": "es.Forcez_cantilever",
            "spec": spec.model_dump(),
            "geometry": {
                "beam_length_m": L,
                "beam_width_half_m": W_half,
                "beam_thickness_m": t,
                "cantilever_gap_m": g,
                "plate_area_m2": L * W_half,
                "air_volume_m3": L * W_half * g,
            },
            "roles": {
                "beam_domains": beam_doms,
                "solid_domains": beam_doms,
                "air_domains": air_doms,
                "gap_domains": gap_doms,
                "beam_root_boundaries": beam_root,
                "beam_sym_boundaries": beam_sym,
                "ground_boundaries": ground_faces,
                "air_sym_boundaries": air_sym,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_es_pull_in_2d(
    backend: ComsolBackend, name: str, spec: ElectrostaticForceSpec
) -> tuple[str, dict[str, Any]]:
    l_b = spec.resonator_half_length_m
    t_b = spec.resonator_thickness_m
    l_e = spec.electrode_half_length_m
    gap = spec.resonator_gap_m
    e_mod = spec.youngs_modulus_Pa or 160.0e9
    nu = spec.poissons_ratio or 0.22
    rho = spec.density_kg_m3 or 2320.0

    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        params: dict[str, str] = {
            "l_b": f"{l_b:g} [m]",
            "t_b": f"{t_b:g} [m]",
            "l_e": f"{l_e:g} [m]",
            "gap": f"{gap:g} [m]",
        }
        if spec.pull_in_mode == "displacement_controlled":
            params["vrel"] = "-0.30"
        else:
            params["Vdc"] = f"{spec.voltage_V:g} [V]"
        _unwrap(backend.param_set(model_id, params), "param_set")

        # Clean half-symmetry x in [0, l_b] matching biased_resonator_2d_pull_in.mph
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_gap_in", {"size": ["l_e", "gap"], "pos": ["0", "0"]}
            ),
            "geom(r_gap_in)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_gap_out", {"size": ["l_b-l_e", "gap"], "pos": ["l_e", "0"]}
            ),
            "geom(r_gap_out)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_beam_in", {"size": ["l_e", "t_b"], "pos": ["0", "gap"]}
            ),
            "geom(r_beam_in)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_beam_out", {"size": ["l_b-l_e", "t_b"], "pos": ["l_e", "gap"]}
            ),
            "geom(r_beam_out)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        air_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) < gap]
        beam_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) >= gap]
        if len(air_doms) != 2 or len(beam_doms) != 2:
            raise RuntimeError(f"Expected 2 air + 2 beam domains, got air={air_doms}, beam={beam_doms}")

        all_insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect(all)")
        insp_id = str(all_insp["inspection_id"])
        all_bnds = list(all_insp["boundaries"])
        beam_fixed = [
            int(b["id"])
            for b in all_bnds
            if "x_max" in b.get("labels", []) and float(b["centroid"][1]) >= gap
        ]
        beam_sym = [
            int(b["id"])
            for b in all_bnds
            if "x_min" in b.get("labels", []) and float(b["centroid"][1]) >= gap
        ]
        air_sym = [
            int(b["id"])
            for b in all_bnds
            if "x_min" in b.get("labels", []) and float(b["centroid"][1]) < gap
        ]
        electrode_edges = [
            int(b["id"])
            for b in all_bnds
            if "y_min" in b.get("labels", []) and float(b["centroid"][0]) <= l_e + 1e-9
        ]

        _unwrap(
            backend.material_define(
                model_id,
                "mat_air",
                "Air",
                {"relativepermittivity": f"{spec.dielectric_relative_permittivity:g}"},
                selection_mode="entities",
                entities=air_doms,
            ),
            "material_define(mat_air)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_poly",
                "Polysilicon",
                {
                    "relativepermittivity": "1",
                    "youngsmodulus": f"{e_mod:g} [Pa]",
                    "poissonsratio": f"{nu:g}",
                    "density": f"{rho:g} [kg/m^3]",
                },
                selection_mode="entities",
                entities=beam_doms,
            ),
            "material_define(mat_poly)",
        )

        _unwrap(backend.physics_add(model_id, "es", "Electrostatics"), "physics_add(es)")
        if abs(spec.dielectric_relative_permittivity - 1.0) > 1e-6:
            # COMSOL 6.4 Electrostatics defaults to FreeSpace (eps_r=1), ignoring material permittivity.
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "ccns_gap",
                    "ChargeConservationSolid",
                    2,
                    {"epsilonr_mat": "userdef", "epsilonr": f"{spec.dielectric_relative_permittivity:g}"},
                    selection_mode="entities",
                    entities=air_doms,
                ),
                "boundary_add(ccns_gap)",
            )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "term1",
                "DomainTerminal",
                2,
                {"TerminalName": "1", "TerminalType": "Voltage", "V0": "0"},
                selection_mode="entities",
                entities=beam_doms,
            ),
            "boundary_add(term1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "fc1",
                "ForceCalculation",
                2,
                {"ForceName": "beam"},
                selection_mode="entities",
                entities=beam_doms,
            ),
            "boundary_add(fc1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "es",
                "pot1",
                "ElectricPotential",
                1,
                {"V0": "Vdc"},
                selection_mode="entities",
                entities=electrode_edges,
                inspection_id=insp_id,
            ),
            "boundary_add(pot1)",
        )

        if spec.pull_in_mode == "displacement_controlled":
            # Evaluate average vertical displacement on the x=0 beam symmetry edge, which
            # belongs exclusively to the solid beam domain (never air, avoiding undefined `v`).
            _unwrap(
                backend.multiphysics_add(
                    model_id,
                    "ave_mid",
                    "ComponentCoupling",
                    options={"kind": "Average", "entity_dim": 1, "entities": beam_sym},
                ),
                "multiphysics_add(ave_mid)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "ge1",
                    "GlobalEquations",
                    -1,
                    {
                        "name": ["Vdc"],
                        "equation": ["vrel-ave_mid(v)/gap"],
                        "initialValueU": ["35"],
                        "DependentVariableQuantity": ["electricpotential"],
                        "SourceTermQuantity": ["dimensionless"],
                    },
                    selection_mode="all",
                ),
                "boundary_add(ge1)",
            )

        _unwrap(
            backend.physics_add(
                model_id,
                "solid",
                "SolidMechanics",
                selection_mode="entities",
                entities=beam_doms,
            ),
            "physics_add(solid)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "fix1",
                "Fixed",
                1,
                {},
                selection_mode="entities",
                entities=beam_fixed,
                inspection_id=insp_id,
            ),
            "boundary_add(fix1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "sym1",
                "SymmetrySolid",
                1,
                {},
                selection_mode="entities",
                entities=beam_sym,
                inspection_id=insp_id,
            ),
            "boundary_add(sym1)",
        )

        mp_opts: dict[str, Any] = {"solid_tag": "solid", "es_tag": "es"}
        if spec.include_moving_mesh:
            mp_opts["deforming_domains"] = air_doms
            mp_opts["mesh_symmetry_boundaries"] = air_sym
            mp_opts["smoothing_type"] = "hyperelastic"
        _unwrap(
            backend.multiphysics_add(model_id, "eme1", "ElectromechanicalForces", options=mp_opts),
            "multiphysics_add(eme1)",
        )

        hmax = {"coarse": 1.2e-6, "normal": 0.7e-6, "fine": 0.45e-6, "finer": 0.3e-6}[spec.mesh_preset]
        _unwrap(
            backend.mesh_build(model_id, hmax=f"{hmax:g} [m]", method="mapped"),
            "mesh_build(mapped)",
        )
        return model_id, {
            "topology": "es_pull_in_2d",
            "dim": 2,
            "sweep_param": "vrel" if spec.pull_in_mode == "displacement_controlled" else "Vdc",
            "sweep_unit": None if spec.pull_in_mode == "displacement_controlled" else "V",
            "default_sweep_value": -0.30 if spec.pull_in_mode == "displacement_controlled" else spec.voltage_V,
            "force_var": "es.Forcey_beam",
            "spec": spec.model_dump(),
            "geometry": {
                "half_length_m": l_b,
                "thickness_m": t_b,
                "electrode_half_length_m": l_e,
                "gap_m": gap,
                "plate_area_m2": l_e,
                "air_volume_m3": l_b * gap,
            },
            "roles": {
                "air_domains": air_doms,
                "solid_domains": beam_doms,
                "beam_domains": beam_doms,
                "electrode_boundaries": electrode_edges,
                "beam_fixed_boundaries": beam_fixed,
                "beam_sym_boundaries": beam_sym,
                "air_sym_boundaries": air_sym,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_electrostatic_force(
    backend: ComsolBackend,
    topology: str = "es_parallel_plate_3d",
    name: str | None = None,
    spec: dict[str, Any] | ElectrostaticForceSpec | None = None,
) -> dict[str, Any]:
    """Build a verified COMSOL electrostatic force or MEMS pull-in model and run preflight."""
    topo = topology.strip().lower()
    if topo not in SUPPORTED_ES_TOPOLOGIES:
        return err_response(
            f"Unsupported electrostatic force topology '{topology}'.",
            data={"supported_topologies": list(SUPPORTED_ES_TOPOLOGIES)},
        )
    try:
        parsed = (
            spec
            if isinstance(spec, ElectrostaticForceSpec)
            else ElectrostaticForceSpec.model_validate(spec or {})
        )
    except ValidationError as exc:
        return err_response(f"Invalid ElectrostaticForceSpec: {exc}")

    model_name = name or f"ES_{topo}"
    try:
        if topo == "es_parallel_plate_3d":
            model_id, meta = _build_es_parallel_plate_3d(backend, model_name, parsed)
        elif topo == "es_cantilever_3d":
            model_id, meta = _build_es_cantilever_3d(backend, model_name, parsed)
        else:
            model_id, meta = _build_es_pull_in_2d(backend, model_name, parsed)
        backend.set_electrostatic_force_meta(model_id, meta)
        tree = backend.get_model_tree(model_id)
        blocking, warnings = run_preflight(tree)
        if blocking:
            return err_response(
                blocking,
                data={"model_id": model_id, "topology": topo, "preflight_blocking": blocking},
                warnings=warnings,
            )
        return ok_response(
            {
                "model_id": model_id,
                "topology": topo,
                "model_name": model_name,
                "spec": parsed.model_dump(),
                "geometry": meta["geometry"],
                "roles": meta["roles"],
                "preflight_ok": True,
                "model_fingerprint": model_tree_fingerprint(tree),
            },
            warnings=warnings,
            next_steps=[
                f"Call electrostatic_force_analyze(model_id='{model_id}', output_dir=...) "
                "to run the coupled sweep, 4-way checks, and export plots/CSV."
            ],
        )
    except Exception as exc:
        return err_response(f"Failed to build electrostatic force model '{topo}': {exc}")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _export_es_plots(
    topo: str,
    rows: list[dict[str, Any]],
    out_dir: Path,
    summary_meta: dict[str, Any],
) -> tuple[str, str]:
    curves_path = out_dir / "es_curves.png"
    dash_path = out_dir / "es_dashboard.png"
    plt.rcParams.update(
        {
            "figure.facecolor": "#FFFFFF",
            "axes.facecolor": "#FAFBFD",
            "axes.edgecolor": "#CBD5E1",
            "axes.labelcolor": "#1E293B",
            "xtick.color": "#475569",
            "ytick.color": "#475569",
            "grid.color": "#E2E8F0",
            "grid.linewidth": 0.8,
        }
    )

    fig, ax = plt.subplots(figsize=(7.6, 4.8), dpi=180)
    if topo == "es_parallel_plate_3d":
        vs = [r["voltage_V"] for r in rows]
        f_fc = [abs(r["force_fc_uN"]) for r in rows]
        f_an = [abs(r["force_analytical_uN"]) for r in rows]
        f_dn = [abs(r["force_dntz_uN"]) for r in rows]
        f_rf = [abs(r["force_rfz_uN"]) for r in rows]
        ax.plot(vs, f_an, color="#0F172A", lw=2.0, label="Analytical")
        ax.scatter(vs, f_fc, s=55, marker="o", color="#DC2626", zorder=4, label="ForceCalculation")
        ax.scatter(vs, f_dn, s=45, marker="s", facecolor="none", edgecolor="#2563EB", lw=1.6, zorder=5, label="IntSurface(es.dnTz)")
        ax.scatter(vs, f_rf, s=40, marker="^", color="#059669", zorder=6, label="IntSurface(solid.RFz)")
        ax.set_xlabel("Applied Voltage V (V)")
        ax.set_ylabel("|Electrostatic Force| (uN)")
        ax.set_title("3D Parallel-Plate 4-Way Electrostatic Force Verification")
    elif topo == "es_cantilever_3d":
        vs = [r["voltage_V"] for r in rows]
        w_um = [abs(r["tip_disp_um"]) for r in rows]
        ax.plot(vs, w_um, "-o", color="#DC2626", lw=2.2, ms=6, label="COMSOL coupled tip |w|")
        ax.set_xlabel("Applied Voltage V0 (V)")
        ax.set_ylabel("Tip Deflection |w| (um)")
        ax.set_title("3D Electrostatic Cantilever Deflection vs Voltage")
    else:
        xs = [r["vrel"] for r in rows]
        ys = [r["voltage_V"] for r in rows]
        ax.plot(xs, ys, "-o", color="#1D4ED8", lw=2.2, ms=5.5, label="Vdc(vrel)")
        if "pull_in_voltage_V" in summary_meta:
            ax.axhline(summary_meta["pull_in_voltage_V"], color="#DC2626", ls="--", lw=1.4, label=f"Vpi = {summary_meta['pull_in_voltage_V']:.3f} V")
        ax.set_xlabel("Normalized Midpoint Displacement vrel")
        ax.set_ylabel("Bias Voltage Vdc (V)")
        ax.set_title("2D MEMS Resonator Pull-In Fold Bifurcation")
    ax.grid(True, linestyle="--", alpha=0.8)
    ax.legend(frameon=True, facecolor="#FFFFFF", edgecolor="#CBD5E1")
    fig.tight_layout()
    fig.savefig(curves_path, dpi=180, bbox_inches="tight")
    plt.close(fig)

    # Compact 2x2 light engineering dashboard
    fig2, axes = plt.subplots(2, 2, figsize=(10.4, 7.2), dpi=160)
    fig2.suptitle(f"comsol-mcp Electrostatic Force Verification ({topo})", fontsize=13, fontweight="bold", color="#0F172A")
    if topo == "es_parallel_plate_3d":
        vs = [r["voltage_V"] for r in rows]
        axes[0, 0].plot(vs, [abs(r["force_analytical_uN"]) for r in rows], color="#0F172A", lw=1.8, label="Analytical")
        axes[0, 0].scatter(vs, [abs(r["force_fc_uN"]) for r in rows], color="#DC2626", label="FC")
        axes[0, 0].set_title("Force vs V (uN)")
        axes[0, 0].legend(fontsize=8)
        axes[0, 1].semilogy(vs, [max(r["fc_rel_error"], 1e-12) for r in rows], "-o", color="#2563EB", label="FC err")
        axes[0, 1].semilogy(vs, [max(r["rfz_balance_rel_error"], 1e-12) for r in rows], "-s", color="#059669", label="RFz bal")
        axes[0, 1].set_title("Relative Error (log)")
        axes[0, 1].legend(fontsize=8)
        axes[1, 0].plot(vs, [r["capacitance_fF"] for r in rows], "-o", color="#7C3AED")
        axes[1, 0].set_title("Capacitance C11 (fF)")
        axes[1, 1].plot(vs, [r["energy_pJ"] for r in rows], "-o", color="#EA580C")
        axes[1, 1].set_title("Electric Energy intWe (pJ)")
    elif topo == "es_cantilever_3d":
        vs = [r["voltage_V"] for r in rows]
        axes[0, 0].plot(vs, [abs(r["tip_disp_um"]) for r in rows], "-o", color="#DC2626")
        axes[0, 0].set_title("Max Tip Deflection |w| (um)")
        axes[0, 1].plot(vs, [r["mises_MPa"] for r in rows], "-o", color="#EA580C")
        axes[0, 1].set_title("Peak von Mises Stress (MPa)")
        axes[1, 0].plot(vs, [r["capacitance_fF"] for r in rows], "-o", color="#2563EB")
        axes[1, 0].set_title("Capacitance es.C11 (fF)")
        axes[1, 1].plot(vs, [r["energy_pJ"] for r in rows], "-o", color="#059669")
        axes[1, 1].set_title("Electric Energy es.intWe (pJ)")
    else:
        xs = [r["vrel"] for r in rows]
        axes[0, 0].plot(xs, [r["voltage_V"] for r in rows], "-o", color="#1D4ED8")
        axes[0, 0].set_title("Pull-In Curve Vdc vs vrel (V)")
        axes[0, 1].plot(xs, [abs(r["force_fc_uN_m"]) for r in rows], "-o", color="#DC2626")
        axes[0, 1].set_title("|Electrostatic Force| (uN/m)")
        axes[1, 0].plot(xs, [r["energy_pJ_m"] for r in rows], "-o", color="#059669")
        axes[1, 0].set_title("Electric Energy (pJ/m)")
        axes[1, 1].plot(xs, [r["mises_MPa"] for r in rows], "-o", color="#EA580C")
        axes[1, 1].set_title("Peak von Mises Stress (MPa)")
    for ax_i in axes.flat:
        ax_i.grid(True, linestyle="--", alpha=0.7)
    fig2.tight_layout(rect=(0, 0, 1, 0.95))
    fig2.savefig(dash_path, dpi=160, bbox_inches="tight")
    plt.close(fig2)
    return str(curves_path), str(dash_path)


def analyze_electrostatic_force(
    backend: ComsolBackend,
    model_id: str,
    *,
    sweep_values: list[float] | None = None,
    study_tag: str = "std1",
    output_dir: str | None = None,
    export_dashboard: bool = True,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve an electrostatic force model sweep, run verification checks, and export artifacts."""
    try:
        meta = backend.get_electrostatic_force_meta(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")
    if meta is None:
        return err_response(
            f"Model '{model_id}' was not created by electrostatic_force_build."
        )

    topo = str(meta["topology"])
    spec = ElectrostaticForceSpec.model_validate(dict(meta["spec"]))
    geom = dict(meta["geometry"])
    roles = dict(meta["roles"])
    sweep_param = str(meta["sweep_param"])
    sweep_unit = meta.get("sweep_unit")

    if sweep_values is None:
        if topo == "es_parallel_plate_3d":
            values = [2.0, 5.0, 10.0, 20.0, 50.0]
        elif topo == "es_cantilever_3d":
            values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 6.05, 6.1]
        elif spec.pull_in_mode == "displacement_controlled":
            values = [-0.05, -0.10, -0.15, -0.20, -0.25, -0.30, -0.32, -0.34, -0.35, -0.36, -0.37, -0.38, -0.40, -0.42, -0.45]
        else:
            values = [10.0, 20.0, 35.0, 50.0, 60.0, 63.0]
    else:
        values = [float(v) for v in sweep_values]
    if not values:
        return err_response("sweep_values must be non-empty.")

    try:
        step_params: dict[str, Any] = {}
        use_warm_pull_in = (
            topo == "es_pull_in_2d"
            and spec.pull_in_mode == "displacement_controlled"
            and hasattr(backend, "_models")
            and hasattr(backend, "_ensure_fully_coupled_solver")
        )
        if use_warm_pull_in:
            # Official biased_resonator_2d_pull_in.mph pattern:
            # 1) Warm-start at fixed Vdc_init=35 V with ge1 deactivated (gives vrel ~ -0.056)
            # 2) Re-enable ge1 + switch Stationary solver to FullyCoupled + damped Newton (hnlin)
            import jpype  # type: ignore[import-untyped]

            state_live = backend._models[model_id]  # type: ignore[attr-defined]
            j_live = state_live.pymodel.java
            es_live = j_live.component(state_live.component_tag).physics("es")
            ge_live = es_live.feature("ge1")
            pot_live = es_live.feature("pot1")
            j_live.param().set("Vdc_init", "35 [V]")
            pot_live.set("V0", "Vdc_init")
            ge_live.active(False)
            std0 = j_live.study().create("std0")
            st0 = std0.feature().create("stat", "Stationary")
            st0.set("geometricNonlinearity", jpype.JBoolean(spec.geometric_nonlinearity))
            std0.run()
            pot_live.set("V0", "Vdc")
            ge_live.active(True)
            ge_live.set("initialValueU", jpype.JArray(jpype.JString, 1)(["35"]))
            ge_live.set("StudyStep", "std0/stat")
            step_params["fully_coupled"] = True
            step_params["initstudy"] = "std0"
            step_params["usesol"] = "on"
        elif topo == "es_pull_in_2d" and spec.pull_in_mode == "displacement_controlled":
            step_params["fully_coupled"] = True
        solved = _unwrap(
            backend.study_solve(
                model_id,
                study_tag=study_tag,
                study_type="Stationary",
                step_params=step_params or None,
                geometric_nonlinearity=spec.geometric_nonlinearity,
                auxiliary_sweep={
                    "param": sweep_param,
                    "values": values,
                    "unit": sweep_unit,
                    "continuation": "last",
                },
            ),
            "study_solve",
        )
        n = len(values)
        rows: list[dict[str, Any]] = []
        checks: dict[str, Any] = {"passed": True}
        summary_meta: dict[str, Any] = {}

        if topo == "es_parallel_plate_3d":
            f_fc_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, meta["force_var"], operation="global", unit="N"), "field_integrate(FC)"),
                n,
            )
            f_dn_list = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "es.dnTz",
                        operation="integral",
                        entity_dim=2,
                        unit="N",
                        selection_mode="entities",
                        entities=roles["interface_boundaries"],
                    ),
                    "field_integrate(es.dnTz)",
                ),
                n,
            )
            f_un_list = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "es.unTz",
                        operation="integral",
                        entity_dim=2,
                        unit="N",
                        selection_mode="entities",
                        entities=roles["interface_boundaries"],
                    ),
                    "field_integrate(es.unTz)",
                ),
                n,
            )
            f_rf_list = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.RFz",
                        operation="integral",
                        entity_dim=2,
                        unit="N",
                        selection_mode="entities",
                        entities=roles["top_fixed_boundaries"],
                    ),
                    "field_integrate(solid.RFz)",
                ),
                n,
            )
            c_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, "es.C11", operation="global", unit="F"), "field_integrate(C11)"),
                n,
            )
            we_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, "es.intWe", operation="global", unit="J"), "field_integrate(intWe)"),
                n,
            )
            max_fc_err = 0.0
            max_dn_err = 0.0
            max_rf_err = 0.0
            max_un_abs = 0.0
            for v_val, f_fc, f_dn, f_un, f_rf, c_val, we_val in zip(
                values, f_fc_list, f_dn_list, f_un_list, f_rf_list, c_list, we_list, strict=True
            ):
                an = solve_parallel_plate_analytical(
                    v_val,
                    float(geom["plate_area_m2"]),
                    float(geom["air_gap_m"]),
                    eps_r=float(geom["eps_r"]),
                )
                f_ref = an["force_z_N"]
                fc_err = abs(f_fc - f_ref) / max(abs(f_ref), 1e-30)
                dn_err = abs(f_dn - f_ref) / max(abs(f_ref), 1e-30)
                rf_err = abs(f_rf + f_fc) / max(abs(f_fc), 1e-30)
                c_err = abs(c_val - an["capacitance_F"]) / max(an["capacitance_F"], 1e-30)
                we_err = abs(we_val - an["energy_J"]) / max(an["energy_J"], 1e-30)
                max_fc_err = max(max_fc_err, fc_err)
                max_dn_err = max(max_dn_err, dn_err)
                max_rf_err = max(max_rf_err, rf_err)
                max_un_abs = max(max_un_abs, abs(f_un))
                rows.append(
                    {
                        "voltage_V": v_val,
                        "force_analytical_uN": f_ref * 1e6,
                        "force_fc_uN": f_fc * 1e6,
                        "force_dntz_uN": f_dn * 1e6,
                        "force_untz_trap_uN": f_un * 1e6,
                        "force_rfz_uN": f_rf * 1e6,
                        "capacitance_fF": c_val * 1e15,
                        "energy_pJ": we_val * 1e12,
                        "fc_rel_error": fc_err,
                        "dntz_rel_error": dn_err,
                        "rfz_balance_rel_error": rf_err,
                        "cap_rel_error": c_err,
                        "energy_rel_error": we_err,
                    }
                )
            checks = {
                "passed": bool(max_fc_err < 1e-2 and max_dn_err < 1e-2 and max_rf_err < 1e-2),
                "max_fc_rel_error": max_fc_err,
                "max_dntz_rel_error": max_dn_err,
                "max_rfz_balance_rel_error": max_rf_err,
                "max_untz_silent_trap_N": max_un_abs,
            }
            summary_meta = checks

        elif topo == "es_cantilever_3d":
            w_min = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "w",
                        operation="min",
                        entity_dim=3,
                        unit="um",
                        selection_mode="entities",
                        entities=roles["beam_domains"],
                    ),
                    "field_integrate(min w)",
                ),
                n,
            )
            mises_max = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.mises",
                        operation="max",
                        entity_dim=3,
                        unit="MPa",
                        selection_mode="entities",
                        entities=roles["beam_domains"],
                    ),
                    "field_integrate(max mises)",
                ),
                n,
            )
            c_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, "es.C11", operation="global", unit="fF"), "field_integrate(C11)"),
                n,
            )
            we_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, "es.intWe", operation="global", unit="pJ"), "field_integrate(intWe)"),
                n,
            )
            f_fc_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, meta["force_var"], operation="global", unit="uN"), "field_integrate(FC)"),
                n,
            )
            for v_val, w_v, m_v, c_v, we_v, f_v in zip(
                values, w_min, mises_max, c_list, we_list, f_fc_list, strict=True
            ):
                rows.append(
                    {
                        "voltage_V": v_val,
                        "tip_disp_um": w_v,
                        "mises_MPa": m_v,
                        "capacitance_fF": c_v,
                        "energy_pJ": we_v,
                        "force_fc_uN": f_v,
                    }
                )
            max_disp = max(abs(r["tip_disp_um"]) for r in rows)
            checks = {
                "passed": bool(max_disp > 0.0 and spec.include_moving_mesh),
                "include_moving_mesh": spec.include_moving_mesh,
                "max_tip_deflection_um": max_disp,
                "max_mises_MPa": max(r["mises_MPa"] for r in rows),
            }
            summary_meta = checks

        else:
            if spec.pull_in_mode == "displacement_controlled":
                vdc_list = _extract_series(
                    _unwrap(backend.field_integrate(model_id, "Vdc", operation="global", unit="V"), "field_integrate(Vdc)"),
                    n,
                )
                vrel_list = list(values)
            else:
                vdc_list = list(values)
                v_min_disp = _extract_series(
                    _unwrap(
                        backend.field_integrate(
                            model_id,
                            "v",
                            operation="min",
                            entity_dim=2,
                            unit="m",
                            selection_mode="entities",
                            entities=roles["beam_domains"],
                        ),
                        "field_integrate(min v)",
                    ),
                    n,
                )
                vrel_list = [d / float(geom["gap_m"]) for d in v_min_disp]
            f_fc_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, meta["force_var"], operation="global", unit="uN/m"), "field_integrate(FC)"),
                n,
            )
            we_list = _extract_series(
                _unwrap(backend.field_integrate(model_id, "es.intWe", operation="global", unit="pJ/m"), "field_integrate(intWe)"),
                n,
            )
            mises_max = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.mises",
                        operation="max",
                        entity_dim=2,
                        unit="MPa",
                        selection_mode="entities",
                        entities=roles["beam_domains"],
                    ),
                    "field_integrate(max mises)",
                ),
                n,
            )
            for vr, vdc, f_v, we_v, m_v in zip(
                vrel_list, vdc_list, f_fc_list, we_list, mises_max, strict=True
            ):
                rows.append(
                    {
                        "vrel": vr,
                        "voltage_V": vdc,
                        "force_fc_uN_m": f_v,
                        "energy_pJ_m": we_v,
                        "mises_MPa": m_v,
                    }
                )
            peak_row = max(rows, key=lambda r: r["voltage_V"])
            is_bifurcation = (
                spec.pull_in_mode == "displacement_controlled"
                and peak_row["voltage_V"] > rows[0]["voltage_V"]
                and peak_row["voltage_V"] > rows[-1]["voltage_V"]
            )
            checks = {
                "passed": bool(peak_row["voltage_V"] > 0.0 and (is_bifurcation or spec.pull_in_mode == "voltage_sweep")),
                "pull_in_mode": spec.pull_in_mode,
                "pull_in_voltage_V": float(peak_row["voltage_V"]),
                "pull_in_vrel": float(peak_row["vrel"]),
                "fold_bifurcation_captured": is_bifurcation,
            }
            summary_meta = checks

        artifacts: dict[str, Any] = {}
        if output_dir is not None:
            raw_dir = Path(output_dir)
            csv_path = validate_file_path(
                str(raw_dir / "es_summary.csv"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".csv"},
                must_exist=False,
            )
            script_path = validate_file_path(
                str(raw_dir / "reproduce_electrostatic_force.py"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".py"},
                must_exist=False,
            )
            validate_file_path(
                str(raw_dir / "es_curves.png"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".png"},
                must_exist=False,
            )
            validate_file_path(
                str(raw_dir / "es_dashboard.png"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".png"},
                must_exist=False,
            )
            csv_path.parent.mkdir(parents=True, exist_ok=True)
            _write_csv(csv_path, rows)
            script_path.write_text(backend.get_model_script(model_id), encoding="utf-8")
            artifacts = {
                "csv_path": str(csv_path),
                "csv_sha256": file_sha256(csv_path),
                "script_path": str(script_path),
                "script_sha256": file_sha256(script_path),
            }
            if export_dashboard:
                curves_p, dash_p = _export_es_plots(topo, rows, csv_path.parent, summary_meta)
                artifacts["curves_png"] = curves_p
                artifacts["dashboard_png"] = dash_p

        return ok_response(
            {
                "model_id": model_id,
                "topology": topo,
                "study_tag": study_tag,
                "num_solutions": len(rows),
                "backend": solved.get("backend", "unknown"),
                "rows": rows,
                "verification_checks": checks,
                "artifacts": artifacts,
                "model_fingerprint": model_tree_fingerprint(backend.get_model_tree(model_id)),
            }
        )
    except Exception as exc:
        return err_response(f"Electrostatic force analysis failed: {exc}")
