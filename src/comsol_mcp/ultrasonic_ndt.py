"""Parametric COMSOL 6.4 ultrasonic NDT builders, analytical checks, and native PNG exports."""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import ValidationError

from comsol_mcp.backends.postprocess import file_sha256, model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import UltrasonicNdtSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

SUPPORTED_UT_TOPOLOGIES: tuple[str, ...] = (
    "ut_pulse_echo_2d",
    "ut_angle_beam_2d",
    "ut_immersion_2d",
    "ut_lamb_dispersion_2d",
)

SPECIMEN_ELASTIC_PROPS: dict[str, dict[str, float]] = {
    "carbon_steel": {"E": 205e9, "nu": 0.29, "rho": 7850.0},
    "aluminum": {"E": 70e9, "nu": 0.33, "rho": 2700.0},
}
PMMA_CP_M_S = 2080.0
WATER_CP_M_S = 1480.0
WATER_RHO_KG_M3 = 998.0


def _unwrap(resp: dict[str, Any], action: str) -> dict[str, Any]:
    if not resp.get("ok"):
        raise RuntimeError(f"{action} failed: {'; '.join(resp.get('errors') or ['unknown error'])}")
    return dict(resp.get("data") or {})


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _tone_burst_expr(freq_Hz: float, num_cycles: int) -> str:
    """Smooth Hanning-windowed sine tone burst expression safe for COMSOL 6.4."""
    f = f"{float(freq_Hz):g}[Hz]"
    n = int(num_cycles)
    return f"sin(2*pi*{f}*t)*0.5*(1-cos(2*pi*{f}*t/{n}))*(t<{n}/{f})"


def _parse_tlist_array(tlist: str, fallback_t_end: float, fallback_steps: int) -> np.ndarray:
    m_rng = re.match(
        r"range\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)",
        (tlist or "").strip(),
    )
    if m_rng:
        def _parse_s(tok: str) -> float:
            s = tok.strip().lower()
            scale = 1.0
            if s.endswith("[us]"):
                s, scale = s[:-4], 1e-6
            elif s.endswith("[ms]"):
                s, scale = s[:-4], 1e-3
            elif s.endswith("[ns]"):
                s, scale = s[:-4], 1e-9
            elif s.endswith("[s]"):
                s = s[:-3]
            return float(s.strip()) * scale

        t0 = _parse_s(m_rng.group(1))
        dt = max(_parse_s(m_rng.group(2)), 1e-12)
        t1 = _parse_s(m_rng.group(3))
        n = max(int(round((t1 - t0) / dt)) + 1, 2)
        return np.linspace(t0, t1, n)
    return np.linspace(0.0, fallback_t_end, max(fallback_steps + 1, 2))


def solve_elastic_wave_speeds(
    youngs_modulus_Pa: float,
    poissons_ratio: float,
    density_kg_m3: float,
) -> dict[str, float]:
    """Compute isotropic P-wave, S-wave, Rayleigh wave speed, and acoustic impedance."""
    e_val = float(youngs_modulus_Pa)
    nu = float(poissons_ratio)
    rho = float(density_kg_m3)
    lam = e_val * nu / ((1.0 + nu) * (1.0 - 2.0 * nu))
    mu = e_val / (2.0 * (1.0 + nu))
    cp = math.sqrt((lam + 2.0 * mu) / rho)
    cs = math.sqrt(mu / rho)
    # Viktorov approximation for Rayleigh wave speed
    c_r = cs * (0.87 + 1.12 * nu) / (1.0 + nu)
    z_mrayl = rho * cp / 1e6
    return {
        "cp_m_s": cp,
        "cs_m_s": cs,
        "rayleigh_cR_m_s": c_r,
        "acoustic_impedance_MRayl": z_mrayl,
    }


def solve_pulse_echo_tof_analytical(
    specimen_height_m: float,
    defect_depth_m: float,
    cp_m_s: float,
    center_frequency_Hz: float,
    num_cycles: int,
    *,
    cs_m_s: float | None = None,
) -> dict[str, float]:
    """Compute exact round-trip pulse-echo times of flight and wavelengths."""
    cp = float(cp_m_s)
    f0 = float(center_frequency_Hz)
    cs = float(cs_m_s) if cs_m_s is not None else cp / 1.85
    burst_dur = float(num_cycles) / f0
    burst_peak = 0.5 * burst_dur
    flaw_tof = 2.0 * float(defect_depth_m) / cp
    bw_tof = 2.0 * float(specimen_height_m) / cp
    return {
        "burst_duration_s": burst_dur,
        "burst_peak_s": burst_peak,
        "flaw_echo_tof_s": flaw_tof,
        "flaw_peak_time_s": burst_peak + flaw_tof,
        "backwall_echo_tof_s": bw_tof,
        "backwall_peak_time_s": burst_peak + bw_tof,
        "lambda_p_m": cp / f0,
        "lambda_s_m": cs / f0,
    }


def solve_snell_angle_beam_analytical(
    wedge_angle_deg: float,
    *,
    cp_wedge_m_s: float = PMMA_CP_M_S,
    cp_solid_m_s: float = 6197.8,
    cs_solid_m_s: float = 3122.0,
) -> dict[str, Any]:
    """Compute Snell's law refraction angles and critical angles for angle-beam NDT."""
    theta_i = math.radians(float(wedge_angle_deg))
    sin_i = math.sin(theta_i)
    crit1 = math.degrees(math.asin(min(cp_wedge_m_s / cp_solid_m_s, 1.0)))
    crit2 = math.degrees(math.asin(min(cp_wedge_m_s / cs_solid_m_s, 1.0)))

    sin_p = sin_i * cp_solid_m_s / cp_wedge_m_s
    sin_s = sin_i * cs_solid_m_s / cp_wedge_m_s
    ref_p = math.degrees(math.asin(sin_p)) if sin_p < 1.0 else None
    ref_s = math.degrees(math.asin(sin_s)) if sin_s < 1.0 else None
    if ref_p is not None:
        regime = "subcritical_P_and_S"
    elif ref_s is not None:
        regime = "pure_refracted_shear"
    else:
        regime = "supercritical_evanescent_or_guided"
    return {
        "wedge_angle_deg": float(wedge_angle_deg),
        "first_critical_angle_deg": crit1,
        "second_critical_angle_deg": crit2,
        "refracted_p_angle_deg": ref_p,
        "refracted_s_angle_deg": ref_s,
        "mode_conversion_regime": regime,
    }


def solve_immersion_interface_analytical(
    water_depth_m: float,
    solid_thickness_m: float,
    *,
    cp_water_m_s: float = WATER_CP_M_S,
    rho_water: float = WATER_RHO_KG_M3,
    cp_solid_m_s: float = 6197.8,
    rho_solid: float = 2700.0,
) -> dict[str, float]:
    """Compute normal-incidence acoustic impedance, R/T coefficients, and immersion arrivals."""
    z_w = float(rho_water) * float(cp_water_m_s)
    z_s = float(rho_solid) * float(cp_solid_m_s)
    r_coeff = (z_s - z_w) / (z_s + z_w)
    t_p = 2.0 * z_s / (z_s + z_w)
    t_v = 2.0 * z_w / (z_s + z_w)
    t_int = float(water_depth_m) / float(cp_water_m_s)
    t_bw = t_int + float(solid_thickness_m) / float(cp_solid_m_s)
    return {
        "z_water_MRayl": z_w / 1e6,
        "z_solid_MRayl": z_s / 1e6,
        "reflection_coeff": r_coeff,
        "pressure_transmission_coeff": t_p,
        "velocity_transmission_coeff": t_v,
        "interface_arrival_s": t_int,
        "backwall_arrival_s": t_bw,
        "interface_echo_s": 2.0 * t_int,
    }


def _rayleigh_lamb_val(
    c_ph: float, h_half: float, omega: float, cp: float, cs: float, *, antisymmetric: bool
) -> float:
    """Evaluate Rayleigh-Lamb characteristic equation residual (real-valued branch).

    Derived directly from:
      Symmetric:     tan(q*h)/tan(p*h) = -4*k^2*p*q / (q^2 - k^2)^2
      Antisymmetric: tan(q*h)/tan(p*h) = -(q^2 - k^2)^2 / (4*k^2*p*q)
    For imaginary p = i*pa and/or q = i*qa, tan(i*x) = i*tanh(x).
    """
    k = omega / c_ph
    p_sq = (omega / cp) ** 2 - k**2
    q_sq = (omega / cs) ** 2 - k**2
    if p_sq < 0.0 and q_sq < 0.0:
        pa = math.sqrt(-p_sq)
        qa = math.sqrt(-q_sq)
        lhs = (qa**2 + k**2) ** 2
        rhs = 4.0 * k**2 * pa * qa
        th_p = math.tanh(pa * h_half)
        th_q = math.tanh(qa * h_half)
        return (lhs * th_p - rhs * th_q) if antisymmetric else (lhs * th_q - rhs * th_p)
    if p_sq < 0.0 and q_sq >= 0.0:
        pa = math.sqrt(-p_sq)
        q = math.sqrt(q_sq)
        term_sym = (q**2 - k**2) ** 2 * math.cosh(pa * h_half) * math.sin(q * h_half) - (
            4.0 * k**2 * pa * q * math.sinh(pa * h_half) * math.cos(q * h_half)
        )
        term_anti = (q**2 - k**2) ** 2 * math.sinh(pa * h_half) * math.cos(q * h_half) + (
            4.0 * k**2 * pa * q * math.cosh(pa * h_half) * math.sin(q * h_half)
        )
        return term_anti if antisymmetric else term_sym
    p = math.sqrt(max(p_sq, 0.0))
    q = math.sqrt(max(q_sq, 0.0))
    term_sym = (q**2 - k**2) ** 2 * math.cos(p * h_half) * math.sin(q * h_half) + (
        4.0 * k**2 * p * q * math.sin(p * h_half) * math.cos(q * h_half)
    )
    term_anti = (q**2 - k**2) ** 2 * math.sin(p * h_half) * math.cos(q * h_half) + (
        4.0 * k**2 * p * q * math.cos(p * h_half) * math.sin(q * h_half)
    )
    return term_anti if antisymmetric else term_sym


def _bisect_lamb_root(
    lo: float, hi: float, h_half: float, omega: float, cp: float, cs: float, *, antisymmetric: bool
) -> float | None:
    grid = np.linspace(lo, hi, 320)
    vals = [_rayleigh_lamb_val(float(c), h_half, omega, cp, cs, antisymmetric=antisymmetric) for c in grid]
    for i in range(len(grid) - 1):
        v1, v2 = vals[i], vals[i + 1]
        if not (math.isfinite(v1) and math.isfinite(v2)):
            continue
        if v1 == 0.0:
            return float(grid[i])
        if v1 * v2 < 0.0:
            a, b = float(grid[i]), float(grid[i + 1])
            fa = v1
            for _ in range(56):
                mid = 0.5 * (a + b)
                fm = _rayleigh_lamb_val(mid, h_half, omega, cp, cs, antisymmetric=antisymmetric)
                if fa * fm <= 0.0:
                    b = mid
                else:
                    a, fa = mid, fm
            return 0.5 * (a + b)
    return None


def solve_rayleigh_lamb_analytical(
    thickness_m: float,
    freq_Hz: float,
    cp_m_s: float,
    cs_m_s: float,
) -> dict[str, float | None]:
    """Solve exact Rayleigh-Lamb A0 and S0 fundamental phase velocities for an infinite plate."""
    h_half = 0.5 * float(thickness_m)
    omega = 2.0 * math.pi * float(freq_Hz)
    cp = float(cp_m_s)
    cs = float(cs_m_s)
    a0 = _bisect_lamb_root(0.15 * cs, 0.999 * cs, h_half, omega, cp, cs, antisymmetric=True)
    # S0 starts near plate wave speed c_plate = 2*cs*sqrt(1-(cs/cp)^2) and drops toward c_R
    c_plate = 2.0 * cs * math.sqrt(max(1.0 - (cs / cp) ** 2, 0.05))
    s0 = _bisect_lamb_root(0.88 * cs, min(1.02 * c_plate, 0.999 * cp), h_half, omega, cp, cs, antisymmetric=False)
    if s0 is None:
        s0 = _bisect_lamb_root(0.85 * cs, 1.35 * cp, h_half, omega, cp, cs, antisymmetric=False)
    a0_kn = (omega / a0) if a0 else None
    s0_kn = (omega / s0) if s0 else None
    wedge_deg = (
        math.degrees(math.asin(PMMA_CP_M_S / a0)) if (a0 and a0 > PMMA_CP_M_S) else None
    )
    return {
        "freq_Hz": float(freq_Hz),
        "fd_MHz_mm": (float(freq_Hz) / 1e6) * (float(thickness_m) * 1e3),
        "a0_phase_vel_m_s": a0,
        "s0_phase_vel_m_s": s0,
        "sh0_phase_vel_m_s": cs,
        "a0_kn_1_m": a0_kn,
        "s0_kn_1_m": s0_kn,
        "a0_wedge_angle_deg": wedge_deg,
    }


def _specimen_speeds(spec: UltrasonicNdtSpec) -> dict[str, float]:
    props = SPECIMEN_ELASTIC_PROPS[spec.specimen_material]
    return solve_elastic_wave_speeds(props["E"], props["nu"], props["rho"])


def _default_t_end(topo: str, spec: UltrasonicNdtSpec, sp: dict[str, float]) -> float:
    if spec.t_end_s is not None:
        return float(spec.t_end_s)
    burst_dur = spec.num_cycles / spec.center_frequency_Hz
    if topo == "ut_pulse_echo_2d":
        return float(burst_dur + 2.4 * spec.specimen_height_m / sp["cp_m_s"])
    if topo == "ut_angle_beam_2d":
        # Wedge travel + refracted shear wave to bottom & back toward crack
        wedge_path = spec.wedge_height_m / max(math.cos(math.radians(spec.wedge_angle_deg)), 0.3)
        t_wedge = wedge_path / PMMA_CP_M_S
        t_solid = 1.65 * spec.specimen_height_m / (sp["cs_m_s"] * 0.707)
        return float(burst_dur + t_wedge + t_solid)
    if topo == "ut_immersion_2d":
        return float(
            burst_dur
            + 2.3 * spec.water_depth_m / WATER_CP_M_S
            + 1.2 * spec.specimen_height_m / sp["cp_m_s"]
        )
    return 20e-6


def _mesh_hmax(spec: UltrasonicNdtSpec, lambda_min_m: float) -> tuple[str, str]:
    factor = {"coarse": 0.65, "normal": 0.48, "fine": 0.36, "finer": 0.28}[spec.mesh_preset]
    hmax = max(lambda_min_m * factor, 0.0005)
    hmin = max(0.45 * hmax, 0.0003)
    return f"{hmax:.6g} [m]", f"{hmin:.6g} [m]"


def _build_pulse_echo_2d(
    backend: ComsolBackend, name: str, spec: UltrasonicNdtSpec
) -> tuple[str, dict[str, Any]]:
    sp = _specimen_speeds(spec)
    w = spec.specimen_width_m
    h = spec.specimen_height_m
    xc = spec.defect_x_m if spec.defect_x_m is not None else 0.5 * w
    y_def = h - spec.defect_depth_m
    ap = spec.aperture_width_m
    f0 = spec.center_frequency_Hz
    n_cyc = spec.num_cycles
    burst = _tone_burst_expr(f0, n_cyc)

    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_spec": f"{w:g} [m]",
                    "H_spec": f"{h:g} [m]",
                    "f0": f"{f0:g} [Hz]",
                    "T0": "1/f0",
                    "ap_w": f"{ap:g} [m]",
                    "x_src": f"{xc:g} [m]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(model_id, "Rectangle", "r_spec", {"size": ["W_spec", "H_spec"]}),
            "geom(r_spec)",
        )
        if spec.include_defect:
            x0 = xc - 0.5 * spec.defect_length_m
            x1 = xc + 0.5 * spec.defect_length_m
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Polygon",
                    "ls_crack",
                    {
                        "type": "open",
                        "source": "vectors",
                        "x": f"{x0:g} {x1:g}",
                        "y": f"{y_def:g} {y_def:g}",
                    },
                ),
                "geom(ls_crack)",
            )
        if spec.excitation_mode == "piezo_pzt5h":
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Rectangle",
                    "r_pzt",
                    {
                        "size": [f"{ap:g}", f"{spec.piezo_thickness_m:g}"],
                        "pos": [f"{xc - 0.5 * ap:g}", f"{h:g}"],
                    },
                ),
                "geom(r_pzt)",
            )

        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        tol = 1e-5
        spec_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) < h - tol]
        pzt_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) >= h - tol]
        if not spec_doms:
            spec_doms = [int(d["id"]) for d in doms]

        insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect")
        insp_id = str(insp["inspection_id"])
        top_b, bot_b, side_b, crack_b, pzt_top_b, pzt_bot_b = [], [], [], [], [], []
        for b in insp["boundaries"]:
            bid = int(b["id"])
            xmin, xmax, ymin, ymax = (float(v) for v in b["bbox"])
            if spec.excitation_mode == "piezo_pzt5h" and ymax > h + spec.piezo_thickness_m - tol and ymin > h + spec.piezo_thickness_m - tol:
                pzt_top_b.append(bid)
            elif spec.excitation_mode == "piezo_pzt5h" and abs(ymin - h) < tol and abs(ymax - h) < tol and xmin >= xc - 0.5 * ap - tol and xmax <= xc + 0.5 * ap + tol:
                pzt_bot_b.append(bid)
            elif abs(ymin - h) < tol and abs(ymax - h) < tol:
                top_b.append(bid)
            elif abs(ymin) < tol and abs(ymax) < tol:
                bot_b.append(bid)
            elif (abs(xmax) < tol or abs(xmin - w) < tol) and ymax <= h + tol:
                side_b.append(bid)
            elif spec.include_defect and abs(ymin - y_def) < tol and abs(ymax - y_def) < tol:
                crack_b.append(bid)

        _unwrap(
            backend.material_define(
                model_id,
                "mat_spec",
                spec.specimen_material,
                {},
                preset=spec.specimen_material,
                selection_mode="entities",
                entities=spec_doms,
            ),
            "material_define(mat_spec)",
        )
        _unwrap(
            backend.physics_add(model_id, "elte", "ElasticWavesTimeExplicit"),
            "physics_add(elte)",
        )

        if spec.excitation_mode == "piezo_pzt5h" and pzt_doms:
            _unwrap(
                backend.material_define(
                    model_id,
                    "mat_pzt",
                    "PZT-5H",
                    {},
                    preset="pzt_5h",
                    selection_mode="entities",
                    entities=pzt_doms,
                ),
                "material_define(mat_pzt)",
            )
            # COMSOL 6.4 2D plane-strain PZT requires VectorBase with outofplane='1'
            _unwrap(
                backend.multiphysics_add(
                    model_id,
                    "sys_p",
                    "VectorBase",
                    options={
                        "outofplane": "1",
                        "base": [["1", "0", "0"], ["0", "0", "1"], ["0", "1", "0"]],
                        "orthonormal": "on",
                    },
                ),
                "multiphysics_add(sys_p)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "pzm1",
                    "PiezoelectricMaterialModel",
                    2,
                    {"coordinateSystem": "sys_p"},
                    selection_mode="entities",
                    entities=pzt_doms,
                ),
                "boundary_add(pzm1)",
            )
            _unwrap(
                backend.physics_add(
                    model_id,
                    "es",
                    "Electrostatics",
                    selection_mode="entities",
                    entities=pzt_doms,
                ),
                "physics_add(es)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "ccnp1",
                    "ChargeConservationPiezo",
                    2,
                    {"coordinateSystem": "sys_p"},
                    selection_mode="entities",
                    entities=pzt_doms,
                ),
                "boundary_add(ccnp1)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "gnd1",
                    "Ground",
                    1,
                    {},
                    selection_mode="entities",
                    entities=pzt_bot_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(gnd1)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "es",
                    "pot1",
                    "ElectricPotential",
                    1,
                    {"V0": f"{spec.piezo_voltage_V:g}[V]*{burst}"},
                    selection_mode="entities",
                    entities=pzt_top_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(pot1)",
            )
            _unwrap(
                backend.multiphysics_add(
                    model_id,
                    "pzete1",
                    "PiezoelectricEffectTimeExplicit",
                    options={"solid_tag": "elte", "es_tag": "es"},
                ),
                "multiphysics_add(pzete1)",
            )
        else:
            gauss_win = f"exp(-((x-{xc:g}[m])/{max(0.5 * ap, 0.002):g}[m])^2)"
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "bl1",
                    "BoundaryLoad",
                    1,
                    {
                        "forceType": "ForceArea",
                        "forceReferenceArea": [
                            "0",
                            f"-{spec.excitation_pressure_Pa:g}[Pa]*{gauss_win}*{burst}",
                            "0",
                        ],
                    },
                    selection_mode="entities",
                    entities=top_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(bl1)",
            )

        if side_b:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "lrb1",
                    "LowReflectingBoundary",
                    1,
                    {"DampingType": "PSwaves"},
                    selection_mode="entities",
                    entities=side_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(lrb1)",
            )
        if spec.include_defect and crack_b:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "frac1",
                    "Fracture",
                    1,
                    {"StiffnessType": "kPerArea", "kPerArea": "0"},
                    selection_mode="entities",
                    entities=crack_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(frac1)",
            )

        lambda_s = sp["cs_m_s"] / f0
        hmax, hmin = _mesh_hmax(spec, lambda_s)
        _unwrap(
            backend.mesh_build(model_id, preset=spec.mesh_preset, hmax=hmax, hmin=hmin),
            "mesh_build",
        )
        t_end = _default_t_end("ut_pulse_echo_2d", spec, sp)
        return model_id, {
            "topology": "ut_pulse_echo_2d",
            "dim": 2,
            "spec": spec.model_dump(),
            "wave_speeds": sp,
            "t_end_s": t_end,
            "roles": {
                "specimen_domains": spec_doms,
                "piezo_domains": pzt_doms,
                "crack_boundaries": crack_b,
                "top_boundaries": top_b,
                "bottom_boundaries": bot_b,
                "side_boundaries": side_b,
                "src_x_m": xc,
                "src_y_m": h,
                "bot_probe_xy": [xc, max(0.001, 0.03 * h)],
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_angle_beam_2d(
    backend: ComsolBackend, name: str, spec: UltrasonicNdtSpec
) -> tuple[str, dict[str, Any]]:
    sp = _specimen_speeds(spec)
    w = spec.specimen_width_m
    h = spec.specimen_height_m
    ang = math.radians(spec.wedge_angle_deg)
    ww = spec.wedge_width_m
    wh = spec.wedge_height_m
    # Place PMMA wedge on upper-left of specimen so 45 deg refracted shear wave strikes backwall near x_crack
    wx0 = 0.008
    wx1 = wx0 + ww
    # Wedge top face tilted at wedge_angle_deg from horizontal: left end lower, right end higher
    # Normal points into wedge downward-right at angle +theta from -y!
    dy = ww * math.tan(ang)
    y_wl = h + max(0.004, wh - 0.5 * dy)
    y_wr = y_wl + dy
    # Cap wedge top so it stays reasonable
    if y_wr > h + 2.5 * wh:
        scale_dy = (2.0 * wh) / max(dy, 1e-6)
        y_wr = y_wl + dy * scale_dy
    actual_ang_deg = math.degrees(math.atan2(y_wr - y_wl, wx1 - wx0))
    # Ray entry midpoint on wedge/specimen interface y=h:
    x_mid_top = 0.5 * (wx0 + wx1)
    y_mid_top = 0.5 * (y_wl + y_wr)
    x_entry = x_mid_top + (y_mid_top - h) * math.tan(math.radians(actual_ang_deg))
    snell = solve_snell_angle_beam_analytical(
        actual_ang_deg,
        cp_wedge_m_s=PMMA_CP_M_S,
        cp_solid_m_s=sp["cp_m_s"],
        cs_solid_m_s=sp["cs_m_s"],
    )
    theta_s = math.radians(snell["refracted_s_angle_deg"] or 45.0)
    x_crack = spec.crack_x_m
    if x_crack >= w - 0.003:
        x_crack = min(x_entry + h * math.tan(theta_s), w - 0.006)

    f0 = spec.center_frequency_Hz
    burst = _tone_burst_expr(f0, spec.num_cycles)
    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_spec": f"{w:g} [m]",
                    "H_spec": f"{h:g} [m]",
                    "f0": f"{f0:g} [Hz]",
                    "T0": "1/f0",
                    "theta_w": f"{actual_ang_deg:g} [deg]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(model_id, "Rectangle", "r_spec", {"size": ["W_spec", "H_spec"]}),
            "geom(r_spec)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Polygon",
                "pol_wedge",
                {
                    "type": "solid",
                    "source": "vectors",
                    "x": f"{wx0:g} {wx1:g} {wx1:g} {wx0:g}",
                    "y": f"{h:g} {h:g} {y_wr:g} {y_wl:g}",
                },
            ),
            "geom(pol_wedge)",
        )
        if spec.include_defect:
            _unwrap(
                backend.geom_add_primitive(
                    model_id,
                    "Polygon",
                    "ls_crack",
                    {
                        "type": "open",
                        "source": "vectors",
                        "x": f"{x_crack:g} {x_crack:g}",
                        "y": f"0 {spec.crack_height_m:g}",
                    },
                ),
                "geom(ls_crack)",
            )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        spec_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) < h]
        wedge_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) >= h]

        insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect")
        insp_id = str(insp["inspection_id"])
        tol = 2e-4
        tx_b, side_b, wedge_back_b, crack_b = [], [], [], []
        for b in insp["boundaries"]:
            bid = int(b["id"])
            xmin, xmax, ymin, ymax = (float(v) for v in b["bbox"])
            if ymin > h + 1e-4 and abs(xmin - wx0) < tol and abs(xmax - wx1) < tol:
                tx_b.append(bid)
            elif ymin >= h - tol and abs(xmin - wx1) < tol and abs(xmax - wx1) < tol:
                wedge_back_b.append(bid)
            elif ymin >= h - tol and abs(xmin - wx0) < tol and abs(xmax - wx0) < tol:
                wedge_back_b.append(bid)
            elif ymax <= h + tol and (abs(xmax) < tol or abs(xmin - w) < tol):
                side_b.append(bid)
            elif spec.include_defect and abs(xmin - x_crack) < tol and abs(xmax - x_crack) < tol and ymax < h - tol:
                crack_b.append(bid)

        _unwrap(
            backend.material_define(
                model_id,
                "mat_spec",
                spec.specimen_material,
                {},
                preset=spec.specimen_material,
                selection_mode="entities",
                entities=spec_doms,
            ),
            "material_define(mat_spec)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_wedge",
                "Acrylic PMMA Wedge",
                {},
                preset="acrylic_pmma",
                selection_mode="entities",
                entities=wedge_doms,
            ),
            "material_define(mat_wedge)",
        )
        _unwrap(
            backend.physics_add(model_id, "elte", "ElasticWavesTimeExplicit"),
            "physics_add(elte)",
        )
        if tx_b:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "bl_tx",
                    "BoundaryLoad",
                    1,
                    {
                        "forceType": "FollowerPressure",
                        "pressure": f"{spec.excitation_pressure_Pa:g}[Pa]*{burst}",
                    },
                    selection_mode="entities",
                    entities=tx_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(bl_tx)",
            )
        if side_b or wedge_back_b:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "lrb1",
                    "LowReflectingBoundary",
                    1,
                    {"DampingType": "PSwaves"},
                    selection_mode="entities",
                    entities=side_b + wedge_back_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(lrb1)",
            )
        if spec.include_defect and crack_b:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "frac1",
                    "Fracture",
                    1,
                    {"StiffnessType": "kPerArea", "kPerArea": "0"},
                    selection_mode="entities",
                    entities=crack_b,
                    inspection_id=insp_id,
                ),
                "boundary_add(frac1)",
            )

        lambda_min = min(1000.0, sp["cs_m_s"]) / f0
        hmax, hmin = _mesh_hmax(spec, max(lambda_min, 0.0022))
        _unwrap(
            backend.mesh_build(model_id, preset=spec.mesh_preset, hmax=hmax, hmin=hmin),
            "mesh_build",
        )
        t_end = _default_t_end("ut_angle_beam_2d", spec, sp)
        ray_probe_xy = [
            min(x_entry + 0.55 * h * math.tan(theta_s), w - 0.004),
            0.45 * h,
        ]
        normal_probe_xy = [x_entry, 0.45 * h]
        return model_id, {
            "topology": "ut_angle_beam_2d",
            "dim": 2,
            "spec": spec.model_dump(),
            "wave_speeds": sp,
            "snell": snell,
            "t_end_s": t_end,
            "roles": {
                "specimen_domains": spec_doms,
                "wedge_domains": wedge_doms,
                "tx_boundaries": tx_b,
                "crack_boundaries": crack_b,
                "entry_xy": [x_entry, h],
                "ray_probe_xy": ray_probe_xy,
                "normal_probe_xy": normal_probe_xy,
                "crack_xy": [x_crack, 0.5 * spec.crack_height_m],
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_immersion_2d(
    backend: ComsolBackend, name: str, spec: UltrasonicNdtSpec
) -> tuple[str, dict[str, Any]]:
    sp = _specimen_speeds(spec)
    w = spec.specimen_width_m
    hs = spec.specimen_height_m
    hw = spec.water_depth_m
    xc = 0.5 * w
    f0 = spec.center_frequency_Hz
    burst = _tone_burst_expr(f0, spec.num_cycles)
    ap = spec.aperture_width_m

    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_spec": f"{w:g} [m]",
                    "H_solid": f"{hs:g} [m]",
                    "H_water": f"{hw:g} [m]",
                    "f0": f"{f0:g} [Hz]",
                    "T0": "1/f0",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_solid", {"size": ["W_spec", "H_solid"], "pos": ["0", "0"]}
            ),
            "geom(r_solid)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Rectangle",
                "r_water",
                {"size": ["W_spec", "H_water"], "pos": ["0", "H_solid"]},
            ),
            "geom(r_water)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        water_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) >= hs]
        solid_doms = [int(d["id"]) for d in doms if float(d["centroid"][1]) < hs]

        insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect")
        insp_id = str(insp["inspection_id"])
        tol = 1e-4
        top_w, side_w, side_s = [], [], []
        for b in insp["boundaries"]:
            bid = int(b["id"])
            xmin, xmax, ymin, ymax = (float(v) for v in b["bbox"])
            if abs(ymin - (hs + hw)) < tol and abs(ymax - (hs + hw)) < tol:
                top_w.append(bid)
            elif abs(xmax) < tol or abs(xmin - w) < tol:
                if 0.5 * (ymin + ymax) >= hs:
                    side_w.append(bid)
                else:
                    side_s.append(bid)

        _unwrap(
            backend.material_define(
                model_id,
                "mat_water",
                "Water Couplant",
                {},
                preset="water",
                selection_mode="entities",
                entities=water_doms,
            ),
            "material_define(mat_water)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_solid",
                spec.specimen_material,
                {},
                preset=spec.specimen_material,
                selection_mode="entities",
                entities=solid_doms,
            ),
            "material_define(mat_solid)",
        )
        _unwrap(
            backend.physics_add(
                model_id,
                "pate",
                "PressureAcousticsTimeExplicit",
                selection_mode="entities",
                entities=water_doms,
            ),
            "physics_add(pate)",
        )
        _unwrap(
            backend.physics_add(
                model_id,
                "elte",
                "ElasticWavesTimeExplicit",
                selection_mode="entities",
                entities=solid_doms,
            ),
            "physics_add(elte)",
        )
        if spec.include_fluid_solid_coupling:
            _unwrap(
                backend.multiphysics_add(
                    model_id,
                    "asbte1",
                    "AcousticStructureBoundaryTimeExplicit",
                    options={"acoustic_tag": "pate", "solid_tag": "elte"},
                ),
                "multiphysics_add(asbte1)",
            )

        gauss_win = f"exp(-((x-{xc:g}[m])/{max(0.5 * ap, 0.002):g}[m])^2)"
        _unwrap(
            backend.boundary_add(
                model_id,
                "pate",
                "nv1",
                "NormalVelocity",
                1,
                {"nvel": f"1e-2[m/s]*{gauss_win}*{burst}"},
                selection_mode="entities",
                entities=top_w,
                inspection_id=insp_id,
            ),
            "boundary_add(nv1)",
        )
        if side_w:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "pate",
                    "imp1",
                    "Impedance",
                    1,
                    {"Zn": f"{WATER_RHO_KG_M3:g}[kg/m^3]*{WATER_CP_M_S:g}[m/s]"},
                    selection_mode="entities",
                    entities=side_w,
                    inspection_id=insp_id,
                ),
                "boundary_add(imp1)",
            )
        if side_s:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "elte",
                    "lrb1",
                    "LowReflectingBoundary",
                    1,
                    {"DampingType": "PSwaves"},
                    selection_mode="entities",
                    entities=side_s,
                    inspection_id=insp_id,
                ),
                "boundary_add(lrb1)",
            )

        lambda_w = WATER_CP_M_S / f0
        hmax, hmin = _mesh_hmax(spec, max(lambda_w, 0.0024))
        _unwrap(
            backend.mesh_build(model_id, preset=spec.mesh_preset, hmax=hmax, hmin=hmin),
            "mesh_build",
        )
        t_end = _default_t_end("ut_immersion_2d", spec, sp)
        rho_s = SPECIMEN_ELASTIC_PROPS[spec.specimen_material]["rho"]
        imm = solve_immersion_interface_analytical(
            hw, hs, cp_water_m_s=WATER_CP_M_S, rho_water=WATER_RHO_KG_M3,
            cp_solid_m_s=sp["cp_m_s"], rho_solid=rho_s,
        )
        return model_id, {
            "topology": "ut_immersion_2d",
            "dim": 2,
            "spec": spec.model_dump(),
            "wave_speeds": sp,
            "immersion": imm,
            "t_end_s": t_end,
            "roles": {
                "water_domains": water_doms,
                "solid_domains": solid_doms,
                "water_probe_xy": [xc, hs + 0.5 * hw],
                "solid_probe_xy": [xc, 0.5 * hs],
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_lamb_dispersion_2d(
    backend: ComsolBackend, name: str, spec: UltrasonicNdtSpec
) -> tuple[str, dict[str, Any]]:
    sp = _specimen_speeds(spec)
    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_plate": f"{spec.plate_width_m:g} [m]",
                    "H_plate": f"{spec.plate_thickness_m:g} [m]",
                    "f0": f"{spec.lamb_frequencies_Hz[0]:g} [Hz]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_plate", {"size": ["W_plate", "H_plate"]}
            ),
            "geom(r_plate)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_ids = [int(d["id"]) for d in built["domains"]]
        _unwrap(
            backend.material_define(
                model_id,
                "mat_plate",
                spec.specimen_material,
                {},
                preset=spec.specimen_material,
                selection_mode="entities",
                entities=dom_ids,
            ),
            "material_define(mat_plate)",
        )
        _unwrap(
            backend.physics_add(model_id, "solid", "SolidMechanics"),
            "physics_add(solid)",
        )
        insp = _unwrap(backend.boundary_inspect(model_id, limit=32), "boundary_inspect")
        insp_id = str(insp["inspection_id"])
        tol = 1e-4 * max(spec.plate_width_m, spec.plate_thickness_m, 1e-3)
        side_ids: list[int] = []
        for b in insp["boundaries"]:
            xmin, xmax, _ymin, _ymax = (float(v) for v in b["bbox"])
            if (abs(xmin) < tol and abs(xmax) < tol) or (
                abs(xmin - spec.plate_width_m) < tol and abs(xmax - spec.plate_width_m) < tol
            ):
                side_ids.append(int(b["id"]))
        if side_ids:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "solid",
                    "sym1",
                    "SymmetrySolid",
                    1,
                    {},
                    selection_mode="entities",
                    entities=side_ids,
                    inspection_id=insp_id,
                ),
                "boundary_add(sym1)",
            )
        h_div = {"coarse": 4.0, "normal": 6.0, "fine": 8.0, "finer": 10.0}[spec.mesh_preset]
        hmax = spec.plate_thickness_m / h_div
        _unwrap(
            backend.mesh_build(model_id, preset=spec.mesh_preset, hmax=f"{hmax:.6g} [m]"),
            "mesh_build",
        )
        return model_id, {
            "topology": "ut_lamb_dispersion_2d",
            "dim": 2,
            "spec": spec.model_dump(),
            "wave_speeds": sp,
            "roles": {"plate_domains": dom_ids},
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_ultrasonic_ndt(
    backend: ComsolBackend,
    topology: str = "ut_pulse_echo_2d",
    name: str | None = None,
    spec: UltrasonicNdtSpec | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and mesh a COMSOL 6.4-verified ultrasonic NDT model and run preflight."""
    if topology not in SUPPORTED_UT_TOPOLOGIES:
        return err_response(
            f"Unsupported topology '{topology}'. Choose from {list(SUPPORTED_UT_TOPOLOGIES)}."
        )
    try:
        parsed = (
            spec
            if isinstance(spec, UltrasonicNdtSpec)
            else UltrasonicNdtSpec.model_validate(dict(spec or {}))
        )
    except ValidationError as exc:
        return err_response(f"Invalid UltrasonicNdtSpec: {exc}")

    model_name = name or f"UT_{topology}"
    try:
        if topology == "ut_pulse_echo_2d":
            model_id, meta = _build_pulse_echo_2d(backend, model_name, parsed)
        elif topology == "ut_angle_beam_2d":
            model_id, meta = _build_angle_beam_2d(backend, model_name, parsed)
        elif topology == "ut_immersion_2d":
            model_id, meta = _build_immersion_2d(backend, model_name, parsed)
        else:
            model_id, meta = _build_lamb_dispersion_2d(backend, model_name, parsed)

        backend.set_ultrasonic_ndt_meta(model_id, meta)
        blocking, pf_warnings = run_preflight(backend.get_model_tree(model_id))
        if blocking:
            return err_response(
                f"Preflight blocking issues on '{topology}': {'; '.join(blocking)}",
                data={"model_id": model_id, "topology": topology},
                warnings=pf_warnings,
            )
        return ok_response(
            {
                "model_id": model_id,
                "topology": topology,
                "name": model_name,
                "wave_speeds": meta["wave_speeds"],
                "roles": meta["roles"],
                "preflight": {"blocking": blocking, "warnings": pf_warnings},
                "model_fingerprint": model_tree_fingerprint(backend.get_model_tree(model_id)),
            },
            warnings=pf_warnings,
            next_steps=[f"Call ultrasonic_ndt_analyze(model_id='{model_id}', output_dir=...)."],
        )
    except Exception as exc:
        return err_response(f"Failed to build ultrasonic NDT model '{topology}': {exc}")


def _find_peak_time(t_arr: np.ndarray, sig: np.ndarray, t_min: float, t_max: float) -> tuple[float, float]:
    mask = (t_arr >= t_min) & (t_arr <= t_max)
    if not np.any(mask):
        return 0.0, 0.0
    sub_t = t_arr[mask]
    sub_s = np.abs(np.nan_to_num(sig[mask], nan=0.0))
    idx = int(np.argmax(sub_s))
    return float(sub_t[idx]), float(sub_s[idx])


def analyze_ultrasonic_ndt(
    backend: ComsolBackend,
    model_id: str,
    study_tag: str = "std1",
    output_dir: str | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve an ultrasonic NDT model, verify physical metrics, and export CSV/script/native PNGs."""
    try:
        meta = backend.get_ultrasonic_ndt_meta(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")
    if meta is None:
        return err_response(f"Model '{model_id}' was not created by ultrasonic_ndt_build.")

    topo = str(meta["topology"])
    spec = UltrasonicNdtSpec.model_validate(dict(meta.get("spec") or {}))
    sp = dict(meta.get("wave_speeds") or _specimen_speeds(spec))
    roles = dict(meta.get("roles") or {})
    rows: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    artifacts: dict[str, Any] = {}

    try:
        if topo == "ut_pulse_echo_2d":
            t_end = float(meta["t_end_s"])
            n_steps = int(spec.num_time_steps)
            dt = t_end / n_steps
            tlist = f"range(0, {dt:.6e}, {t_end:.6e})"
            solved = _unwrap(
                backend.study_solve(
                    model_id, study_tag=study_tag, study_type="Transient", step_params={"tlist": tlist}
                ),
                "study_solve(ut_pulse_echo)",
            )
            t_arr = np.linspace(0.0, t_end, n_steps + 1)
            tof = solve_pulse_echo_tof_analytical(
                spec.specimen_height_m,
                spec.defect_depth_m,
                sp["cp_m_s"],
                spec.center_frequency_Hz,
                spec.num_cycles,
                cs_m_s=sp["cs_m_s"],
            )
            cp_ev = _unwrap(
                backend.field_integrate(
                    model_id,
                    "elte.cp",
                    operation="average",
                    entity_dim=2,
                    selection_mode="entities",
                    entities=roles["specimen_domains"],
                    solution_index=1,
                ),
                "field_integrate(elte.cp)",
            )
            cs_ev = _unwrap(
                backend.field_integrate(
                    model_id,
                    "elte.cs",
                    operation="average",
                    entity_dim=2,
                    selection_mode="entities",
                    entities=roles["specimen_domains"],
                    solution_index=1,
                ),
                "field_integrate(elte.cs)",
            )
            cp_num = float(cp_ev.get("value") or 0.0)
            cs_num = float(cs_ev.get("value") or 0.0)
            cp_err = abs(cp_num - sp["cp_m_s"]) / max(sp["cp_m_s"], 1.0)
            cs_err = abs(cs_num - sp["cs_m_s"]) / max(sp["cs_m_s"], 1.0)

            top_xy = [float(roles["src_x_m"]), float(roles["src_y_m"])]
            bot_xy = [float(roles["bot_probe_xy"][0]), float(roles["bot_probe_xy"][1])]
            ev = _unwrap(
                backend.field_evaluate(model_id, "elte.vel", points=[top_xy, bot_xy]),
                "field_evaluate(elte.vel)",
            )
            probes = ev.get("probes") or []
            ts_top = [float(v) if v is not None else 0.0 for v in (probes[0].get("time_series") or [0.0] * len(t_arr))]
            ts_bot = [float(v) if v is not None else 0.0 for v in (probes[1].get("time_series") or [0.0] * len(t_arr))]
            top_arr = np.asarray(ts_top[: len(t_arr)], dtype=float)
            bot_arr = np.asarray(ts_bot[: len(t_arr)], dtype=float)
            for ti, vt, vb in zip(t_arr, top_arr, bot_arr, strict=False):
                rows.append(
                    {
                        "time_us": float(ti * 1e6),
                        "top_vel_m_s": float(vt),
                        "bottom_vel_m_s": float(vb),
                    }
                )
            bw_t, bw_amp = _find_peak_time(
                t_arr, bot_arr, tof["burst_peak_s"], min(t_end, tof["backwall_peak_time_s"] + 2e-6)
            )
            echo_t, echo_amp = _find_peak_time(
                t_arr, top_arr, tof["burst_duration_s"] * 1.15, t_end
            )
            max_vel = float(np.nanmax(np.abs(np.concatenate([top_arr, bot_arr]))))
            depth_est_m = 0.5 * sp["cp_m_s"] * max(echo_t - tof["burst_peak_s"], 0.0)
            target_frame = max(1, min(len(t_arr), int(round(0.55 * len(t_arr)))))
            checks = {
                "passed": bool(
                    cp_err < 0.01
                    and cs_err < 0.01
                    and max_vel > 1e-6
                    and (bw_amp > 1e-6 or echo_amp > 1e-6)
                ),
                "cp_num_m_s": cp_num,
                "cp_ref_m_s": sp["cp_m_s"],
                "cp_rel_error": cp_err,
                "cs_num_m_s": cs_num,
                "cs_ref_m_s": sp["cs_m_s"],
                "cs_rel_error": cs_err,
                "excitation_mode": spec.excitation_mode,
                "include_defect": spec.include_defect,
                "max_vel_m_s": max_vel,
                "bottom_peak_time_us": bw_t * 1e6,
                "bottom_peak_vel_m_s": bw_amp,
                "echo_peak_time_us": echo_t * 1e6,
                "echo_peak_vel_m_s": echo_amp,
                "flaw_expected_echo_us": tof["flaw_peak_time_s"] * 1e6,
                "backwall_expected_echo_us": tof["backwall_peak_time_s"] * 1e6,
                "estimated_depth_mm": depth_est_m * 1e3,
                "snapshot_index_1based": target_frame,
            }

        elif topo == "ut_angle_beam_2d":
            t_end = float(meta["t_end_s"])
            n_steps = int(spec.num_time_steps)
            dt = t_end / n_steps
            tlist = f"range(0, {dt:.6e}, {t_end:.6e})"
            solved = _unwrap(
                backend.study_solve(
                    model_id, study_tag=study_tag, study_type="Transient", step_params={"tlist": tlist}
                ),
                "study_solve(ut_angle_beam)",
            )
            t_arr = np.linspace(0.0, t_end, n_steps + 1)
            ray_xy = [float(v) for v in roles["ray_probe_xy"]]
            norm_xy = [float(v) for v in roles["normal_probe_xy"]]
            crack_xy = [float(v) for v in roles["crack_xy"]]
            ev = _unwrap(
                backend.field_evaluate(model_id, "elte.vel", points=[ray_xy, norm_xy, crack_xy]),
                "field_evaluate(elte.vel angle_beam)",
            )
            probes = ev.get("probes") or []
            s_ray = np.asarray([float(v or 0.0) for v in (probes[0].get("time_series") or [0.0] * len(t_arr))][: len(t_arr)])
            s_norm = np.asarray([float(v or 0.0) for v in (probes[1].get("time_series") or [0.0] * len(t_arr))][: len(t_arr)])
            s_crack = np.asarray([float(v or 0.0) for v in (probes[2].get("time_series") or [0.0] * len(t_arr))][: len(t_arr)])
            for ti, vr, vn, vc in zip(t_arr, s_ray, s_norm, s_crack, strict=False):
                rows.append(
                    {
                        "time_us": float(ti * 1e6),
                        "refracted_ray_vel_m_s": float(vr),
                        "straight_normal_vel_m_s": float(vn),
                        "crack_tip_vel_m_s": float(vc),
                    }
                )
            ray_peak = float(np.nanmax(np.abs(s_ray)))
            crack_peak = float(np.nanmax(np.abs(s_crack)))
            norm_peak = float(np.nanmax(np.abs(s_norm)))
            snell = dict(meta.get("snell") or {})
            target_frame = (
                max(1, min(len(t_arr), int(np.argmax(np.abs(s_crack))) + 1))
                if crack_peak > 1e-9
                else max(1, min(len(t_arr), int(round(0.65 * len(t_arr)))))
            )
            checks = {
                "passed": bool(ray_peak > 1e-6 and crack_peak > 1e-6),
                "refracted_ray_peak_m_s": ray_peak,
                "straight_normal_peak_m_s": norm_peak,
                "crack_tip_peak_m_s": crack_peak,
                "refracted_s_angle_deg": snell.get("refracted_s_angle_deg"),
                "mode_conversion_regime": snell.get("mode_conversion_regime"),
                "first_critical_angle_deg": snell.get("first_critical_angle_deg"),
                "second_critical_angle_deg": snell.get("second_critical_angle_deg"),
                "snapshot_index_1based": target_frame,
            }

        elif topo == "ut_immersion_2d":
            t_end = float(meta["t_end_s"])
            n_steps = int(spec.num_time_steps)
            dt = t_end / n_steps
            tlist = f"range(0, {dt:.6e}, {t_end:.6e})"
            solved = _unwrap(
                backend.study_solve(
                    model_id, study_tag=study_tag, study_type="Transient", step_params={"tlist": tlist}
                ),
                "study_solve(ut_immersion)",
            )
            t_arr = np.linspace(0.0, t_end, n_steps + 1)
            w_xy = [float(v) for v in roles["water_probe_xy"]]
            s_xy = [float(v) for v in roles["solid_probe_xy"]]
            ev_p = _unwrap(
                backend.field_evaluate(model_id, "p", points=[w_xy]),
                "field_evaluate(p)",
            )
            ev_v = _unwrap(
                backend.field_evaluate(model_id, "elte.vel", points=[s_xy]),
                "field_evaluate(elte.vel)",
            )
            p_ts = np.asarray([float(v or 0.0) for v in ((ev_p.get("probes") or [{}])[0].get("time_series") or [0.0] * len(t_arr))][: len(t_arr)])
            v_ts = np.asarray([float(v or 0.0) for v in ((ev_v.get("probes") or [{}])[0].get("time_series") or [0.0] * len(t_arr))][: len(t_arr)])
            for ti, pv, vv in zip(t_arr, p_ts, v_ts, strict=False):
                rows.append(
                    {
                        "time_us": float(ti * 1e6),
                        "water_pressure_Pa": float(pv),
                        "solid_vel_m_s": float(vv),
                    }
                )
            p_peak = float(np.nanmax(np.abs(p_ts)))
            v_peak = float(np.nanmax(np.abs(v_ts)))
            uncoupled_ok = (not spec.include_fluid_solid_coupling) and v_peak < 1e-12
            coupled_ok = spec.include_fluid_solid_coupling and p_peak > 1.0 and v_peak > 1e-6
            imm = dict(meta.get("immersion") or {})
            target_frame = max(1, min(len(t_arr), int(round(0.65 * len(t_arr)))))
            checks = {
                "passed": bool(uncoupled_ok or coupled_ok),
                "include_fluid_solid_coupling": spec.include_fluid_solid_coupling,
                "water_peak_pressure_Pa": p_peak,
                "solid_peak_vel_m_s": v_peak,
                "uncoupled_zero_transmission_verified": uncoupled_ok,
                "z_water_MRayl": imm.get("z_water_MRayl"),
                "z_solid_MRayl": imm.get("z_solid_MRayl"),
                "reflection_coeff": imm.get("reflection_coeff"),
                "snapshot_index_1based": target_frame,
            }

        else:
            max_a0_rel_err = 0.0
            max_s0_rel_err = 0.0
            last_solved: dict[str, Any] = {}
            best_mode_idx = 1
            for idx_f, freq_hz in enumerate(spec.lamb_frequencies_Hz, start=1):
                an = solve_rayleigh_lamb_analytical(
                    spec.plate_thickness_m, freq_hz, sp["cp_m_s"], sp["cs_m_s"]
                )
                shift_val = 2.0 * math.pi * freq_hz / sp["cs_m_s"]
                st_tag = f"{study_tag}_f{idx_f}" if idx_f > 1 else study_tag
                last_solved = _unwrap(
                    backend.study_solve(
                        model_id,
                        study_tag=st_tag,
                        study_type="ModeAnalysis",
                        step_params={
                            "modeFreq": f"{freq_hz:g} [Hz]",
                            "neigs": int(spec.num_modes),
                            "neigsactive": True,
                            "shiftactive": True,
                            "shift": f"{shift_val:.6g}",
                        },
                    ),
                    f"study_solve(ModeAnalysis {freq_hz:g} Hz)",
                )
                kr_vals = _unwrap(
                    backend.field_integrate(model_id, "real(solid.kn)", operation="global"),
                    "field_integrate(real(solid.kn))",
                ).get("values") or []
                ki_vals = _unwrap(
                    backend.field_integrate(model_id, "imag(solid.kn)", operation="global"),
                    "field_integrate(imag(solid.kn))",
                ).get("values") or []
                vp_vals = _unwrap(
                    backend.field_integrate(model_id, "2*pi*freq/real(solid.kn)", operation="global"),
                    "field_integrate(vp)",
                ).get("values") or []
                prop_modes: list[tuple[int, float, float]] = []
                for m_i, (kr, ki, vp) in enumerate(zip(kr_vals, ki_vals, vp_vals, strict=False), start=1):
                    if abs(float(ki)) < 1.0 and float(kr) > 1.0 and float(vp) > 0.0:
                        prop_modes.append((m_i, float(kr), float(vp)))
                a0_ref = float(an["a0_phase_vel_m_s"] or 0.0)
                s0_ref = float(an["s0_phase_vel_m_s"] or 0.0)
                a0_match = min(prop_modes, key=lambda x: abs(x[2] - a0_ref)) if (prop_modes and a0_ref > 0) else (0, 0.0, 0.0)
                s0_match = min(prop_modes, key=lambda x: abs(x[2] - s0_ref)) if (prop_modes and s0_ref > 0) else (0, 0.0, 0.0)
                a0_err = abs(a0_match[2] - a0_ref) / max(a0_ref, 1.0) if a0_ref > 0 else 0.0
                s0_err = abs(s0_match[2] - s0_ref) / max(s0_ref, 1.0) if s0_ref > 0 else 0.0
                max_a0_rel_err = max(max_a0_rel_err, a0_err)
                max_s0_rel_err = max(max_s0_rel_err, s0_err)
                if idx_f == len(spec.lamb_frequencies_Hz) and a0_match[0] > 0:
                    best_mode_idx = a0_match[0]
                rows.append(
                    {
                        "freq_kHz": freq_hz / 1e3,
                        "fd_MHz_mm": an["fd_MHz_mm"],
                        "a0_analytical_m_s": a0_ref,
                        "a0_comsol_m_s": a0_match[2],
                        "a0_kn_1_m": a0_match[1],
                        "a0_rel_error": a0_err,
                        "s0_analytical_m_s": s0_ref,
                        "s0_comsol_m_s": s0_match[2],
                        "s0_kn_1_m": s0_match[1],
                        "s0_rel_error": s0_err,
                        "propagating_modes_count": len(prop_modes),
                    }
                )
            solved = last_solved
            checks = {
                "passed": bool(
                    rows
                    and all(r["propagating_modes_count"] >= 2 for r in rows)
                    and max_a0_rel_err < 0.02
                    and max_s0_rel_err < 0.02
                ),
                "frequencies_tested": len(rows),
                "max_a0_rel_error": max_a0_rel_err,
                "max_s0_rel_error": max_s0_rel_err,
                "best_a0_mode_index_1based": best_mode_idx,
            }

        if output_dir is not None:
            raw_dir = Path(output_dir)
            suffix = topo
            if topo == "ut_pulse_echo_2d":
                if spec.excitation_mode == "piezo_pzt5h":
                    suffix = f"{topo}_pzt5h"
                elif not spec.include_defect:
                    suffix = f"{topo}_baseline"
            elif topo == "ut_immersion_2d" and not spec.include_fluid_solid_coupling:
                suffix = f"{topo}_uncoupled"
            csv_path = validate_file_path(
                str(raw_dir / f"{suffix}_summary.csv"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".csv"},
                must_exist=False,
            )
            script_path = validate_file_path(
                str(raw_dir / f"reproduce_{suffix}.py"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".py"},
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
            if solved.get("backend") == "live":
                if topo == "ut_pulse_echo_2d":
                    snap = int(checks["snapshot_index_1based"])
                    out_png = csv_path.parent / f"{suffix}_vel_native.png"
                    exp = _unwrap(
                        backend.result_export(
                            model_id,
                            "elte.vel",
                            str(out_png),
                            fmt="native_png",
                            unit="m/s",
                            solution_index=snap,
                            colormap="SpectrumLight",
                            domain_selection=roles["specimen_domains"] + roles.get("piezo_domains", []),
                            title=f"Pulse-Echo |v| (m/s), {spec.center_frequency_Hz/1e3:g} kHz ({spec.excitation_mode})",
                        ),
                        "result_export(pulse_echo native_png)",
                    )
                    artifacts["native_png"] = exp["output_path"]
                    artifacts["native_png_sha256"] = exp["sha256"]
                elif topo == "ut_angle_beam_2d":
                    snap = int(checks["snapshot_index_1based"])
                    out_png = csv_path.parent / f"{suffix}_vel_native.png"
                    exp = _unwrap(
                        backend.result_export(
                            model_id,
                            "elte.vel",
                            str(out_png),
                            fmt="native_png",
                            unit="m/s",
                            solution_index=snap,
                            colormap="SpectrumLight",
                            title=f"Angle-Beam 45 deg Shear Wave |v| (m/s), {spec.center_frequency_Hz/1e3:g} kHz",
                        ),
                        "result_export(angle_beam native_png)",
                    )
                    artifacts["native_png"] = exp["output_path"]
                    artifacts["native_png_sha256"] = exp["sha256"]
                elif topo == "ut_immersion_2d":
                    snap = int(checks["snapshot_index_1based"])
                    out_p = csv_path.parent / f"{suffix}_water_p_native.png"
                    exp_p = _unwrap(
                        backend.result_export(
                            model_id,
                            "p",
                            str(out_p),
                            fmt="native_png",
                            unit="Pa",
                            solution_index=snap,
                            colormap="Wave",
                            domain_selection=roles["water_domains"],
                            title=f"Immersion Water Pressure p (Pa), coupled={spec.include_fluid_solid_coupling}",
                        ),
                        "result_export(immersion p native_png)",
                    )
                    out_v = csv_path.parent / f"{suffix}_solid_vel_native.png"
                    exp_v = _unwrap(
                        backend.result_export(
                            model_id,
                            "elte.vel",
                            str(out_v),
                            fmt="native_png",
                            unit="m/s",
                            solution_index=snap,
                            colormap="SpectrumLight",
                            domain_selection=roles["solid_domains"],
                            title=f"Immersion Solid |v| (m/s), coupled={spec.include_fluid_solid_coupling}",
                        ),
                        "result_export(immersion vel native_png)",
                    )
                    artifacts["native_water_png"] = exp_p["output_path"]
                    artifacts["native_water_sha256"] = exp_p["sha256"]
                    artifacts["native_solid_png"] = exp_v["output_path"]
                    artifacts["native_solid_sha256"] = exp_v["sha256"]
                else:
                    a0_idx = int(checks["best_a0_mode_index_1based"])
                    max_disp_res = backend.field_integrate(
                        model_id,
                        "solid.disp",
                        operation="max",
                        entity_dim=2,
                        solution_index=a0_idx,
                    )
                    max_disp = float((max_disp_res.get("value") if max_disp_res.get("ok") else 0.0) or 0.0)
                    deform_expr_arg: list[str] | None = None
                    if max_disp > 1e-12:
                        s_fac = 0.22 * spec.plate_thickness_m / max_disp
                        deform_expr_arg = [f"({s_fac:.6g})*u", f"({s_fac:.6g})*v"]
                    out_m = csv_path.parent / f"{suffix}_mode_native.png"
                    exp_m = _unwrap(
                        backend.result_export(
                            model_id,
                            "solid.disp",
                            str(out_m),
                            fmt="native_png",
                            unit="m",
                            solution_index=a0_idx,
                            colormap="SpectrumLight",
                            deform_expr=deform_expr_arg,
                            title=f"Lamb Wave A0 Mode Shape ({spec.lamb_frequencies_Hz[-1]/1e3:g} kHz)",
                        ),
                        "result_export(lamb mode native_png)",
                    )
                    artifacts["native_png"] = exp_m["output_path"]
                    artifacts["native_png_sha256"] = exp_m["sha256"]

        return ok_response(
            {
                "model_id": model_id,
                "topology": topo,
                "study_tag": study_tag,
                "backend": solved.get("backend", "unknown"),
                "num_solutions": len(rows),
                "rows": rows,
                "verification_checks": checks,
                "artifacts": artifacts,
                "model_fingerprint": model_tree_fingerprint(backend.get_model_tree(model_id)),
            }
        )
    except Exception as exc:
        return err_response(f"Ultrasonic NDT analysis failed: {exc}")


def synthesize_mock_ut_field(
    meta: dict[str, Any],
    expr: str,
    *,
    bounds: list[float],
    tlist: str = "",
    solution_index: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic synthetic field generator for MockBackend ultrasonic NDT tests."""
    topo = str(meta.get("topology", "ut_pulse_echo_2d"))
    spec = UltrasonicNdtSpec.model_validate(dict(meta.get("spec") or {}))
    sp = dict(meta.get("wave_speeds") or _specimen_speeds(spec))
    t_end = float(meta.get("t_end_s") or _default_t_end(topo, spec, sp))
    t_arr = _parse_tlist_array(tlist, t_end, spec.num_time_steps)
    xmin, xmax = (bounds[0], bounds[1]) if len(bounds) >= 2 else (0.0, spec.specimen_width_m)
    ymin, ymax = (bounds[2], bounds[3]) if len(bounds) >= 4 else (0.0, spec.specimen_height_m)
    xs = np.linspace(xmin, xmax, 16)
    ys = np.linspace(ymin, ymax, 12)
    gx, gy = np.meshgrid(xs, ys)
    coords = np.column_stack([gx.ravel(), gy.ravel()])
    n_pts = coords.shape[0]
    k_expr = expr.strip().lower()

    if k_expr == "elte.cp":
        arr = np.full((len(t_arr), n_pts), sp["cp_m_s"], dtype=float)
    elif k_expr == "elte.cs":
        arr = np.full((len(t_arr), n_pts), sp["cs_m_s"], dtype=float)
    elif topo == "ut_immersion_2d" and not spec.include_fluid_solid_coupling and k_expr.startswith("elte"):
        arr = np.zeros((len(t_arr), n_pts), dtype=float)
    elif topo == "ut_pulse_echo_2d":
        tof = solve_pulse_echo_tof_analytical(
            spec.specimen_height_m,
            spec.defect_depth_m,
            sp["cp_m_s"],
            spec.center_frequency_Hz,
            spec.num_cycles,
            cs_m_s=sp["cs_m_s"],
        )
        sig_w = max(0.35 * tof["burst_duration_s"], 5e-7)
        t_flaw = tof["flaw_peak_time_s"]
        t_bw = tof["backwall_peak_time_s"]
        t_one = tof["burst_peak_s"] + spec.specimen_height_m / sp["cp_m_s"]
        arr = np.zeros((len(t_arr), n_pts), dtype=float)
        y_vals = coords[:, 1]
        for ti_idx, t in enumerate(t_arr):
            exc = 0.025 * math.exp(-((t - tof["burst_peak_s"]) / sig_w) ** 2)
            flaw_echo = (0.009 if spec.include_defect else 0.0) * math.exp(-((t - t_flaw) / sig_w) ** 2)
            bw_echo = 0.012 * math.exp(-((t - t_bw) / sig_w) ** 2)
            one_way = 0.018 * math.exp(-((t - t_one) / sig_w) ** 2)
            top_w = np.clip((y_vals - 0.5 * ymax) / max(0.5 * ymax, 1e-6), 0.0, 1.0)
            arr[ti_idx] = top_w * (exc + flaw_echo + bw_echo) + (1.0 - top_w) * one_way
    elif topo == "ut_angle_beam_2d":
        arr = np.zeros((len(t_arr), n_pts), dtype=float)
        for ti_idx, t in enumerate(t_arr):
            env = 0.015 * math.exp(-((t - 0.55 * t_end) / max(0.18 * t_end, 1e-6)) ** 2)
            arr[ti_idx] = env * (0.4 + 0.6 * np.sin(np.pi * coords[:, 0] / max(xmax, 1e-6)))
    elif topo == "ut_immersion_2d":
        arr = np.zeros((len(t_arr), n_pts), dtype=float)
        scale = 1200.0 if k_expr == "p" else 0.008
        for ti_idx, t in enumerate(t_arr):
            arr[ti_idx] = scale * math.exp(-((t - 0.55 * t_end) / max(0.2 * t_end, 1e-6)) ** 2)
    else:
        arr = np.ones((len(t_arr), n_pts), dtype=float) * 1e-6

    if solution_index is not None:
        idx = max(0, min(solution_index - 1, arr.shape[0] - 1))
        return coords, arr[idx]
    return coords, arr


def synthesize_mock_ut_mode_global(
    meta: dict[str, Any],
    *,
    expr: str,
    freq_Hz: float,
    neigs: int = 12,
) -> list[float] | None:
    """Deterministic ModeAnalysis EvalGlobal synthesizer for MockBackend Lamb dispersion."""
    spec = UltrasonicNdtSpec.model_validate(dict(meta.get("spec") or {}))
    sp = dict(meta.get("wave_speeds") or _specimen_speeds(spec))
    an = solve_rayleigh_lamb_analytical(spec.plate_thickness_m, freq_Hz, sp["cp_m_s"], sp["cs_m_s"])
    a0_vp = float(an["a0_phase_vel_m_s"] or 0.72 * sp["cs_m_s"])
    s0_vp = float(an["s0_phase_vel_m_s"] or 1.65 * sp["cs_m_s"])
    sh0_vp = sp["cs_m_s"]
    vps = [a0_vp, sh0_vp, s0_vp, 1.35 * sp["cp_m_s"], 1.85 * sp["cp_m_s"]]
    while len(vps) < neigs:
        vps.append(vps[-1] * 1.15)
    vps = vps[:neigs]
    omega = 2.0 * math.pi * float(freq_Hz)
    krs = [omega / v for v in vps]
    kis = [0.0 for _ in vps]
    k_low = expr.strip().lower().replace(" ", "")
    if k_low == "real(solid.kn)":
        return krs
    if k_low == "imag(solid.kn)":
        return kis
    if "2*pi*freq/real(solid.kn)" in k_low:
        return vps
    return None
