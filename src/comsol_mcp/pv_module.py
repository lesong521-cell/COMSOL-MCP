"""Parametric PV module mechanical load builders, analytical checks, and light-theme plots."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.tri import Triangulation
from pydantic import ValidationError

from comsol_mcp.backends.postprocess import file_sha256, model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import PvModuleSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

GRAVITY_M_S2 = 9.80665

SUPPORTED_PV_TOPOLOGIES: tuple[str, ...] = (
    "pv_glass_plate_3d",
    "pv_laminate_3d",
    "pv_framed_3d",
)

# Published room/cold/hot secant modulus tables (Pa) for PV encapsulants
_EVA_TEMP_C = (-40.0, -20.0, 0.0, 25.0, 50.0, 85.0)
_EVA_LOG10_E_PA = (
    math.log10(300e6),
    math.log10(95e6),
    math.log10(28e6),
    math.log10(11e6),
    math.log10(5.0e6),
    math.log10(2.2e6),
)
_POE_TEMP_C = (-40.0, -20.0, 0.0, 25.0, 50.0, 85.0)
_POE_LOG10_E_PA = (
    math.log10(180e6),
    math.log10(65e6),
    math.log10(26e6),
    math.log10(15e6),
    math.log10(7.5e6),
    math.log10(3.8e6),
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


def encapsulant_modulus_Pa(encapsulant: str, temp_C: float = 25.0) -> float:
    """Return temperature-dependent secant Young's modulus (Pa) for PV EVA or POE."""
    enc = encapsulant.strip().lower()
    ts, log_es = (_POE_TEMP_C, _POE_LOG10_E_PA) if enc == "poe" else (_EVA_TEMP_C, _EVA_LOG10_E_PA)
    log_val = float(np.interp(temp_C, ts, log_es))
    return float(10.0**log_val)


def resolve_layer_thicknesses(spec: PvModuleSpec) -> dict[str, float]:
    """Return resolved layer thicknesses (m) for glass-backsheet or dual-glass PV stacks."""
    is_dual = spec.module_type == "dual_glass"
    t_front = (
        spec.front_glass_thickness_m
        if spec.front_glass_thickness_m is not None
        else (0.0020 if is_dual else 0.0032)
    )
    t_rear = (
        spec.rear_layer_thickness_m
        if spec.rear_layer_thickness_m is not None
        else (0.0020 if is_dual else 0.00035)
    )
    t_enc = spec.encapsulant_thickness_m
    t_si = spec.silicon_thickness_m
    return {
        "t_front_glass_m": t_front,
        "t_encap_m": t_enc,
        "t_silicon_m": t_si,
        "t_rear_m": t_rear,
        "t_laminate_m": t_front + 2.0 * t_enc + t_si + t_rear,
    }


def solve_navier_plate_analytical(
    pressure_Pa: float,
    length_m: float,
    width_m: float,
    thickness_m: float,
    *,
    youngs_modulus_Pa: float = 72.0e9,
    poissons_ratio: float = 0.22,
    density_kg_m3: float = 2500.0,
    n_terms: int = 15,
) -> dict[str, Any]:
    """Exact Kirchhoff-Love Navier series for a simply-supported rectangular plate under uniform load."""
    a = float(length_m)
    b = float(width_m)
    h = float(thickness_m)
    D = youngs_modulus_Pa * (h**3) / (12.0 * (1.0 - poissons_ratio**2))
    q = float(pressure_Pa)

    w_sum = 0.0
    mxx_sum = 0.0
    myy_sum = 0.0
    for im in range(n_terms):
        m = 2 * im + 1
        sign_m = 1.0 if (im % 2 == 0) else -1.0
        for in_ in range(n_terms):
            n = 2 * in_ + 1
            sign_n = 1.0 if (in_ % 2 == 0) else -1.0
            q_mn = 16.0 * q / (math.pi**2 * m * n)
            km = m * math.pi / a
            kn = n * math.pi / b
            denom = D * ((km**2 + kn**2) ** 2)
            a_mn = q_mn / denom
            sgn = sign_m * sign_n
            w_sum += a_mn * sgn
            mxx_sum += D * a_mn * (km**2 + poissons_ratio * kn**2) * sgn
            myy_sum += D * a_mn * (kn**2 + poissons_ratio * km**2) * sgn

    # Positive pressure pushes in -z, producing negative w_center_m
    w_center_m = -w_sum
    sigma_xx_Pa = 6.0 * abs(mxx_sum) / (h**2)
    sigma_yy_Pa = 6.0 * abs(myy_sum) / (h**2)
    sigma_max_Pa = max(sigma_xx_Pa, sigma_yy_Pa)

    # Symmetric quarter-plate natural frequencies (odd m, odd n)
    rho_a = density_kg_m3 * h
    sym_modes: list[float] = []
    for m in (1, 3, 5):
        for n in (1, 3, 5):
            f_mn = (math.pi / 2.0) * ((m / a) ** 2 + (n / b) ** 2) * math.sqrt(D / rho_a)
            sym_modes.append(f_mn)
    sym_modes.sort()

    return {
        "flexural_rigidity_N_m": D,
        "w_center_m": w_center_m,
        "w_center_mm": w_center_m * 1e3,
        "sigma_xx_MPa": sigma_xx_Pa * 1e-6,
        "sigma_yy_MPa": sigma_yy_Pa * 1e-6,
        "sigma_max_MPa": sigma_max_Pa * 1e-6,
        "f11_Hz": sym_modes[0],
        "symmetric_modes_Hz": sym_modes[:6],
    }


def compute_laminate_effective_properties(spec: PvModuleSpec) -> dict[str, float]:
    """Compute CLT neutral axis, effective bending rigidity, and areal mass for a PV stack."""
    th = resolve_layer_thicknesses(spec)
    e_enc = encapsulant_modulus_Pa(spec.encapsulant, spec.operating_temperature_C)
    rho_enc = 880.0 if spec.encapsulant == "poe" else 960.0
    is_dual = spec.module_type == "dual_glass"
    e_rear = 72.0e9 if is_dual else 3.5e9
    nu_rear = 0.22 if is_dual else 0.38
    rho_rear = 2500.0 if is_dual else 1400.0

    # Bottom to top: (thickness, E, nu, rho)
    layers = [
        (th["t_rear_m"], e_rear, nu_rear, rho_rear),
        (th["t_encap_m"], e_enc, 0.45, rho_enc),
        (th["t_silicon_m"], 170.0e9, 0.28, 2329.0),
        (th["t_encap_m"], e_enc, 0.45, rho_enc),
        (th["t_front_glass_m"], 72.0e9, 0.22, 2500.0),
    ]
    z = 0.0
    ea_sum = 0.0
    ez_sum = 0.0
    rho_a = 0.0
    z_spans: list[tuple[float, float, float, float]] = []
    for h_i, e_i, nu_i, rho_i in layers:
        q_i = e_i / (1.0 - nu_i**2)
        z0, z1 = z, z + h_i
        z_mid = 0.5 * (z0 + z1)
        ea_sum += q_i * h_i
        ez_sum += q_i * h_i * z_mid
        rho_a += rho_i * h_i
        z_spans.append((z0, z1, q_i, h_i))
        z = z1

    z_na = ez_sum / max(ea_sum, 1e-12)
    d_clt = 0.0
    for z0, z1, q_i, h_i in z_spans:
        z_mid = 0.5 * (z0 + z1)
        d_clt += q_i * ((h_i**3) / 12.0 + h_i * ((z_mid - z_na) ** 2))

    # Account for compliant EVA/POE shear-lag factor between glass and Si/rear layers
    shear_coupling = min(1.0, max(0.35, math.log10(max(e_enc, 1e5) / 1e5) / 3.5))
    d_front_only = 72.0e9 * (th["t_front_glass_m"] ** 3) / (12.0 * (1.0 - 0.22**2))
    d_eff = d_front_only + shear_coupling * max(d_clt - d_front_only, 0.0)

    return {
        **th,
        "encapsulant_E_Pa": e_enc,
        "neutral_axis_z_m": z_na,
        "D_clt_N_m": d_clt,
        "D_eff_N_m": d_eff,
        "areal_mass_kg_m2": rho_a,
        "laminate_mass_kg": rho_a * spec.length_m * spec.width_m,
    }


def estimate_pv_response(
    meta: dict[str, Any],
    *,
    pressure_Pa: float,
    geometric_nonlinearity: bool = True,
) -> dict[str, Any]:
    """Fast analytical / von Karman structural estimate for MockBackend and cross-checks."""
    spec_dict = dict(meta.get("spec") or {})
    spec = PvModuleSpec.model_validate(spec_dict)
    topo = str(meta.get("topology", "pv_laminate_3d"))
    geom = dict(meta.get("geometry") or {})

    a = spec.length_m
    b = spec.width_m
    short_span = min(a, b)
    th = resolve_layer_thicknesses(spec)

    if topo == "pv_glass_plate_3d":
        h_ref = th["t_front_glass_m"]
        nav = solve_navier_plate_analytical(
            pressure_Pa,
            a,
            b,
            h_ref,
            youngs_modulus_Pa=72.0e9,
            poissons_ratio=0.22,
            density_kg_m3=2500.0,
        )
        d_eff = float(nav["flexural_rigidity_N_m"])
        w_ss_lin = float(nav["w_center_m"])
        s_ss_lin = float(nav["sigma_max_MPa"]) * 1e6
        rho_a = 2500.0 * h_ref
        freqs_base = list(nav["symmetric_modes_Hz"])
        support_scale_w = (
            1.0
            if spec.support_mode == "simply_supported"
            else (0.38 if spec.support_mode == "fixed_edges" else 1.25)
        )
        support_scale_s = (
            1.0
            if spec.support_mode == "simply_supported"
            else (0.72 if spec.support_mode == "fixed_edges" else 1.35)
        )
        w_lin = w_ss_lin * support_scale_w
        s_gl_lin = s_ss_lin * support_scale_s
        s_si_lin = 0.0
        s_frame_lin = 0.0
        freq_scale = 1.0 if spec.support_mode == "simply_supported" else (1.58 if spec.support_mode == "fixed_edges" else 0.85)
    else:
        clt = compute_laminate_effective_properties(spec)
        h_ref = th["t_front_glass_m"] if spec.module_type == "glass_backsheet" else th["t_laminate_m"] * 0.72
        d_eff = clt["D_eff_N_m"]
        rho_a = clt["areal_mass_kg_m2"]
        e_eq = d_eff * 12.0 * (1.0 - 0.22**2) / (h_ref**3)
        nav = solve_navier_plate_analytical(
            pressure_Pa,
            a,
            b,
            h_ref,
            youngs_modulus_Pa=e_eq,
            poissons_ratio=0.22,
            density_kg_m3=rho_a / h_ref,
        )
        freqs_base = list(nav["symmetric_modes_Hz"])
        if topo == "pv_framed_3d":
            # Framed module on 4 clamps has frame bending + glass plate bending
            support_scale_w = 0.92 if spec.support_mode == "four_clamp" else 0.42
            support_scale_s = 0.95 if spec.support_mode == "four_clamp" else 0.68
            freq_scale = 0.95 if spec.support_mode == "four_clamp" else 1.45
        else:
            support_scale_w = (
                0.38
                if spec.support_mode == "fixed_edges"
                else (1.0 if spec.support_mode == "simply_supported" else 1.30)
            )
            support_scale_s = (
                0.75
                if spec.support_mode == "fixed_edges"
                else (1.0 if spec.support_mode == "simply_supported" else 1.35)
            )
            freq_scale = 1.55 if spec.support_mode == "fixed_edges" else (1.0 if spec.support_mode == "simply_supported" else 0.82)
        w_lin = float(nav["w_center_m"]) * support_scale_w
        s_gl_lin = float(nav["sigma_max_MPa"]) * 1e6 * support_scale_s
        s_si_lin = s_gl_lin * (1.20 if spec.module_type == "glass_backsheet" else 0.85)
        s_frame_lin = s_gl_lin * 1.45 if topo == "pv_framed_3d" else 0.0

    # Include self-weight equivalent pressure if gravity is active
    grav_pressure = (rho_a * GRAVITY_M_S2) if spec.include_gravity else 0.0
    p_eff = float(pressure_Pa) + grav_pressure
    if abs(pressure_Pa) > 1e-9:
        p_ratio = p_eff / pressure_Pa
        w_lin *= p_ratio
        s_gl_lin *= abs(p_ratio)
        s_si_lin *= abs(p_ratio)
        s_frame_lin *= abs(p_ratio)
    elif grav_pressure > 0.0:
        nav_g = solve_navier_plate_analytical(
            grav_pressure, a, b, h_ref, youngs_modulus_Pa=72e9, poissons_ratio=0.22
        )
        w_lin = float(nav_g["w_center_m"]) * 0.5
        s_gl_lin = float(nav_g["sigma_max_MPa"]) * 1e6 * 0.5
        s_si_lin = s_gl_lin * 1.1 if topo != "pv_glass_plate_3d" else 0.0
        s_frame_lin = s_gl_lin * 1.3 if topo == "pv_framed_3d" else 0.0

    # von Karman cubic membrane stiffening: (w/h) + c_nl * (w/h)^3 = w_lin/h
    c_nl = 0.48 if spec.support_mode in {"fixed_edges", "four_clamp"} else 0.14
    if geometric_nonlinearity and abs(w_lin) > 1e-9:
        rhs = abs(w_lin) / max(h_ref, 1e-6)
        lo, hi = 0.0, rhs
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if mid + c_nl * (mid**3) < rhs:
                lo = mid
            else:
                hi = mid
        y = 0.5 * (lo + hi)
        w_center_m = math.copysign(y * h_ref, w_lin)
        nl_factor = abs(w_center_m) / max(abs(w_lin), 1e-12)
        stress_factor = nl_factor + 0.28 * (1.0 - nl_factor) * min(1.0, y / 2.0)
    else:
        w_center_m = w_lin
        stress_factor = 1.0

    glass_sp1 = s_gl_lin * stress_factor
    si_sp1 = s_si_lin * stress_factor
    frame_mises = s_frame_lin * (0.55 + 0.45 * stress_factor)

    # Optional thermal-strain contribution
    if spec.include_thermal:
        dt = abs(spec.operating_temperature_C - spec.reference_temperature_C)
        glass_sp1 += 0.18e6 * dt
        si_sp1 += 0.35e6 * dt if topo != "pv_glass_plate_3d" else 0.0
        frame_mises += 0.65e6 * dt if topo == "pv_framed_3d" else 0.0

    area_q = float(geom.get("loaded_area_quarter_m2", 0.25 * a * b))
    mass_q = float(geom.get("total_mass_quarter_kg", 0.25 * rho_a * a * b))
    applied_q_force_N = float(pressure_Pa) * area_q + (mass_q * GRAVITY_M_S2 if spec.include_gravity else 0.0)

    return {
        "w_center_m": float(w_center_m),
        "glass_sp1_Pa": float(glass_sp1),
        "glass_mises_Pa": float(glass_sp1 * 1.15),
        "si_sp1_Pa": float(si_sp1),
        "si_mises_Pa": float(si_sp1 * 0.92),
        "rear_sp1_Pa": float(glass_sp1 * (0.95 if spec.module_type == "dual_glass" else 0.08)),
        "rear_mises_Pa": float(glass_sp1 * (1.05 if spec.module_type == "dual_glass" else 0.09)),
        "frame_mises_Pa": float(frame_mises),
        "mises_peak_Pa": float(max(glass_sp1 * 1.15, si_sp1, frame_mises)),
        "applied_quarter_force_N": float(applied_q_force_N),
        "freqs_Hz": [float(f * freq_scale) for f in freqs_base],
        "short_span_m": short_span,
    }


def _common_pv_params(spec: PvModuleSpec, th: dict[str, float]) -> dict[str, str]:
    e_enc = encapsulant_modulus_Pa(spec.encapsulant, spec.operating_temperature_C)
    return {
        "Lx_q": f"{0.5 * spec.length_m:g} [m]",
        "Ly_q": f"{0.5 * spec.width_m:g} [m]",
        "t_gl": f"{th['t_front_glass_m']:g} [m]",
        "t_enc": f"{th['t_encap_m']:g} [m]",
        "t_si": f"{th['t_silicon_m']:g} [m]",
        "t_rear": f"{th['t_rear_m']:g} [m]",
        "h_frame": f"{spec.frame_height_m:g} [m]",
        "w_flange": f"{spec.frame_flange_width_m:g} [m]",
        "P_load": f"{spec.pressure_Pa:g} [Pa]",
        "E_enc": f"{e_enc:g} [Pa]",
        "T_op": f"{spec.operating_temperature_C + 273.15:g} [K]",
        "T_ref": f"{spec.reference_temperature_C + 273.15:g} [K]",
    }


def _apply_common_pv_loads_and_couplings(
    backend: ComsolBackend,
    model_id: str,
    spec: PvModuleSpec,
    *,
    xmin_faces: list[int],
    ymin_faces: list[int],
    loaded_faces: list[int],
    support_faces: list[int],
    support_mode: str,
    insp_xmin: str,
    insp_ymin: str,
    insp_zmax: str,
    insp_support: str,
) -> None:
    _unwrap(
        backend.physics_add(model_id, "solid", "SolidMechanics"),
        "physics_add(solid)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "solid",
            "sym_x",
            "SymmetrySolid",
            2,
            {},
            selection_mode="entities",
            entities=xmin_faces,
            inspection_id=insp_xmin,
        ),
        "boundary_add(sym_x)",
    )
    _unwrap(
        backend.boundary_add(
            model_id,
            "solid",
            "sym_y",
            "SymmetrySolid",
            2,
            {},
            selection_mode="entities",
            entities=ymin_faces,
            inspection_id=insp_ymin,
        ),
        "boundary_add(sym_y)",
    )

    if support_mode == "simply_supported":
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "sup1",
                "Displacement2",
                2,
                {"Direction": ["0", "0", "1"], "U0": ["0", "0", "0"]},
                selection_mode="entities",
                entities=support_faces,
                inspection_id=insp_support,
            ),
            "boundary_add(sup1)",
        )
    else:
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "sup1",
                "Fixed",
                2,
                {},
                selection_mode="entities",
                entities=support_faces,
                inspection_id=insp_support,
            ),
            "boundary_add(sup1)",
        )

    _unwrap(
        backend.boundary_add(
            model_id,
            "solid",
            "bl_load",
            "BoundaryLoad",
            2,
            {
                "forceType": "ForceArea",
                "forceReferenceArea": ["0", "0", "-P_load"],
            },
            selection_mode="entities",
            entities=loaded_faces,
            inspection_id=insp_zmax,
        ),
        "boundary_add(bl_load)",
    )

    if spec.include_gravity:
        _unwrap(
            backend.boundary_add(
                model_id,
                "solid",
                "grav1",
                "Gravity",
                3,
                {"g": ["0", "0", "-g_const"]},
                selection_mode="all",
            ),
            "boundary_add(grav1)",
        )

    if spec.include_thermal:
        _unwrap(
            backend.multiphysics_add(
                model_id,
                "tef1",
                "ThermalExpansion",
                options={
                    "solid_tag": "solid",
                    "Tref": "T_ref",
                    "temp_expr": "T_op",
                },
            ),
            "multiphysics_add(tef1)",
        )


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


def _build_pv_glass_plate_3d(
    backend: ComsolBackend, name: str, spec: PvModuleSpec
) -> tuple[str, dict[str, Any]]:
    th = resolve_layer_thicknesses(spec)
    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        _unwrap(backend.param_set(model_id, _common_pv_params(spec, th)), "param_set")
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk_glass",
                {"size": ["Lx_q", "Ly_q", "t_gl"], "pos": ["0", "0", "0"]},
            ),
            "geom_add_primitive(blk_glass)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        glass_doms = [int(d["id"]) for d in built["domains"]]

        b_xmin, insp_xmin = _inspect_position_faces(backend, model_id, "x_min")
        b_ymin, insp_ymin = _inspect_position_faces(backend, model_id, "y_min")
        b_xmax, insp_xmax = _inspect_position_faces(backend, model_id, "x_max")
        b_ymax, _ = _inspect_position_faces(backend, model_id, "y_max")
        b_zmax, insp_zmax = _inspect_position_faces(backend, model_id, "z_max")

        xmin_ids = [int(b["id"]) for b in b_xmin]
        ymin_ids = [int(b["id"]) for b in b_ymin]
        zmax_ids = [int(b["id"]) for b in b_zmax]
        # Full-page inspection receipt covering both x_max and y_max faces
        all_insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect(all)")
        support_ids = sorted({int(b["id"]) for b in b_xmax} | {int(b["id"]) for b in b_ymax})
        insp_support = str(all_insp["inspection_id"])

        _unwrap(
            backend.material_define(
                model_id,
                "mat_glass",
                "Tempered Solar Glass",
                {},
                preset="solar_glass",
                selection_mode="entities",
                entities=glass_doms,
            ),
            "material_define(mat_glass)",
        )

        _apply_common_pv_loads_and_couplings(
            backend,
            model_id,
            spec,
            xmin_faces=xmin_ids,
            ymin_faces=ymin_ids,
            loaded_faces=zmax_ids,
            support_faces=support_ids,
            support_mode=spec.support_mode,
            insp_xmin=insp_xmin,
            insp_ymin=insp_ymin,
            insp_zmax=insp_zmax,
            insp_support=insp_support,
        )

        hmax_m = spec.in_plane_hmax_m or max(min(spec.length_m, spec.width_m) / 14.0, 0.04)
        sweep_layers = max(spec.sweep_layers, 2)
        _unwrap(
            backend.mesh_build(
                model_id,
                hmax=f"{hmax_m:g} [m]",
                method="swept",
                source_faces=zmax_ids,
                sweep_layers=sweep_layers,
            ),
            "mesh_build(swept)",
        )

        area_q = 0.25 * spec.length_m * spec.width_m
        mass_q = 2500.0 * th["t_front_glass_m"] * area_q
        return model_id, {
            "topology": "pv_glass_plate_3d",
            "dim": 3,
            "physics_tag": "solid",
            "load_param": "P_load",
            "spec": spec.model_dump(),
            "geometry": {
                "length_m": spec.length_m,
                "width_m": spec.width_m,
                "short_span_m": min(spec.length_m, spec.width_m),
                "laminate_thickness_m": th["t_front_glass_m"],
                "loaded_area_quarter_m2": area_q,
                "total_mass_quarter_kg": mass_q,
                "z_top_m": th["t_front_glass_m"],
            },
            "roles": {
                "glass_domains": glass_doms,
                "encapsulant_domains": [],
                "silicon_domains": [],
                "rear_domains": [],
                "frame_domains": [],
                "loaded_boundaries": zmax_ids,
                "support_boundaries": support_ids,
                "symmetry_boundaries": sorted(set(xmin_ids) | set(ymin_ids)),
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_pv_laminate_3d(
    backend: ComsolBackend, name: str, spec: PvModuleSpec
) -> tuple[str, dict[str, Any]]:
    th = resolve_layer_thicknesses(spec)
    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        _unwrap(backend.param_set(model_id, _common_pv_params(spec, th)), "param_set")
        lx_q = 0.5 * spec.length_m
        ly_q = 0.5 * spec.width_m
        z_layers = [
            ("rear", 0.0, th["t_rear_m"], "0", "t_rear"),
            ("enc_b", th["t_rear_m"], th["t_encap_m"], "t_rear", "t_enc"),
            ("si", th["t_rear_m"] + th["t_encap_m"], th["t_silicon_m"], "t_rear+t_enc", "t_si"),
            (
                "enc_t",
                th["t_rear_m"] + th["t_encap_m"] + th["t_silicon_m"],
                th["t_encap_m"],
                "t_rear+t_enc+t_si",
                "t_enc",
            ),
            (
                "gl",
                th["t_rear_m"] + 2.0 * th["t_encap_m"] + th["t_silicon_m"],
                th["t_front_glass_m"],
                "t_rear+2*t_enc+t_si",
                "t_gl",
            ),
        ]

        if spec.support_mode == "four_clamp":
            clamp_cx = lx_q * (1.0 - 2.0 * spec.clamp_offset_ratio)
            x_c0 = clamp_cx - 0.5 * spec.clamp_length_m
            x_c1 = clamp_cx + 0.5 * spec.clamp_length_m
            y_c0 = ly_q - spec.frame_flange_width_m
            x_segs = [(0.0, x_c0), (x_c0, x_c1), (x_c1, lx_q)]
            y_segs = [(0.0, y_c0), (y_c0, ly_q)]
            idx = 0
            for x0, x1 in x_segs:
                for y0, y1 in y_segs:
                    for lname, _z0f, _dzf, z0_s, dz_s in z_layers:
                        idx += 1
                        _unwrap(
                            backend.geom_add_primitive(
                                model_id,
                                "Block",
                                f"blk_{lname}_{idx}",
                                {
                                    "size": [f"{x1 - x0:g} [m]", f"{y1 - y0:g} [m]", dz_s],
                                    "pos": [f"{x0:g} [m]", f"{y0:g} [m]", z0_s],
                                },
                            ),
                            f"geom_add_primitive(blk_{lname}_{idx})",
                        )
        else:
            for lname, _z0f, _dzf, z0_s, dz_s in z_layers:
                _unwrap(
                    backend.geom_add_primitive(
                        model_id,
                        "Block",
                        f"blk_{lname}",
                        {"size": ["Lx_q", "Ly_q", dz_s], "pos": ["0", "0", z0_s]},
                    ),
                    f"geom_add_primitive(blk_{lname})",
                )

        built = _unwrap(backend.geom_build(model_id), "geom_build")
        # Classify domains by Z centroid
        z_cuts = [
            th["t_rear_m"],
            th["t_rear_m"] + th["t_encap_m"],
            th["t_rear_m"] + th["t_encap_m"] + th["t_silicon_m"],
            th["t_rear_m"] + 2.0 * th["t_encap_m"] + th["t_silicon_m"],
        ]
        rear_doms: list[int] = []
        enc_doms: list[int] = []
        si_doms: list[int] = []
        glass_doms: list[int] = []
        for dom in built["domains"]:
            zc = float(dom["centroid"][2])
            did = int(dom["id"])
            if zc < z_cuts[0]:
                rear_doms.append(did)
            elif zc < z_cuts[1]:
                enc_doms.append(did)
            elif zc < z_cuts[2]:
                si_doms.append(did)
            elif zc < z_cuts[3]:
                enc_doms.append(did)
            else:
                glass_doms.append(did)

        if not (rear_doms and enc_doms and si_doms and glass_doms):
            raise RuntimeError(
                f"Failed to classify 5-layer PV domains: rear={rear_doms}, enc={enc_doms}, "
                f"si={si_doms}, glass={glass_doms}"
            )

        _unwrap(
            backend.material_define(
                model_id,
                "mat_glass",
                "Tempered Solar Glass",
                {},
                preset="solar_glass",
                selection_mode="entities",
                entities=glass_doms,
            ),
            "material_define(mat_glass)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_enc",
                f"PV {spec.encapsulant.upper()} Encapsulant",
                {"youngsmodulus": "E_enc"},
                preset=spec.encapsulant,
                selection_mode="entities",
                entities=enc_doms,
            ),
            "material_define(mat_enc)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_si",
                "Monocrystalline Silicon Cell",
                {},
                preset="silicon",
                selection_mode="entities",
                entities=si_doms,
            ),
            "material_define(mat_si)",
        )
        rear_preset = "solar_glass" if spec.module_type == "dual_glass" else "tedlar_backsheet"
        rear_label = "Rear Tempered Glass" if spec.module_type == "dual_glass" else "TPT Backsheet"
        _unwrap(
            backend.material_define(
                model_id,
                "mat_rear",
                rear_label,
                {},
                preset=rear_preset,
                selection_mode="entities",
                entities=rear_doms,
            ),
            "material_define(mat_rear)",
        )

        b_xmin, insp_xmin = _inspect_position_faces(backend, model_id, "x_min")
        b_ymin, insp_ymin = _inspect_position_faces(backend, model_id, "y_min")
        b_zmax, insp_zmax = _inspect_position_faces(backend, model_id, "z_max")
        xmin_ids = [int(b["id"]) for b in b_xmin]
        ymin_ids = [int(b["id"]) for b in b_ymin]
        zmax_ids = [int(b["id"]) for b in b_zmax]

        if spec.support_mode == "four_clamp":
            b_zmin, insp_support = _inspect_position_faces(backend, model_id, "z_min")
            clamp_cx = lx_q * (1.0 - 2.0 * spec.clamp_offset_ratio)
            x_c0 = clamp_cx - 0.5 * spec.clamp_length_m
            x_c1 = clamp_cx + 0.5 * spec.clamp_length_m
            y_c0 = ly_q - spec.frame_flange_width_m
            tol = 1e-4
            support_ids = [
                int(b["id"])
                for b in b_zmin
                if (x_c0 - tol) < float(b["centroid"][0]) < (x_c1 + tol)
                and float(b["centroid"][1]) > (y_c0 - tol)
            ]
            if not support_ids:
                raise RuntimeError("Could not locate four-clamp pad face on laminate z_min.")
        else:
            b_xmax, _ = _inspect_position_faces(backend, model_id, "x_max")
            b_ymax, _ = _inspect_position_faces(backend, model_id, "y_max")
            all_insp = _unwrap(backend.boundary_inspect(model_id, limit=256), "boundary_inspect(all)")
            support_ids = sorted({int(b["id"]) for b in b_xmax} | {int(b["id"]) for b in b_ymax})
            insp_support = str(all_insp["inspection_id"])

        _apply_common_pv_loads_and_couplings(
            backend,
            model_id,
            spec,
            xmin_faces=xmin_ids,
            ymin_faces=ymin_ids,
            loaded_faces=zmax_ids,
            support_faces=support_ids,
            support_mode=spec.support_mode,
            insp_xmin=insp_xmin,
            insp_ymin=insp_ymin,
            insp_zmax=insp_zmax,
            insp_support=insp_support,
        )

        hmax_m = spec.in_plane_hmax_m or max(min(spec.length_m, spec.width_m) / 14.0, 0.05)
        _unwrap(
            backend.mesh_build(
                model_id,
                hmax=f"{hmax_m:g} [m]",
                method="swept",
                source_faces=zmax_ids,
                sweep_layers=spec.sweep_layers,
            ),
            "mesh_build(swept)",
        )

        clt = compute_laminate_effective_properties(spec)
        area_q = 0.25 * spec.length_m * spec.width_m
        mass_q = 0.25 * clt["laminate_mass_kg"]
        return model_id, {
            "topology": "pv_laminate_3d",
            "dim": 3,
            "physics_tag": "solid",
            "load_param": "P_load",
            "spec": spec.model_dump(),
            "geometry": {
                "length_m": spec.length_m,
                "width_m": spec.width_m,
                "short_span_m": min(spec.length_m, spec.width_m),
                "laminate_thickness_m": th["t_laminate_m"],
                "loaded_area_quarter_m2": area_q,
                "total_mass_quarter_kg": mass_q,
                "z_top_m": th["t_laminate_m"],
                "D_eff_N_m": clt["D_eff_N_m"],
                "areal_mass_kg_m2": clt["areal_mass_kg_m2"],
            },
            "roles": {
                "glass_domains": glass_doms,
                "encapsulant_domains": enc_doms,
                "silicon_domains": si_doms,
                "rear_domains": rear_doms,
                "frame_domains": [],
                "loaded_boundaries": zmax_ids,
                "support_boundaries": support_ids,
                "symmetry_boundaries": sorted(set(xmin_ids) | set(ymin_ids)),
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_pv_framed_3d(
    backend: ComsolBackend, name: str, spec: PvModuleSpec
) -> tuple[str, dict[str, Any]]:
    th = resolve_layer_thicknesses(spec)
    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        _unwrap(backend.param_set(model_id, _common_pv_params(spec, th)), "param_set")
        lx_q = 0.5 * spec.length_m
        ly_q = 0.5 * spec.width_m
        wf = spec.frame_flange_width_m
        hf = spec.frame_height_m
        lx_in = lx_q - wf
        ly_in = ly_q - wf

        clamp_cx = lx_q * (1.0 - 2.0 * spec.clamp_offset_ratio)
        x_c0 = clamp_cx - 0.5 * spec.clamp_length_m
        x_c1 = clamp_cx + 0.5 * spec.clamp_length_m

        x_segs = [(0.0, x_c0), (x_c0, x_c1), (x_c1, lx_in), (lx_in, lx_q)]
        y_segs = [(0.0, ly_in), (ly_in, ly_q)]
        z_lam = [
            ("rear", "0", "t_rear"),
            ("enc_b", "t_rear", "t_enc"),
            ("si", "t_rear+t_enc", "t_si"),
            ("enc_t", "t_rear+t_enc+t_si", "t_enc"),
            ("gl", "t_rear+2*t_enc+t_si", "t_gl"),
        ]
        t_lam_expr = "t_rear+2*t_enc+t_si+t_gl"
        idx = 0
        for ix, (x0, x1) in enumerate(x_segs):
            for iy, (y0, y1) in enumerate(y_segs):
                is_frame = (ix == 3) or (iy == 1)
                if is_frame:
                    idx += 1
                    _unwrap(
                        backend.geom_add_primitive(
                            model_id,
                            "Block",
                            f"fr_lo_{idx}",
                            {
                                "size": [f"{x1 - x0:g} [m]", f"{y1 - y0:g} [m]", "h_frame"],
                                "pos": [f"{x0:g} [m]", f"{y0:g} [m]", "-h_frame"],
                            },
                        ),
                        f"geom_add_primitive(fr_lo_{idx})",
                    )
                    idx += 1
                    _unwrap(
                        backend.geom_add_primitive(
                            model_id,
                            "Block",
                            f"fr_hi_{idx}",
                            {
                                "size": [f"{x1 - x0:g} [m]", f"{y1 - y0:g} [m]", t_lam_expr],
                                "pos": [f"{x0:g} [m]", f"{y0:g} [m]", "0"],
                            },
                        ),
                        f"geom_add_primitive(fr_hi_{idx})",
                    )
                else:
                    for lname, z0_s, dz_s in z_lam:
                        idx += 1
                        _unwrap(
                            backend.geom_add_primitive(
                                model_id,
                                "Block",
                                f"lam_{lname}_{idx}",
                                {
                                    "size": [f"{x1 - x0:g} [m]", f"{y1 - y0:g} [m]", dz_s],
                                    "pos": [f"{x0:g} [m]", f"{y0:g} [m]", z0_s],
                                },
                            ),
                            f"geom_add_primitive(lam_{lname}_{idx})",
                        )

        built = _unwrap(backend.geom_build(model_id), "geom_build")
        z_cuts = [
            th["t_rear_m"],
            th["t_rear_m"] + th["t_encap_m"],
            th["t_rear_m"] + th["t_encap_m"] + th["t_silicon_m"],
            th["t_rear_m"] + 2.0 * th["t_encap_m"] + th["t_silicon_m"],
        ]
        frame_doms: list[int] = []
        rear_doms: list[int] = []
        enc_doms: list[int] = []
        si_doms: list[int] = []
        glass_doms: list[int] = []
        tol_xy = 1e-5
        for dom in built["domains"]:
            xc, yc, zc = [float(v) for v in dom["centroid"][:3]]
            did = int(dom["id"])
            if xc > lx_in + tol_xy or yc > ly_in + tol_xy or zc < 0.0:
                frame_doms.append(did)
            elif zc < z_cuts[0]:
                rear_doms.append(did)
            elif zc < z_cuts[1]:
                enc_doms.append(did)
            elif zc < z_cuts[2]:
                si_doms.append(did)
            elif zc < z_cuts[3]:
                enc_doms.append(did)
            else:
                glass_doms.append(did)

        if not (frame_doms and rear_doms and enc_doms and si_doms and glass_doms):
            raise RuntimeError(
                f"Failed to classify framed PV domains: frame={frame_doms}, glass={glass_doms}, "
                f"si={si_doms}, enc={enc_doms}, rear={rear_doms}"
            )

        _unwrap(
            backend.material_define(
                model_id,
                "mat_frame",
                "Aluminum 6063-T6 Frame",
                {},
                preset="aluminum_6063",
                selection_mode="entities",
                entities=frame_doms,
            ),
            "material_define(mat_frame)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_glass",
                "Tempered Solar Glass",
                {},
                preset="solar_glass",
                selection_mode="entities",
                entities=glass_doms,
            ),
            "material_define(mat_glass)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_enc",
                f"PV {spec.encapsulant.upper()} Encapsulant",
                {"youngsmodulus": "E_enc"},
                preset=spec.encapsulant,
                selection_mode="entities",
                entities=enc_doms,
            ),
            "material_define(mat_enc)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_si",
                "Monocrystalline Silicon Cell",
                {},
                preset="silicon",
                selection_mode="entities",
                entities=si_doms,
            ),
            "material_define(mat_si)",
        )
        rear_preset = "solar_glass" if spec.module_type == "dual_glass" else "tedlar_backsheet"
        rear_label = "Rear Tempered Glass" if spec.module_type == "dual_glass" else "TPT Backsheet"
        _unwrap(
            backend.material_define(
                model_id,
                "mat_rear",
                rear_label,
                {},
                preset=rear_preset,
                selection_mode="entities",
                entities=rear_doms,
            ),
            "material_define(mat_rear)",
        )

        b_xmin, insp_xmin = _inspect_position_faces(backend, model_id, "x_min")
        b_ymin, insp_ymin = _inspect_position_faces(backend, model_id, "y_min")
        b_zmax, insp_zmax = _inspect_position_faces(backend, model_id, "z_max")
        b_zmin, insp_zmin = _inspect_position_faces(backend, model_id, "z_min")

        xmin_ids = [int(b["id"]) for b in b_xmin]
        ymin_ids = [int(b["id"]) for b in b_ymin]
        zmax_ids = [int(b["id"]) for b in b_zmax]

        # On z_min (z = -h_frame), pick either the 4-clamp pad face or full bottom frame flange
        if spec.support_mode in {"four_clamp", "simply_supported"}:
            tol_c = 1e-4
            support_ids = [
                int(b["id"])
                for b in b_zmin
                if (x_c0 - tol_c) < float(b["centroid"][0]) < (x_c1 + tol_c)
                and float(b["centroid"][1]) > (ly_in - tol_c)
            ]
            if not support_ids:
                raise RuntimeError(
                    f"Could not locate mounting clamp face on frame z_min (candidates={b_zmin})."
                )
        else:
            support_ids = [int(b["id"]) for b in b_zmin]

        _apply_common_pv_loads_and_couplings(
            backend,
            model_id,
            spec,
            xmin_faces=xmin_ids,
            ymin_faces=ymin_ids,
            loaded_faces=zmax_ids,
            support_faces=support_ids,
            support_mode=spec.support_mode,
            insp_xmin=insp_xmin,
            insp_ymin=insp_ymin,
            insp_zmax=insp_zmax,
            insp_support=insp_zmin,
        )

        hmax_m = spec.in_plane_hmax_m or max(min(spec.length_m, spec.width_m) / 14.0, 0.06)
        _unwrap(
            backend.mesh_build(
                model_id,
                hmax=f"{hmax_m:g} [m]",
                method="swept",
                source_faces=zmax_ids,
                sweep_layers=spec.sweep_layers,
            ),
            "mesh_build(swept)",
        )

        clt = compute_laminate_effective_properties(spec)
        area_q = lx_q * ly_q
        lam_area_q = lx_in * ly_in
        frame_area_q = area_q - lam_area_q
        frame_vol_q = frame_area_q * (hf + th["t_laminate_m"])
        mass_q = clt["areal_mass_kg_m2"] * lam_area_q + 2700.0 * frame_vol_q
        return model_id, {
            "topology": "pv_framed_3d",
            "dim": 3,
            "physics_tag": "solid",
            "load_param": "P_load",
            "spec": spec.model_dump(),
            "geometry": {
                "length_m": spec.length_m,
                "width_m": spec.width_m,
                "short_span_m": min(spec.length_m, spec.width_m),
                "laminate_thickness_m": th["t_laminate_m"],
                "frame_height_m": hf,
                "frame_flange_width_m": wf,
                "clamp_x_range_m": [x_c0, x_c1],
                "clamp_y_range_m": [ly_in, ly_q],
                "loaded_area_quarter_m2": area_q,
                "total_mass_quarter_kg": mass_q,
                "z_top_m": th["t_laminate_m"],
                "D_eff_N_m": clt["D_eff_N_m"],
                "areal_mass_kg_m2": clt["areal_mass_kg_m2"],
            },
            "roles": {
                "glass_domains": glass_doms,
                "encapsulant_domains": enc_doms,
                "silicon_domains": si_doms,
                "rear_domains": rear_doms,
                "frame_domains": frame_doms,
                "loaded_boundaries": zmax_ids,
                "support_boundaries": support_ids,
                "symmetry_boundaries": sorted(set(xmin_ids) | set(ymin_ids)),
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_pv_module(
    backend: ComsolBackend,
    topology: str,
    name: str | None = None,
    spec: dict[str, Any] | PvModuleSpec | None = None,
) -> dict[str, Any]:
    """Build and swept-mesh a parametric 3D PV module mechanical load model."""
    if topology not in SUPPORTED_PV_TOPOLOGIES:
        return err_response(
            f"Unsupported PV module topology '{topology}'. "
            f"Choose one of {list(SUPPORTED_PV_TOPOLOGIES)}."
        )
    try:
        parsed = (
            spec
            if isinstance(spec, PvModuleSpec)
            else PvModuleSpec.model_validate(spec or {})
        )
    except ValidationError as exc:
        return err_response(f"Invalid PV module params: {exc}")

    default_names = {
        "pv_glass_plate_3d": "PV_GlassPlate_3D",
        "pv_laminate_3d": "PV_Laminate_3D",
        "pv_framed_3d": "PV_Framed_3D",
    }
    model_name = (name or default_names[topology]).strip() or default_names[topology]

    try:
        if topology == "pv_glass_plate_3d":
            model_id, meta = _build_pv_glass_plate_3d(backend, model_name, parsed)
        elif topology == "pv_laminate_3d":
            model_id, meta = _build_pv_laminate_3d(backend, model_name, parsed)
        else:
            model_id, meta = _build_pv_framed_3d(backend, model_name, parsed)
    except Exception as exc:
        return err_response(f"Failed to build PV module '{topology}': {exc}")

    backend.set_pv_module_meta(model_id, meta)
    tree = backend.get_model_tree(model_id)
    blocking, preflight_warnings = run_preflight(tree)
    payload = {
        "model_id": model_id,
        "topology": topology,
        "dim": meta["dim"],
        "physics_tag": meta["physics_tag"],
        "load_param": meta["load_param"],
        "module_type": parsed.module_type,
        "support_mode": parsed.support_mode,
        "geometric_nonlinearity": parsed.geometric_nonlinearity,
        "geometry": meta["geometry"],
        "roles": meta["roles"],
        "mesh_elements": tree.get("mesh", {}).get("num_elements"),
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
            f"Call pv_module_analyze(model_id='{model_id}', "
            "pressures_Pa=[600, 1200, 2400, 3600, 5400], include_eigenfrequency=True) "
            "to run an IEC 61215 nonlinear mechanical load sweep, layer stress check, and modal analysis."
        ],
    )


def _plot_pv_load_deflection(
    rows: list[dict[str, Any]],
    meta: dict[str, Any],
    out_png: Path,
) -> None:
    ps = np.array([row["pressure_Pa"] for row in rows], dtype=float)
    ws = np.array([row["max_deflection_mm"] for row in rows], dtype=float)
    gl_s = np.array([row["glass_sp1_MPa"] for row in rows], dtype=float)
    si_s = np.array([row["silicon_sp1_MPa"] for row in rows], dtype=float)
    fr_s = np.array([row["frame_mises_MPa"] for row in rows], dtype=float)

    spec = meta.get("spec") or {}
    order = np.argsort(ps)
    ps, ws, gl_s, si_s, fr_s = ps[order], ws[order], gl_s[order], si_s[order], fr_s[order]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.2, 4.4), dpi=180, facecolor="#ffffff")
    try:
        ax1.set_facecolor("#fbfcfe")
        ax1.plot(ps, ws, marker="o", linewidth=2.2, color="#1d4ed8", label="COMSOL 3D FEA")
        # Linear small-strain tangent from smallest nonzero positive load if nonlinear
        pos_idx = np.where(ps > 0.0)[0]
        if pos_idx.size >= 2 and bool(spec.get("geometric_nonlinearity", True)):
            p0 = ps[pos_idx[0]]
            w0 = ws[pos_idx[0]]
            if p0 > 0.0:
                ax1.plot(
                    ps[pos_idx],
                    w0 * (ps[pos_idx] / p0),
                    linestyle="--",
                    linewidth=1.5,
                    color="#94a3b8",
                    label="Linear extrapolation",
                )
        ax1.axvline(2400.0, color="#0f766e", linestyle=":", linewidth=1.3, label="IEC 61215 wind (2400 Pa)")
        ax1.axvline(5400.0, color="#dc2626", linestyle=":", linewidth=1.3, label="IEC 61215 snow (5400 Pa)")
        ax1.set_xlabel("Applied Surface Load [Pa]", fontsize=10, color="#0f172a")
        ax1.set_ylabel("Peak Out-of-Plane Deflection |w| [mm]", fontsize=10, color="#0f172a")
        ax1.set_title("Load–Deflection Response", fontsize=11, fontweight="bold", color="#0f172a")
        ax1.grid(True, linestyle="--", alpha=0.35, color="#cbd5e1")
        ax1.legend(loc="best", fontsize=8.2, frameon=True, facecolor="#ffffff")

        ax2.set_facecolor("#fbfcfe")
        ax2.plot(ps, gl_s, marker="o", linewidth=2.1, color="#0284c7", label="Front Glass σ₁")
        if np.any(si_s > 0.0):
            ax2.plot(ps, si_s, marker="s", linewidth=2.1, color="#7c3aed", label="Silicon Cell σ₁")
        if np.any(fr_s > 0.0):
            ax2.plot(ps, fr_s, marker="^", linewidth=2.1, color="#ea580c", label="Al 6063 Frame von Mises")
        gl_allow = float(spec.get("glass_allowable_stress_MPa", 90.0))
        ax2.axhline(gl_allow, color="#0284c7", linestyle="--", linewidth=1.2, alpha=0.75, label=f"Glass limit ({gl_allow:g} MPa)")
        if np.any(si_s > 0.0):
            si_allow = float(spec.get("silicon_allowable_stress_MPa", 130.0))
            ax2.axhline(si_allow, color="#7c3aed", linestyle="--", linewidth=1.2, alpha=0.75, label=f"Si limit ({si_allow:g} MPa)")
        ax2.set_xlabel("Applied Surface Load [Pa]", fontsize=10, color="#0f172a")
        ax2.set_ylabel("Layer Peak Stress [MPa]", fontsize=10, color="#0f172a")
        ax2.set_title("Layer-Wise Peak Stress & Margins", fontsize=11, fontweight="bold", color="#0f172a")
        ax2.grid(True, linestyle="--", alpha=0.35, color="#cbd5e1")
        ax2.legend(loc="best", fontsize=8.0, frameon=True, facecolor="#ffffff")

        fig.suptitle(
            f"PV Module Mechanical Load ({meta.get('topology', 'pv_module')}) — "
            f"{'Geometrically Nonlinear' if spec.get('geometric_nonlinearity', True) else 'Linear Small-Strain'}",
            fontsize=12,
            fontweight="bold",
            color="#0f172a",
        )
        fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.94))
        fig.savefig(out_png, dpi=180, facecolor="#ffffff")
    finally:
        plt.close(fig)


def _mirror_quarter_field(
    xy: np.ndarray, vals: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mirror a quarter-symmetry (x >= 0, y >= 0) field into the full module footprint."""
    xs, ys = xy[:, 0], xy[:, 1]
    all_x = np.concatenate([xs, -xs, xs, -xs])
    all_y = np.concatenate([ys, ys, -ys, -ys])
    all_v = np.concatenate([vals, vals, vals, vals])
    # Deduplicate symmetry-axis nodes for clean Delaunay triangulation
    pts = np.round(np.column_stack([all_x, all_y]), decimals=6)
    _, uniq_idx = np.unique(pts, axis=0, return_index=True)
    return all_x[uniq_idx], all_y[uniq_idx], all_v[uniq_idx]


def _plot_pv_dashboard(
    rows: list[dict[str, Any]],
    meta: dict[str, Any],
    w_csv_path: Path | None,
    sp1_csv_path: Path | None,
    modal_freqs_Hz: list[float] | None,
    out_png: Path,
) -> None:
    """Render a light-theme 4-panel PV mechanical load engineering dashboard."""
    geom = meta.get("geometry") or {}
    spec = meta.get("spec") or {}
    z_top = float(geom.get("z_top_m", 0.0032))
    last_row = rows[-1]

    def _load_csv(csv_path: Path | None) -> np.ndarray | None:
        if csv_path is None or not csv_path.exists():
            return None
        data = np.loadtxt(csv_path, delimiter=",", skiprows=1)
        if data.ndim == 1:
            data = data[None, :]
        if data.shape[1] < 4:
            return None
        return data

    w_raw = _load_csv(w_csv_path)
    s_raw = _load_csv(sp1_csv_path)

    top_w: tuple[np.ndarray, np.ndarray] | None = None
    top_s: tuple[np.ndarray, np.ndarray] | None = None
    top_mask: np.ndarray | None = None
    if w_raw is not None:
        finite_w = np.isfinite(w_raw[:, 3])
        z_raw = w_raw[:, 2]
        # Under geometric nonlinearity COMSOL evaluates deformed spatial z = Z + w;
        # recover material-frame Z = z - w_m and pick whichever matches more top-glass nodes.
        z_mat = z_raw - w_raw[:, 3] * 1e-3
        tol = max(abs(z_top) * 0.08, 1.5e-4)
        mask_raw = finite_w & (np.abs(z_raw - z_top) <= tol)
        mask_mat = finite_w & (np.abs(z_mat - z_top) <= tol)
        top_mask = mask_mat if int(np.sum(mask_mat)) >= int(np.sum(mask_raw)) else mask_raw
        if int(np.sum(top_mask)) < 6:
            z_best = z_mat if int(np.sum(mask_mat)) >= int(np.sum(mask_raw)) else z_raw
            z_hi = float(np.nanmax(z_best[finite_w])) if np.any(finite_w) else z_top
            top_mask = finite_w & (np.abs(z_best - z_hi) <= tol)
        if int(np.sum(top_mask)) >= 6:
            top_w = (w_raw[top_mask, :2], w_raw[top_mask, 3])
        elif np.any(finite_w):
            top_w = (w_raw[finite_w, :2], w_raw[finite_w, 3])

    if s_raw is not None:
        finite_s = np.isfinite(s_raw[:, 3])
        sub_s = s_raw[finite_s]
        if sub_s.shape[0] >= 6:
            # Collapse through-thickness laminate/frame columns into peak tensile stress envelope per (x, y)
            # (handles deformed spatial coordinates and discontinuous stress node duplication cleanly).
            col_map: dict[tuple[int, int], tuple[float, float, float]] = {}
            for row_s in sub_s:
                x_v, y_v, _z_v, val_v = float(row_s[0]), float(row_s[1]), float(row_s[2]), float(row_s[3])
                key_xy = (round(x_v * 500.0), round(y_v * 500.0))
                prev = col_map.get(key_xy)
                if prev is None or val_v > prev[2]:
                    col_map[key_xy] = (x_v, y_v, val_v)
            if len(col_map) >= 6:
                arr_col = np.array(list(col_map.values()), dtype=float)
                top_s = (arr_col[:, :2], arr_col[:, 2])
            else:
                top_s = (sub_s[:, :2], sub_s[:, 3])

    fig, axes = plt.subplots(2, 2, figsize=(12.8, 8.6), dpi=180, facecolor="#ffffff")
    try:
        # Panel 1: Full-module mirrored deflection contour
        ax_w = axes[0, 0]
        ax_w.set_facecolor("#fbfcfe")
        if top_w is not None:
            mx, my, mv = _mirror_quarter_field(top_w[0], top_w[1])
            tri = Triangulation(mx, my)
            tcf = ax_w.tricontourf(tri, mv, levels=28, cmap="coolwarm")
            ax_w.tricontour(tri, mv, levels=8, colors="#334155", linewidths=0.55, alpha=0.5)
            cbar = fig.colorbar(tcf, ax=ax_w, fraction=0.038, pad=0.035)
            cbar.set_label("Deflection w [mm]", fontsize=8.8)
            ax_w.set_aspect("equal", adjustable="box")
            if "clamp_x_range_m" in geom and "clamp_y_range_m" in geom:
                cx0, cx1 = geom["clamp_x_range_m"]
                cy0, cy1 = geom["clamp_y_range_m"]
                for sx in (-1.0, 1.0):
                    for sy in (-1.0, 1.0):
                        rx = [sx * cx0, sx * cx1, sx * cx1, sx * cx0, sx * cx0]
                        ry = [sy * cy0, sy * cy0, sy * cy1, sy * cy1, sy * cy0]
                        ax_w.plot(rx, ry, color="#0f172a", linewidth=1.6)
        ax_w.set_xlabel("x [m]", fontsize=9)
        ax_w.set_ylabel("y [m]", fontsize=9)
        ax_w.set_title(
            f"Deflection w at {last_row['pressure_Pa']:g} Pa (|w|max = {last_row['max_deflection_mm']:.2f} mm)",
            fontsize=9.8,
            fontweight="bold",
            color="#0f172a",
            pad=8,
        )

        # Panel 2: Full-module mirrored top-surface first principal stress
        ax_s = axes[0, 1]
        ax_s.set_facecolor("#fbfcfe")
        if top_s is not None:
            mx, my, mv = _mirror_quarter_field(top_s[0], top_s[1])
            tri = Triangulation(mx, my)
            tcf = ax_s.tricontourf(tri, mv, levels=28, cmap="YlOrRd")
            ax_s.tricontour(tri, mv, levels=8, colors="#475569", linewidths=0.5, alpha=0.45)
            cbar = fig.colorbar(tcf, ax=ax_s, fraction=0.038, pad=0.035)
            cbar.set_label("First Principal Stress σ₁ [MPa]", fontsize=8.8)
            ax_s.set_aspect("equal", adjustable="box")
        ax_s.set_xlabel("x [m]", fontsize=9)
        ax_s.set_ylabel("y [m]", fontsize=9)
        ax_s.set_title(
            f"Through-Thickness Peak σ₁ Envelope (Glass = {last_row['glass_sp1_MPa']:.2f} MPa)",
            fontsize=9.6,
            fontweight="bold",
            color="#0f172a",
            pad=8,
        )

        # Panel 3: Load-deflection & layer stress curve
        ax_c = axes[1, 0]
        ax_c.set_facecolor("#fbfcfe")
        ps = np.array([r["pressure_Pa"] for r in rows], dtype=float)
        ws = np.array([r["max_deflection_mm"] for r in rows], dtype=float)
        gl = np.array([r["glass_sp1_MPa"] for r in rows], dtype=float)
        si = np.array([r["silicon_sp1_MPa"] for r in rows], dtype=float)
        order = np.argsort(ps)
        ps, ws, gl, si = ps[order], ws[order], gl[order], si[order]
        l1 = ax_c.plot(ps, ws, marker="o", linewidth=2.1, color="#1d4ed8", label="|w|_max [mm]")
        ax_c.set_xlabel("Applied Pressure [Pa]", fontsize=9)
        ax_c.set_ylabel("Max Deflection [mm]", fontsize=9, color="#1d4ed8")
        ax_c.grid(True, linestyle="--", alpha=0.35, color="#cbd5e1")
        ax_c2 = ax_c.twinx()
        l2 = ax_c2.plot(ps, gl, marker="s", linestyle="--", linewidth=1.9, color="#0284c7", label="Glass σ₁ [MPa]")
        lines = l1 + l2
        if np.any(si > 0.0):
            l3 = ax_c2.plot(ps, si, marker="^", linestyle="-.", linewidth=1.9, color="#7c3aed", label="Si Cell σ₁ [MPa]")
            lines = lines + l3
        ax_c2.set_ylabel("Layer Peak σ₁ [MPa]", fontsize=9, color="#475569")
        ax_c.legend(
            lines,
            [ln.get_label() for ln in lines],
            loc="upper center" if float(np.min(ps)) < 0.0 else "upper left",
            fontsize=8.0,
            frameon=True,
            facecolor="#ffffff",
        )
        ax_c.set_title("IEC 61215 Load Sweep Response", fontsize=10.0, fontweight="bold", color="#0f172a", pad=8)

        # Panel 4: Layer safety factors + modal eigenfrequencies
        ax_m = axes[1, 1]
        ax_m.set_facecolor("#fbfcfe")
        labels: list[str] = ["Front Glass\n(σ₁)"]
        vals_sf: list[float] = [float(last_row.get("glass_safety_factor") or 0.0)]
        colors: list[str] = ["#0284c7"]
        if last_row.get("silicon_safety_factor") is not None:
            labels.append("Silicon Cell\n(σ₁)")
            vals_sf.append(float(last_row["silicon_safety_factor"]))
            colors.append("#7c3aed")
        if last_row.get("frame_safety_factor") is not None:
            labels.append("Al 6063 Frame\n(von Mises)")
            vals_sf.append(float(last_row["frame_safety_factor"]))
            colors.append("#ea580c")
        x_pos = np.arange(len(labels))
        bars = ax_m.bar(x_pos, vals_sf, width=0.50, color=colors, edgecolor="#0f172a", linewidth=0.8)
        ax_m.axhline(1.0, color="#dc2626", linestyle="--", linewidth=1.4, label="Allowable Limit (SF = 1.0)")
        max_sf_val = max(vals_sf, default=2.0)
        for bar, sfv in zip(bars, vals_sf, strict=False):
            ax_m.text(
                bar.get_x() + bar.get_width() / 2.0,
                sfv + max_sf_val * 0.04,
                f"{sfv:.2f}×",
                ha="center",
                va="bottom",
                fontsize=9.2,
                fontweight="bold",
                color="#0f172a",
                bbox={"facecolor": "#ffffff", "edgecolor": "none", "alpha": 0.85, "pad": 1.2},
            )
        ax_m.set_xticks(x_pos)
        ax_m.set_xticklabels(labels, fontsize=8.8)
        ax_m.set_ylabel("Structural Safety Factor (Allowable / Peak)", fontsize=9)
        ax_m.set_ylim(0.0, max(max_sf_val * 1.42, 1.8))
        ax_m.grid(True, axis="y", linestyle="--", alpha=0.35, color="#cbd5e1")
        ax_m.legend(loc="upper right", fontsize=8.0, frameon=True, facecolor="#ffffff")
        if modal_freqs_Hz:
            mode_txt = "Eigenmodes: " + ", ".join(f"f{i + 1}={f:.1f} Hz" for i, f in enumerate(modal_freqs_Hz[:4]))
            ax_m.text(
                0.02,
                0.86,
                mode_txt,
                transform=ax_m.transAxes,
                va="top",
                ha="left",
                fontsize=7.9,
                color="#0f172a",
                bbox={"boxstyle": "round,pad=0.3", "facecolor": "#f1f5f9", "edgecolor": "#cbd5e1"},
            )
        ax_m.set_title(
            f"Safety Margins at {last_row['pressure_Pa']:g} Pa (dF/F = {last_row['force_balance_rel_error']:.2e})",
            fontsize=9.8,
            fontweight="bold",
            color="#0f172a",
            pad=8,
        )

        fig.suptitle(
            f"PV Module Mechanical Load Dashboard — {meta.get('topology', 'pv_module')} "
            f"({spec.get('length_m', 2.0):g}×{spec.get('width_m', 1.0):g} m, "
            f"{spec.get('module_type', 'glass_backsheet')}, {spec.get('support_mode', 'fixed_edges')})",
            fontsize=12.0,
            fontweight="bold",
            color="#0f172a",
        )
        fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.94), w_pad=2.4, h_pad=2.0)
        fig.savefig(out_png, dpi=180, facecolor="#ffffff")
    finally:
        plt.close(fig)


def analyze_pv_module(
    backend: ComsolBackend,
    model_id: str,
    *,
    pressures_Pa: list[float] | None = None,
    include_eigenfrequency: bool = False,
    num_modes: int = 4,
    study_tag: str = "std1",
    output_dir: str | None = None,
    export_dashboard: bool = True,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve a PV module load sweep, verify force balance & layer safety factors, and export artifacts."""
    try:
        meta = backend.get_pv_module_meta(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")
    if meta is None:
        return err_response(
            f"Model '{model_id}' was not created by pv_module_build; call pv_module_build first."
        )

    spec_dict = dict(meta["spec"])
    spec = PvModuleSpec.model_validate(spec_dict)
    topo = str(meta["topology"])
    geom = dict(meta["geometry"])
    roles = dict(meta["roles"])
    load_param = str(meta.get("load_param", "P_load"))
    geom_nl = bool(spec.geometric_nonlinearity)

    if pressures_Pa is None:
        sweep_pressures = [float(spec.pressure_Pa)]
    else:
        if not pressures_Pa:
            return err_response("'pressures_Pa' cannot be empty when provided.")
        sweep_pressures = []
        for p in pressures_Pa:
            if isinstance(p, bool) or not math.isfinite(float(p)):
                return err_response(f"Invalid pressure value {p!r}; expected finite numbers in Pa.")
            sweep_pressures.append(float(p))

    out_root: Path | None = None
    validated_targets: dict[str, Path] = {}
    if output_dir is not None:
        try:
            raw_dir = Path(output_dir)
            validated_targets["csv"] = validate_file_path(
                str(raw_dir / "pv_load_summary.csv"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".csv"},
                must_exist=False,
            )
            validated_targets["curve_png"] = validate_file_path(
                str(raw_dir / "pv_load_deflection.png"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".png"},
                must_exist=False,
            )
            validated_targets["dashboard_png"] = validate_file_path(
                str(raw_dir / "pv_module_dashboard.png"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".png"},
                must_exist=False,
            )
            validated_targets["script"] = validate_file_path(
                str(raw_dir / "reproduce_pv_module.py"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".py"},
                must_exist=False,
            )
            out_root = validated_targets["csv"].parent
            out_root.mkdir(parents=True, exist_ok=True)
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

    try:
        if len(sweep_pressures) == 1:
            _unwrap(
                backend.param_set(model_id, {load_param: f"{sweep_pressures[0]:g} [Pa]"}),
                "param_set(P_load)",
            )
            # Re-solve without rebuilding geometry when only load parameter changes
            # Note: param_set invalidates geometry/mesh in ComsolBackend; rebuild if needed
            tree_check = backend.get_model_tree(model_id)
            if not tree_check.get("geometry", {}).get("built"):
                _unwrap(backend.geom_build(model_id), "geom_build")
            if not tree_check.get("mesh", {}).get("built"):
                hmax_m = spec.in_plane_hmax_m or max(min(spec.length_m, spec.width_m) / 14.0, 0.05)
                sw_layers = max(spec.sweep_layers, 2) if topo == "pv_glass_plate_3d" else spec.sweep_layers
                _unwrap(
                    backend.mesh_build(
                        model_id,
                        hmax=f"{hmax_m:g} [m]",
                        method="swept",
                        source_faces=roles["loaded_boundaries"],
                        sweep_layers=sw_layers,
                    ),
                    "mesh_build(swept)",
                )
            solve_data = _unwrap(
                backend.study_solve(
                    model_id,
                    study_tag=study_tag,
                    study_type="Stationary",
                    geometric_nonlinearity=geom_nl,
                ),
                "study_solve",
            )
        else:
            solve_data = _unwrap(
                backend.study_solve(
                    model_id,
                    study_tag=study_tag,
                    study_type="Stationary",
                    auxiliary_sweep={
                        "param": load_param,
                        "values": sweep_pressures,
                        "unit": "Pa",
                        "continuation": "last",
                    },
                    geometric_nonlinearity=geom_nl,
                ),
                "study_solve(auxiliary_sweep)",
            )
    except Exception as exc:
        return err_response(f"PV module solve failed: {exc}")

    n_pts = len(sweep_pressures)
    glass_doms: list[int] = [int(x) for x in roles["glass_domains"]]
    si_doms: list[int] = [int(x) for x in roles.get("silicon_domains") or []]
    rear_doms: list[int] = [int(x) for x in roles.get("rear_domains") or []]
    frame_doms: list[int] = [int(x) for x in roles.get("frame_domains") or []]
    support_bnds: list[int] = [int(x) for x in roles["support_boundaries"]]

    # Batch post-processing coalescing when running on remote BatchBackend
    prefetch_fn = getattr(backend, "prefetch_postprocess", None)
    if callable(prefetch_fn):
        integ_reqs: list[dict[str, Any]] = [
            {"expr": "w", "operation": "min", "entity_dim": 3, "unit": "mm"},
            {"expr": "w", "operation": "max", "entity_dim": 3, "unit": "mm"},
            {
                "expr": "solid.sp1",
                "operation": "max",
                "entity_dim": 3,
                "unit": "MPa",
                "selection_mode": "entities",
                "entities": glass_doms,
            },
            {
                "expr": "solid.mises",
                "operation": "max",
                "entity_dim": 3,
                "unit": "MPa",
                "selection_mode": "entities",
                "entities": glass_doms,
            },
            {
                "expr": "solid.RFz",
                "operation": "integral",
                "entity_dim": 2,
                "unit": "N",
                "selection_mode": "entities",
                "entities": support_bnds,
            },
        ]
        if si_doms:
            integ_reqs.append(
                {
                    "expr": "solid.sp1",
                    "operation": "max",
                    "entity_dim": 3,
                    "unit": "MPa",
                    "selection_mode": "entities",
                    "entities": si_doms,
                }
            )
            integ_reqs.append(
                {
                    "expr": "solid.mises",
                    "operation": "max",
                    "entity_dim": 3,
                    "unit": "MPa",
                    "selection_mode": "entities",
                    "entities": si_doms,
                }
            )
        if rear_doms:
            integ_reqs.append(
                {
                    "expr": "solid.sp1",
                    "operation": "max",
                    "entity_dim": 3,
                    "unit": "MPa",
                    "selection_mode": "entities",
                    "entities": rear_doms,
                }
            )
        if frame_doms:
            integ_reqs.append(
                {
                    "expr": "solid.mises",
                    "operation": "max",
                    "entity_dim": 3,
                    "unit": "MPa",
                    "selection_mode": "entities",
                    "entities": frame_doms,
                }
            )
        eval_reqs: list[dict[str, Any]] = []
        if out_root is not None and export_dashboard:
            eval_reqs.extend(
                [
                    {"expr": "w", "unit": "mm", "solution_index": n_pts},
                    {"expr": "solid.sp1", "unit": "MPa", "solution_index": n_pts},
                ]
            )
        prefetch_fn(model_id, evaluations=eval_reqs, integrations=integ_reqs)

    try:
        w_min_s = _extract_series(
            _unwrap(
                backend.field_integrate(model_id, "w", operation="min", entity_dim=3, unit="mm"),
                "field_integrate(min w)",
            ),
            n_pts,
        )
        w_max_s = _extract_series(
            _unwrap(
                backend.field_integrate(model_id, "w", operation="max", entity_dim=3, unit="mm"),
                "field_integrate(max w)",
            ),
            n_pts,
        )
        gl_sp1_s = _extract_series(
            _unwrap(
                backend.field_integrate(
                    model_id,
                    "solid.sp1",
                    operation="max",
                    entity_dim=3,
                    unit="MPa",
                    selection_mode="entities",
                    entities=glass_doms,
                ),
                "field_integrate(glass sp1)",
            ),
            n_pts,
        )
        gl_mises_s = _extract_series(
            _unwrap(
                backend.field_integrate(
                    model_id,
                    "solid.mises",
                    operation="max",
                    entity_dim=3,
                    unit="MPa",
                    selection_mode="entities",
                    entities=glass_doms,
                ),
                "field_integrate(glass mises)",
            ),
            n_pts,
        )
        rfz_s = _extract_series(
            _unwrap(
                backend.field_integrate(
                    model_id,
                    "solid.RFz",
                    operation="integral",
                    entity_dim=2,
                    unit="N",
                    selection_mode="entities",
                    entities=support_bnds,
                ),
                "field_integrate(RFz)",
            ),
            n_pts,
        )
        if si_doms:
            si_sp1_s = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.sp1",
                        operation="max",
                        entity_dim=3,
                        unit="MPa",
                        selection_mode="entities",
                        entities=si_doms,
                    ),
                    "field_integrate(si sp1)",
                ),
                n_pts,
            )
            si_mises_s = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.mises",
                        operation="max",
                        entity_dim=3,
                        unit="MPa",
                        selection_mode="entities",
                        entities=si_doms,
                    ),
                    "field_integrate(si mises)",
                ),
                n_pts,
            )
        else:
            si_sp1_s = [0.0] * n_pts
            si_mises_s = [0.0] * n_pts

        if rear_doms:
            rear_sp1_s = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.sp1",
                        operation="max",
                        entity_dim=3,
                        unit="MPa",
                        selection_mode="entities",
                        entities=rear_doms,
                    ),
                    "field_integrate(rear sp1)",
                ),
                n_pts,
            )
        else:
            rear_sp1_s = [0.0] * n_pts

        if frame_doms:
            frame_mises_s = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "solid.mises",
                        operation="max",
                        entity_dim=3,
                        unit="MPa",
                        selection_mode="entities",
                        entities=frame_doms,
                    ),
                    "field_integrate(frame mises)",
                ),
                n_pts,
            )
        else:
            frame_mises_s = [0.0] * n_pts
    except Exception as exc:
        return err_response(f"Failed to extract PV mechanical load metrics: {exc}")

    # Export nodal fields for dashboard BEFORE optional eigenfrequency solve changes active study
    w_csv_path: Path | None = None
    sp1_csv_path: Path | None = None
    if out_root is not None and export_dashboard:
        w_csv_path = out_root / "_pv_w_top.csv"
        sp1_csv_path = out_root / "_pv_sp1_top.csv"
        try:
            _unwrap(
                backend.result_export(
                    model_id,
                    "w",
                    str(w_csv_path),
                    fmt="csv",
                    unit="mm",
                    solution_index=n_pts,
                ),
                "result_export(w)",
            )
            _unwrap(
                backend.result_export(
                    model_id,
                    "solid.sp1",
                    str(sp1_csv_path),
                    fmt="csv",
                    unit="MPa",
                    solution_index=n_pts,
                ),
                "result_export(solid.sp1)",
            )
        except Exception:
            w_csv_path = None
            sp1_csv_path = None

    # Optional modal / eigenfrequency study
    modal_freqs_Hz: list[float] | None = None
    modal_study_tag: str | None = None
    if include_eigenfrequency:
        modal_study_tag = f"{study_tag}_eig"
        try:
            _unwrap(
                backend.study_solve(
                    model_id,
                    study_tag=modal_study_tag,
                    study_type="Eigenfrequency",
                    step_params={"neigsactive": True, "neigs": max(int(num_modes), 1)},
                ),
                "study_solve(Eigenfrequency)",
            )
            eig_res = _unwrap(
                backend.field_integrate(
                    model_id,
                    "freq",
                    operation="global",
                    unit="Hz",
                ),
                "field_integrate(freq)",
            )
            raw_freqs = [float(v) for v in (eig_res.get("values") or [eig_res.get("value", 0.0)])]
            modal_freqs_Hz = sorted(f for f in raw_freqs if math.isfinite(f) and f > 0.0)
        except Exception as exc:
            return err_response(f"PV modal eigenfrequency solve failed: {exc}")

    area_q = float(geom["loaded_area_quarter_m2"])
    mass_q = float(geom["total_mass_quarter_kg"])
    short_span_mm = float(geom["short_span_m"]) * 1e3
    rows: list[dict[str, Any]] = []
    max_fb_err = 0.0
    max_navier_err: float | None = None

    for idx, p_pa in enumerate(sweep_pressures):
        w_min = w_min_s[idx]
        w_max = w_max_s[idx]
        w_abs = max(abs(w_min), abs(w_max))
        span_ratio = short_span_mm / w_abs if w_abs > 1e-9 else float("inf")
        applied_q_N = p_pa * area_q + (mass_q * GRAVITY_M_S2 if spec.include_gravity else 0.0)
        rfz_q_N = rfz_s[idx]
        fb_rel = abs(rfz_q_N - applied_q_N) / max(abs(applied_q_N), 1.0)
        max_fb_err = max(max_fb_err, fb_rel)

        gl_sp1 = gl_sp1_s[idx]
        si_sp1 = si_sp1_s[idx]
        fr_mises = frame_mises_s[idx]

        gl_sf = spec.glass_allowable_stress_MPa / gl_sp1 if gl_sp1 > 1e-9 else 999.0
        si_sf = (
            (spec.silicon_allowable_stress_MPa / si_sp1 if si_sp1 > 1e-9 else 999.0)
            if si_doms
            else None
        )
        fr_sf = (
            (spec.frame_yield_stress_MPa / fr_mises if fr_mises > 1e-9 else 999.0)
            if frame_doms
            else None
        )
        active_sfs = [sf for sf in (gl_sf, si_sf, fr_sf) if sf is not None]
        min_sf = min(active_sfs) if active_sfs else gl_sf

        nav_w_mm: float | None = None
        nav_rel_err: float | None = None
        if (
            topo == "pv_glass_plate_3d"
            and spec.support_mode == "simply_supported"
            and not geom_nl
            and not spec.include_gravity
            and abs(p_pa) > 0.0
        ):
            nav = solve_navier_plate_analytical(
                p_pa,
                spec.length_m,
                spec.width_m,
                float(geom["laminate_thickness_m"]),
            )
            nav_w_mm = abs(float(nav["w_center_mm"]))
            nav_rel_err = abs(w_abs - nav_w_mm) / max(nav_w_mm, 1e-12)
            max_navier_err = (
                nav_rel_err if max_navier_err is None else max(max_navier_err, nav_rel_err)
            )

        rows.append(
            {
                "pressure_Pa": p_pa,
                "w_min_mm": w_min,
                "w_max_mm": w_max,
                "max_deflection_mm": w_abs,
                "span_deflection_ratio": span_ratio,
                "glass_sp1_MPa": gl_sp1,
                "glass_mises_MPa": gl_mises_s[idx],
                "silicon_sp1_MPa": si_sp1,
                "silicon_mises_MPa": si_mises_s[idx],
                "rear_sp1_MPa": rear_sp1_s[idx],
                "frame_mises_MPa": fr_mises,
                "applied_force_quarter_N": applied_q_N,
                "reaction_force_quarter_N": rfz_q_N,
                "force_balance_rel_error": fb_rel,
                "glass_safety_factor": gl_sf,
                "silicon_safety_factor": si_sf,
                "frame_safety_factor": fr_sf,
                "min_safety_factor": min_sf,
                "navier_w_mm": nav_w_mm,
                "navier_rel_error": nav_rel_err,
            }
        )

    fb_passed = max_fb_err <= 1e-2
    checks: dict[str, Any] = {
        "max_force_balance_rel_error": max_fb_err,
        "force_balance_passed": fb_passed,
        "all_safety_factors_above_1": all(r["min_safety_factor"] >= 1.0 for r in rows),
        "min_safety_factor": min(r["min_safety_factor"] for r in rows),
        "passed": fb_passed,
    }
    if max_navier_err is not None:
        checks["max_navier_deflection_rel_error"] = max_navier_err
        checks["navier_benchmark_passed"] = max_navier_err <= 0.02
        checks["passed"] = checks["passed"] and checks["navier_benchmark_passed"]
    if modal_freqs_Hz:
        checks["fundamental_frequency_Hz"] = modal_freqs_Hz[0]
        checks["iec62782_dynamic_clearance_ok"] = modal_freqs_Hz[0] >= 5.0

    artifacts: dict[str, Any] = {}
    if out_root is not None:
        csv_path = out_root / "pv_load_summary.csv"
        fieldnames = list(rows[0].keys())
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        artifacts["summary_csv"] = str(csv_path)
        artifacts["summary_csv_sha256"] = file_sha256(csv_path)

        curve_png = out_root / "pv_load_deflection.png"
        _plot_pv_load_deflection(rows, meta, curve_png)
        artifacts["load_deflection_png"] = str(curve_png)
        artifacts["load_deflection_png_sha256"] = file_sha256(curve_png)

        if export_dashboard:
            dash_png = out_root / "pv_module_dashboard.png"
            _plot_pv_dashboard(rows, meta, w_csv_path, sp1_csv_path, modal_freqs_Hz, dash_png)
            artifacts["dashboard_png"] = str(dash_png)
            artifacts["dashboard_png_sha256"] = file_sha256(dash_png)

        # Clean up temporary CSV exports
        for tmp_p in (w_csv_path, sp1_csv_path):
            if tmp_p is not None and tmp_p.exists():
                tmp_p.unlink(missing_ok=True)

        script_path = out_root / "reproduce_pv_module.py"
        script_path.write_text(backend.get_model_script(model_id), encoding="utf-8")
        artifacts["reproduce_script"] = str(script_path)
        artifacts["reproduce_script_sha256"] = file_sha256(script_path)

    peak_row = max(rows, key=lambda r: r["max_deflection_mm"])
    summary: dict[str, Any] = {
        "max_deflection_mm": peak_row["max_deflection_mm"],
        "at_pressure_Pa": peak_row["pressure_Pa"],
        "min_span_deflection_ratio": peak_row["span_deflection_ratio"],
        "peak_glass_sp1_MPa": max(r["glass_sp1_MPa"] for r in rows),
        "peak_silicon_sp1_MPa": max(r["silicon_sp1_MPa"] for r in rows) if si_doms else None,
        "peak_frame_mises_MPa": max(r["frame_mises_MPa"] for r in rows) if frame_doms else None,
        "min_safety_factor": checks["min_safety_factor"],
        "geometric_nonlinearity": geom_nl,
    }
    if modal_freqs_Hz is not None:
        summary["eigenfrequencies_Hz"] = modal_freqs_Hz

    return ok_response(
        {
            "model_id": model_id,
            "topology": topo,
            "study_tag": study_tag,
            "modal_study_tag": modal_study_tag,
            "backend": solve_data.get("backend", "unknown"),
            "rows": rows,
            "summary": summary,
            "modal_frequencies_Hz": modal_freqs_Hz,
            "verification_checks": checks,
            "artifacts": artifacts,
            "model_fingerprint": model_tree_fingerprint(backend.get_model_tree(model_id)),
        }
    )
