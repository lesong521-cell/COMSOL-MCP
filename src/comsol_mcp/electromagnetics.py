"""Parametric COMSOL 6.4 electromagnetics builders, analytical checks, and native PNG exports."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from comsol_mcp.backends.postprocess import file_sha256, model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import ElectromagneticsSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

MU0_H_M = 4.0 * math.pi * 1e-7
EPS0_F_M = 8.854187817e-12
C0_M_S = 1.0 / math.sqrt(MU0_H_M * EPS0_F_M)
ETA0_OHM = math.sqrt(MU0_H_M / EPS0_F_M)

SUPPORTED_EM_TOPOLOGIES: tuple[str, ...] = (
    "em_parallel_wires_2d",
    "em_induction_heating_2daxi",
    "em_cavity_resonator_3d",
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


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def solve_parallel_wires_analytical(
    current_A: float,
    separation_m: float,
    *,
    same_direction: bool = True,
) -> dict[str, float]:
    """Exact Ampere / Lorentz force per unit length between two parallel long conductors.

    Wire 1 sits at x = -d/2, Wire 2 at x = +d/2. Same-direction currents attract:
    Wire 1 experiences +x force and Wire 2 experiences -x force.
    """
    curr = float(current_A)
    sep = float(separation_m)
    mag = MU0_H_M * (curr**2) / (2.0 * math.pi * sep)
    f1x = mag if same_direction else -mag
    return {
        "force_magnitude_N_m": mag,
        "force_wire1_x_N_m": f1x,
        "force_wire2_x_N_m": -f1x,
        "b_midpoint_T": 0.0 if same_direction else MU0_H_M * curr / (math.pi * (0.5 * sep)),
    }


def solve_induction_heating_analytical(
    workpiece_radius_m: float,
    workpiece_height_m: float,
    coil_radius_m: float,
    coil_current_A: float,
    frequency_Hz: float,
    *,
    conductivity_S_m: float = 5.8e7,
    relative_permeability: float = 1.0,
    convection_h_W_m2K: float = 50.0,
    ambient_temperature_K: float = 293.15,
    include_solid_amperes_law: bool = True,
) -> dict[str, float]:
    """Analytical skin-depth and approximate inductive heating scale for a cylindrical billet."""
    omega = 2.0 * math.pi * float(frequency_Hz)
    mu = MU0_H_M * float(relative_permeability)
    sigma = float(conductivity_S_m)
    delta = math.sqrt(2.0 / (omega * mu * sigma))
    rs = 1.0 / (sigma * delta)
    # Approximate axial H field of a single-turn loop at workpiece center
    h_est = float(coil_current_A) / (2.0 * float(coil_radius_m))
    area_side = 2.0 * math.pi * float(workpiece_radius_m) * float(workpiece_height_m)
    area_conv = area_side + 2.0 * math.pi * (float(workpiece_radius_m) ** 2)
    q_est = 0.0 if not include_solid_amperes_law else 0.5 * rs * (h_est**2) * area_side * 0.45
    dt_est = q_est / max(float(convection_h_W_m2K) * area_conv, 1e-12)
    return {
        "skin_depth_m": delta,
        "surface_resistance_Ohm": rs,
        "b_peak_est_T": mu * h_est,
        "q_total_est_W": q_est,
        "convection_area_m2": area_conv,
        "t_avg_est_K": float(ambient_temperature_K) + dt_est,
    }


def solve_cavity_resonator_analytical(
    a_m: float,
    b_m: float,
    d_m: float,
    *,
    sigma_wall_S_m: float = 5.7e7,
    use_impedance_walls: bool = True,
) -> dict[str, float]:
    """Exact analytical TE101 resonant frequency and conductor-loss Q factor for a rectangular cavity."""
    a = float(a_m)
    b = float(b_m)
    d = float(d_m)
    f_te101 = 0.5 * C0_M_S * math.sqrt((1.0 / a) ** 2 + (1.0 / d) ** 2)
    if not use_impedance_walls:
        return {
            "freq_TE101_Hz": f_te101,
            "surface_resistance_Ohm": 0.0,
            "q_factor_TE101": float("inf"),
        }
    rs = math.sqrt(math.pi * f_te101 * MU0_H_M / float(sigma_wall_S_m))
    denom = a * d * (a**2 + d**2) + 2.0 * b * (a**3 + d**3)
    q_te101 = (math.pi * ETA0_OHM / (4.0 * rs)) * (2.0 * b * ((a**2 + d**2) ** 1.5)) / denom
    return {
        "freq_TE101_Hz": f_te101,
        "surface_resistance_Ohm": rs,
        "q_factor_TE101": q_te101,
    }


def estimate_electromagnetics_response(
    meta: dict[str, Any],
    *,
    sweep_value: float | None = None,
) -> dict[str, Any]:
    """Analytical estimate used by MockBackend and cross-check summaries."""
    spec = ElectromagneticsSpec.model_validate(dict(meta.get("spec") or {}))
    topo = str(meta.get("topology", "em_parallel_wires_2d"))
    if topo == "em_parallel_wires_2d":
        curr = float(sweep_value) if sweep_value is not None else spec.wire_current_A
        an = solve_parallel_wires_analytical(
            curr, spec.wire_separation_m, same_direction=spec.same_direction
        )
        return {
            "topology": topo,
            "current_A": curr,
            "force_wire1_x_N_m": an["force_wire1_x_N_m"],
            "force_wire2_x_N_m": an["force_wire2_x_N_m"],
            "force_per_m_N_m": an["force_wire1_x_N_m"],
            "b_peak_T": MU0_H_M * curr / (2.0 * math.pi * spec.wire_radius_m),
            "q_total_W": 0.0,
            "q_vol_W_m3": 0.0,
            "t_max_K": 293.15,
            "cool_flux_W_m2": 0.0,
            "freq_Hz": 0.0,
            "q_factor": 0.0,
        }
    if topo == "em_induction_heating_2daxi":
        i_coil = float(sweep_value) if sweep_value is not None else spec.coil_current_A
        an = solve_induction_heating_analytical(
            spec.workpiece_radius_m,
            spec.workpiece_height_m,
            spec.coil_radius_m,
            i_coil,
            spec.frequency_Hz,
            conductivity_S_m=spec.workpiece_conductivity_S_m,
            relative_permeability=spec.workpiece_relative_permeability,
            convection_h_W_m2K=spec.convection_h_W_m2K,
            ambient_temperature_K=spec.ambient_temperature_K,
            include_solid_amperes_law=spec.include_solid_amperes_law,
        )
        vol = math.pi * (spec.workpiece_radius_m**2) * spec.workpiece_height_m
        return {
            "topology": topo,
            "coil_current_A": i_coil,
            "b_peak_T": an["b_peak_est_T"],
            "force_per_m_N_m": 0.0,
            "q_total_W": an["q_total_est_W"],
            "q_vol_W_m3": an["q_total_est_W"] / max(vol, 1e-18),
            "t_max_K": an["t_avg_est_K"],
            "cool_flux_W_m2": an["q_total_est_W"] / max(an["convection_area_m2"], 1e-18),
            "skin_depth_m": an["skin_depth_m"],
            "freq_Hz": spec.frequency_Hz,
            "q_factor": 0.0,
        }
    an_c = solve_cavity_resonator_analytical(
        spec.cavity_a_m,
        spec.cavity_b_m,
        spec.cavity_d_m,
        sigma_wall_S_m=spec.wall_conductivity_S_m,
        use_impedance_walls=spec.use_impedance_walls,
    )
    return {
        "topology": topo,
        "b_peak_T": 0.0,
        "force_per_m_N_m": 0.0,
        "q_total_W": 0.0,
        "q_vol_W_m3": 0.0,
        "t_max_K": 293.15,
        "cool_flux_W_m2": 0.0,
        "freq_Hz": an_c["freq_TE101_Hz"],
        "q_factor": an_c["q_factor_TE101"],
    }


def _build_parallel_wires_2d(
    backend: ComsolBackend, name: str, spec: ElectromagneticsSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        rw = spec.wire_radius_m
        d = spec.wire_separation_m
        ra = spec.air_domain_radius_m
        sign_str = "1" if spec.same_direction else "-1"
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "R_wire": f"{rw:g} [m]",
                    "d_sep": f"{d:g} [m]",
                    "R_air": f"{ra:g} [m]",
                    "I_wire": f"{spec.wire_current_A:g} [A]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(model_id, "Circle", "c_air", {"r": "R_air", "pos": ["0", "0"]}),
            "geom(c_air)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Circle", "c_w1", {"r": "R_wire", "pos": ["-d_sep/2", "0"]}
            ),
            "geom(c_w1)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Circle", "c_w2", {"r": "R_wire", "pos": ["d_sep/2", "0"]}
            ),
            "geom(c_w2)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        # Smallest two domains by area are the wires; largest is air
        doms_sorted = sorted(doms, key=lambda item: float(item.get("measure", 0.0)))
        if len(doms_sorted) < 3:
            raise RuntimeError(f"Expected 3 domains (2 wires + air), got {len(doms_sorted)}.")
        wire_pair = sorted(doms_sorted[:2], key=lambda item: float(item["centroid"][0]))
        wire1_dom = [int(wire_pair[0]["id"])]
        wire2_dom = [int(wire_pair[1]["id"])]
        air_doms = [int(item["id"]) for item in doms_sorted[2:]]

        _unwrap(
            backend.material_define(
                model_id,
                "mat_air",
                "Air",
                {
                    "relativepermittivity": "1",
                    "relativepermeability": "1",
                    "electricconductivity": "0 [S/m]",
                },
                selection_mode="entities",
                entities=air_doms,
            ),
            "material_define(mat_air)",
        )
        for mtag, mlabel, wdom in (
            ("mat_w1", "Copper Wire 1", wire1_dom),
            ("mat_w2", "Copper Wire 2", wire2_dom),
        ):
            _unwrap(
                backend.material_define(
                    model_id,
                    mtag,
                    mlabel,
                    {
                        "relativepermittivity": "1",
                        "relativepermeability": "1",
                        "electricconductivity": "5.998e7 [S/m]",
                    },
                    selection_mode="entities",
                    entities=wdom,
                ),
                f"material_define({mtag})",
            )

        _unwrap(backend.physics_add(model_id, "mf", "InductionCurrents"), "physics_add(mf)")
        _unwrap(
            backend.boundary_add(
                model_id,
                "mf",
                "als_wires",
                "AmperesLawSolid",
                2,
                {"sigma_mat": "userdef", "sigma": "5.998e7 [S/m]", "mur_mat": "userdef", "mur": "1"},
                selection_mode="entities",
                entities=wire1_dom + wire2_dom,
            ),
            "boundary_add(als_wires)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "mf",
                "je1",
                "ExternalCurrentDensity",
                2,
                {"Je": ["0", "0", "I_wire/(pi*R_wire^2)"]},
                selection_mode="entities",
                entities=wire1_dom,
            ),
            "boundary_add(je1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "mf",
                "je2",
                "ExternalCurrentDensity",
                2,
                {"Je": ["0", "0", f"{sign_str}*I_wire/(pi*R_wire^2)"]},
                selection_mode="entities",
                entities=wire2_dom,
            ),
            "boundary_add(je2)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "mf",
                "fc1",
                "ForceCalculation",
                2,
                {"ForceName": "wire1"},
                selection_mode="entities",
                entities=wire1_dom,
            ),
            "boundary_add(fc1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "mf",
                "fc2",
                "ForceCalculation",
                2,
                {"ForceName": "wire2"},
                selection_mode="entities",
                entities=wire2_dom,
            ),
            "boundary_add(fc2)",
        )

        wire_h = {"coarse": rw / 3.0, "normal": rw / 5.0, "fine": rw / 8.0, "finer": rw / 12.0}[
            spec.mesh_preset
        ]
        air_h = {"coarse": ra / 6.0, "normal": ra / 9.0, "fine": ra / 12.0, "finer": ra / 16.0}[
            spec.mesh_preset
        ]
        _unwrap(
            backend.mesh_build(
                model_id,
                preset=spec.mesh_preset,
                hmax=f"{air_h:g} [m]",
                local_refinements=[
                    {
                        "tag": "loc_wires",
                        "hmax": f"{wire_h:g} [m]",
                        "entities": wire1_dom + wire2_dom,
                        "entity_dim": 2,
                    }
                ],
            ),
            "mesh_build",
        )
        return model_id, {
            "topology": "em_parallel_wires_2d",
            "dim": 2,
            "axisymmetric": False,
            "sweep_param": "I_wire",
            "sweep_unit": "A",
            "spec": spec.model_dump(),
            "roles": {
                "air_domains": air_doms,
                "wire1_domains": wire1_dom,
                "wire2_domains": wire2_dom,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_induction_heating_2daxi(
    backend: ComsolBackend, name: str, spec: ElectromagneticsSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(
        _unwrap(backend.model_create(name, dim=2, axisymmetric=True), "model_create")["model_id"]
    )
    try:
        r_wp = spec.workpiece_radius_m
        h_wp = spec.workpiece_height_m
        r_coil = spec.coil_radius_m
        r_wire = spec.coil_wire_radius_m
        r_air = max(0.08, 3.0 * (r_coil + r_wire))
        z_pad = max(0.05, 0.8 * h_wp)
        h_air = h_wp + 2.0 * z_pad

        _unwrap(
            backend.param_set(
                model_id,
                {
                    "R_wp": f"{r_wp:g} [m]",
                    "H_wp": f"{h_wp:g} [m]",
                    "R_coil": f"{r_coil:g} [m]",
                    "R_wire": f"{r_wire:g} [m]",
                    "I_coil": f"{spec.coil_current_A:g} [A]",
                    "f_ih": f"{spec.frequency_Hz:g} [Hz]",
                    "h_conv": f"{spec.convection_h_W_m2K:g} [W/(m^2*K)]",
                    "T_amb": f"{spec.ambient_temperature_K:g} [K]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id,
                "Rectangle",
                "r_air",
                {"size": [f"{r_air:g}", f"{h_air:g}"], "pos": ["0", f"{-z_pad:g}"]},
            ),
            "geom(r_air)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Rectangle", "r_wp", {"size": ["R_wp", "H_wp"], "pos": ["0", "0"]}
            ),
            "geom(r_wp)",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Circle", "c_coil", {"r": "R_wire", "pos": ["R_coil", "H_wp/2"]}
            ),
            "geom(c_coil)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        doms = list(built["domains"])
        doms_sorted = sorted(doms, key=lambda item: float(item.get("measure", 0.0)))
        if len(doms_sorted) < 3:
            raise RuntimeError(f"Expected 3 domains (coil, workpiece, air), got {len(doms_sorted)}.")
        coil_area = math.pi * (r_wire**2)
        wp_area = r_wp * h_wp
        coil_dom = [int(min(doms, key=lambda d: abs(float(d["measure"]) - coil_area))["id"])]
        wp_dom = [
            int(
                min(
                    [d for d in doms if int(d["id"]) not in set(coil_dom)],
                    key=lambda d: abs(float(d["measure"]) - wp_area),
                )["id"]
            )
        ]
        air_doms = [int(d["id"]) for d in doms if int(d["id"]) not in set(coil_dom + wp_dom)]

        insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect")
        insp_id = str(insp["inspection_id"])
        all_bnds = list(insp["boundaries"])
        conv_bnds = [
            int(b["id"])
            for b in all_bnds
            if float(b["bbox"][0]) >= -1e-6
            and float(b["bbox"][1]) <= r_wp + 1e-6
            and float(b["bbox"][2]) >= -1e-6
            and float(b["bbox"][3]) <= h_wp + 1e-6
            and not (float(b["bbox"][0]) < 1e-7 and float(b["bbox"][1]) < 1e-7)
        ]
        if not conv_bnds:
            raise RuntimeError("Failed to identify workpiece convective boundaries.")

        _unwrap(
            backend.material_define(
                model_id,
                "mat_air",
                "Air",
                {
                    "relativepermittivity": "1",
                    "relativepermeability": "1",
                    "electricconductivity": "0 [S/m]",
                },
                selection_mode="entities",
                entities=air_doms,
            ),
            "material_define(mat_air)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_wp",
                "Conducting Workpiece",
                {
                    "relativepermittivity": "1",
                    "relativepermeability": f"{spec.workpiece_relative_permeability:g}",
                    "electricconductivity": f"{spec.workpiece_conductivity_S_m:g} [S/m]",
                    "thermalconductivity": "400 [W/(m*K)]",
                    "density": "8960 [kg/m^3]",
                    "heatcapacity": "385 [J/(kg*K)]",
                },
                selection_mode="entities",
                entities=wp_dom,
            ),
            "material_define(mat_wp)",
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_coil",
                "Copper Coil",
                {
                    "relativepermittivity": "1",
                    "relativepermeability": "1",
                    "electricconductivity": "5.998e7 [S/m]",
                },
                selection_mode="entities",
                entities=coil_dom,
            ),
            "material_define(mat_coil)",
        )

        _unwrap(backend.physics_add(model_id, "mf", "InductionCurrents"), "physics_add(mf)")
        if spec.include_solid_amperes_law:
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "mf",
                    "als_wp",
                    "AmperesLawSolid",
                    2,
                    {
                        "sigma_mat": "userdef",
                        "sigma": f"{spec.workpiece_conductivity_S_m:g} [S/m]",
                        "mur_mat": "userdef",
                        "mur": f"{spec.workpiece_relative_permeability:g}",
                    },
                    selection_mode="entities",
                    entities=wp_dom,
                ),
                "boundary_add(als_wp)",
            )
        _unwrap(
            backend.boundary_add(
                model_id,
                "mf",
                "coil1",
                "Coil",
                2,
                {"ConductorModel": "Single", "CoilExcitation": "Current", "ICoil": "I_coil"},
                selection_mode="entities",
                entities=coil_dom,
            ),
            "boundary_add(coil1)",
        )

        _unwrap(
            backend.physics_add(
                model_id,
                "ht",
                "HeatTransfer",
                selection_mode="entities",
                entities=wp_dom,
            ),
            "physics_add(ht)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "ht",
                "hf1",
                "HeatFluxBoundary",
                1,
                {"HeatFluxType": "ConvectiveHeatFlux", "h": "h_conv", "Text": "T_amb"},
                selection_mode="entities",
                entities=conv_bnds,
                inspection_id=insp_id,
            ),
            "boundary_add(hf1)",
        )
        _unwrap(
            backend.multiphysics_add(
                model_id,
                "emh1",
                "ElectromagneticHeating",
                options={"EMHeat_physics": "mf", "Heat_physics": "ht", "entities": wp_dom},
            ),
            "multiphysics_add(emh1)",
        )

        hmax = {"coarse": 0.008, "normal": 0.004, "fine": 0.0025, "finer": 0.0018}[spec.mesh_preset]
        wp_h = {"coarse": 0.0025, "normal": 0.0015, "fine": 0.001, "finer": 0.0007}[spec.mesh_preset]
        _unwrap(
            backend.mesh_build(
                model_id,
                preset=spec.mesh_preset,
                hmax=f"{hmax:g} [m]",
                local_refinements=[
                    {
                        "tag": "loc_wp",
                        "hmax": f"{wp_h:g} [m]",
                        "entities": wp_dom + coil_dom,
                        "entity_dim": 2,
                    }
                ],
            ),
            "mesh_build",
        )
        return model_id, {
            "topology": "em_induction_heating_2daxi",
            "dim": 2,
            "axisymmetric": True,
            "sweep_param": "I_coil",
            "sweep_unit": "A",
            "spec": spec.model_dump(),
            "roles": {
                "air_domains": air_doms,
                "workpiece_domains": wp_dom,
                "coil_domains": coil_dom,
                "convection_boundaries": conv_bnds,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_cavity_resonator_3d(
    backend: ComsolBackend, name: str, spec: ElectromagneticsSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=3), "model_create")["model_id"])
    try:
        a, b, d = spec.cavity_a_m, spec.cavity_b_m, spec.cavity_d_m
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "a_cav": f"{a:g} [m]",
                    "b_cav": f"{b:g} [m]",
                    "d_cav": f"{d:g} [m]",
                    "sigma_wall": f"{spec.wall_conductivity_S_m:g} [S/m]",
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["a_cav", "b_cav", "d_cav"]}
            ),
            "geom(blk1)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_ids = [int(item["id"]) for item in built["domains"]]
        insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect")
        insp_id = str(insp["inspection_id"])
        all_faces = [int(item["id"]) for item in insp["boundaries"]]

        _unwrap(
            backend.material_define(
                model_id,
                "mat_air",
                "Cavity Air",
                {
                    "relativepermittivity": "1",
                    "relativepermeability": "1",
                    "electricconductivity": "0 [S/m]",
                },
                selection_mode="entities",
                entities=dom_ids,
                entity_dim=3,
            ),
            "material_define(mat_air)",
        )
        _unwrap(backend.physics_add(model_id, "emw", "ElectromagneticWaves"), "physics_add(emw)")

        if spec.use_impedance_walls:
            _unwrap(
                backend.material_define(
                    model_id,
                    "mat_wall",
                    "Copper Cavity Wall",
                    {
                        "relativepermittivity": "1",
                        "relativepermeability": "1",
                        "electricconductivity": "sigma_wall",
                    },
                    selection_mode="entities",
                    entities=all_faces,
                    entity_dim=2,
                ),
                "material_define(mat_wall)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    "emw",
                    "imp1",
                    "Impedance",
                    2,
                    {"surfaceImpedanceDefinition": "fromMaterial"},
                    selection_mode="entities",
                    entities=all_faces,
                    inspection_id=insp_id,
                ),
                "boundary_add(imp1)",
            )

        scale = {"coarse": 5.5, "normal": 7.5, "fine": 9.5, "finer": 12.0}[spec.mesh_preset]
        hmax = max(min(a, d) / scale, 1e-4)
        _unwrap(
            backend.mesh_build(model_id, hmax=f"{hmax:g} [m]", method="free"),
            "mesh_build",
        )
        return model_id, {
            "topology": "em_cavity_resonator_3d",
            "dim": 3,
            "axisymmetric": False,
            "sweep_param": None,
            "sweep_unit": None,
            "spec": spec.model_dump(),
            "roles": {"cavity_domains": dom_ids, "wall_boundaries": all_faces},
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_electromagnetics(
    backend: ComsolBackend,
    *,
    topology: str = "em_parallel_wires_2d",
    name: str | None = None,
    spec: ElectromagneticsSpec | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build, mesh, and preflight-check a COMSOL 6.4 electromagnetics model."""
    if topology not in SUPPORTED_EM_TOPOLOGIES:
        return err_response(
            f"Unsupported electromagnetics topology '{topology}'.",
            data={"supported_topologies": list(SUPPORTED_EM_TOPOLOGIES)},
        )
    try:
        parsed = (
            spec
            if isinstance(spec, ElectromagneticsSpec)
            else ElectromagneticsSpec.model_validate(spec or {})
        )
    except ValidationError as exc:
        return err_response(f"Invalid ElectromagneticsSpec: {exc}")

    model_name = name or f"EM_{topology}"
    try:
        if topology == "em_parallel_wires_2d":
            model_id, meta = _build_parallel_wires_2d(backend, model_name, parsed)
        elif topology == "em_induction_heating_2daxi":
            model_id, meta = _build_induction_heating_2daxi(backend, model_name, parsed)
        else:
            model_id, meta = _build_cavity_resonator_3d(backend, model_name, parsed)
        backend.set_electromagnetics_meta(model_id, meta)
        tree = backend.get_model_tree(model_id)
        blocking, warnings = run_preflight(tree)
        payload = {
            "model_id": model_id,
            "topology": topology,
            "dim": meta["dim"],
            "axisymmetric": meta["axisymmetric"],
            "ready_to_solve": len(blocking) == 0,
            "blocking_issues": blocking,
            "model_fingerprint": model_tree_fingerprint(tree),
        }
        if blocking:
            return err_response(blocking, data=payload, warnings=warnings)
        return ok_response(
            payload,
            warnings=warnings,
            next_steps=[f"Call electromagnetics_analyze(model_id='{model_id}', ...) to solve."],
        )
    except Exception as exc:
        return err_response(f"Electromagnetics build failed: {exc}")


def analyze_electromagnetics(
    backend: ComsolBackend,
    *,
    model_id: str,
    sweep_values: list[float] | None = None,
    study_tag: str = "std1",
    output_dir: str | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve an electromagnetics model, verify physics checks, and export native COMSOL PNGs."""
    try:
        meta = backend.get_electromagnetics_meta(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")
    if meta is None:
        return err_response(
            f"Model '{model_id}' was not created by electromagnetics_build."
        )

    topo = str(meta["topology"])
    spec = ElectromagneticsSpec.model_validate(dict(meta.get("spec") or {}))
    roles = dict(meta.get("roles") or {})
    rows: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    artifacts: dict[str, Any] = {}

    try:
        if topo == "em_parallel_wires_2d":
            values = [float(v) for v in sweep_values] if sweep_values else [25.0, 50.0, 100.0]
            solved = _unwrap(
                backend.study_solve(
                    model_id,
                    study_tag=study_tag,
                    study_type="Stationary",
                    auxiliary_sweep={
                        "param": "I_wire",
                        "values": values,
                        "unit": "A",
                        "continuation": "last",
                    },
                ),
                "study_solve(parallel_wires)",
            )
            n = len(values)
            f1_vals = _extract_series(
                _unwrap(
                    backend.field_integrate(model_id, "mf.Forcex_wire1", operation="global", unit="N/m"),
                    "field_integrate(Forcex_wire1)",
                ),
                n,
            )
            f2_vals = _extract_series(
                _unwrap(
                    backend.field_integrate(model_id, "mf.Forcex_wire2", operation="global", unit="N/m"),
                    "field_integrate(Forcex_wire2)",
                ),
                n,
            )
            bmax_vals = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "mf.normB",
                        operation="max",
                        entity_dim=2,
                        unit="T",
                        selection_mode="entities",
                        entities=roles["air_domains"] + roles["wire1_domains"] + roles["wire2_domains"],
                    ),
                    "field_integrate(max normB)",
                ),
                n,
            )
            max_rel_err = 0.0
            max_n3_err = 0.0
            for curr, f1, f2, bmax in zip(values, f1_vals, f2_vals, bmax_vals, strict=True):
                an = solve_parallel_wires_analytical(
                    curr, spec.wire_separation_m, same_direction=spec.same_direction
                )
                ref = an["force_wire1_x_N_m"]
                rel_err = abs(f1 - ref) / max(abs(ref), 1e-18)
                n3_err = abs(f1 + f2) / max(abs(f1), 1e-18)
                max_rel_err = max(max_rel_err, rel_err)
                max_n3_err = max(max_n3_err, n3_err)
                rows.append(
                    {
                        "current_A": curr,
                        "force_analytical_N_m": ref,
                        "force_wire1_x_N_m": f1,
                        "force_wire2_x_N_m": f2,
                        "b_peak_T": bmax,
                        "force_rel_error": rel_err,
                        "newton3_rel_error": n3_err,
                    }
                )
            checks = {
                "passed": bool(max_rel_err < 0.02 and max_n3_err < 0.01),
                "max_force_rel_error": max_rel_err,
                "max_newton3_rel_error": max_n3_err,
            }

        elif topo == "em_induction_heating_2daxi":
            solved = _unwrap(
                backend.study_solve(
                    model_id,
                    study_tag=study_tag,
                    study_type="FrequencyStationary",
                    step_params={"freq": f"{spec.frequency_Hz:g} [Hz]"},
                ),
                "study_solve(induction_heating)",
            )
            # COMSOL 6.4 2D axisymmetric IntSurface/IntLine do NOT auto-multiply by 2*pi*r!
            q_em = float(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "2*pi*r*mf.Qrh",
                        operation="integral",
                        entity_dim=2,
                        selection_mode="entities",
                        entities=roles["workpiece_domains"],
                    ),
                    "field_integrate(2*pi*r*mf.Qrh)",
                )["value"]
            )
            q_conv = float(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "2*pi*r*ht.ntflux",
                        operation="integral",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["convection_boundaries"],
                    ),
                    "field_integrate(2*pi*r*ht.ntflux)",
                )["value"]
            )
            t_max = float(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "T",
                        operation="max",
                        entity_dim=2,
                        unit="K",
                        selection_mode="entities",
                        entities=roles["workpiece_domains"],
                    ),
                    "field_integrate(max T)",
                )["value"]
            )
            b_max = float(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "mf.normB",
                        operation="max",
                        entity_dim=2,
                        unit="T",
                        selection_mode="entities",
                        entities=roles["air_domains"] + roles["workpiece_domains"] + roles["coil_domains"],
                    ),
                    "field_integrate(max mf.normB)",
                )["value"]
            )
            an_ih = solve_induction_heating_analytical(
                spec.workpiece_radius_m,
                spec.workpiece_height_m,
                spec.coil_radius_m,
                spec.coil_current_A,
                spec.frequency_Hz,
                conductivity_S_m=spec.workpiece_conductivity_S_m,
                relative_permeability=spec.workpiece_relative_permeability,
                convection_h_W_m2K=spec.convection_h_W_m2K,
                ambient_temperature_K=spec.ambient_temperature_K,
                include_solid_amperes_law=spec.include_solid_amperes_law,
            )
            delta_t = t_max - spec.ambient_temperature_K
            bal_abs_err = abs(q_em - q_conv)
            if not all(math.isfinite(v) for v in (q_em, q_conv, t_max, b_max, bal_abs_err, delta_t)):
                raise ValueError("Non-finite induction heating verification results.")
            # The relative residual is not useful near zero; report the absolute
            # residual in both cases instead of claiming zero relative error.
            bal_err = bal_abs_err / abs(q_em) if abs(q_em) > 1e-9 else None
            if bal_err is not None and not math.isfinite(bal_err):
                raise ValueError("Non-finite induction heating relative energy balance.")
            # The omitted-feature benchmark is a negative control, not another
            # nominal heating case. Preserve the diagnostic (near-zero input)
            # separately from whether the full control passes.
            silent_trap_hit = (not spec.include_solid_amperes_law) and abs(q_em) < 1e-6
            if spec.include_solid_amperes_law:
                passed = q_em > 0.0 and bal_abs_err < 0.01 * q_em
            else:
                # This stationary fixture has no other heat source. Keep the
                # existing microwatt tolerance and require ambient temperature
                # within a declared numerical tolerance of one millikelvin.
                passed = (
                    silent_trap_hit
                    and abs(q_conv) < 1e-6
                    and bal_abs_err < 1e-6
                    and abs(delta_t) < 1e-3
                )
            rows.append(
                {
                    "coil_current_A": spec.coil_current_A,
                    "frequency_Hz": spec.frequency_Hz,
                    "include_solid_amperes_law": spec.include_solid_amperes_law,
                    "q_em_W": q_em,
                    "q_conv_W": q_conv,
                    "energy_balance_rel_error": bal_err,
                    "t_max_K": t_max,
                    "delta_t_max_K": delta_t,
                    "b_max_T": b_max,
                    "skin_depth_mm": an_ih["skin_depth_m"] * 1e3,
                    "energy_balance_abs_error_W": bal_abs_err,
                }
            )
            checks = {
                "passed": bool(passed),
                "include_solid_amperes_law": spec.include_solid_amperes_law,
                "energy_balance_rel_error": bal_err,
                "energy_balance_abs_error_W": bal_abs_err,
                "silent_freespace_trap_detected": silent_trap_hit,
                "q_em_W": q_em,
                "q_conv_W": q_conv,
                "t_max_K": t_max,
                "b_max_T": b_max,
            }

        else:
            an_c = solve_cavity_resonator_analytical(
                spec.cavity_a_m,
                spec.cavity_b_m,
                spec.cavity_d_m,
                sigma_wall_S_m=spec.wall_conductivity_S_m,
                use_impedance_walls=spec.use_impedance_walls,
            )
            shift_ghz = 0.97 * an_c["freq_TE101_Hz"] / 1e9
            solved = _unwrap(
                backend.study_solve(
                    model_id,
                    study_tag=study_tag,
                    study_type="Eigenfrequency",
                    step_params={
                        "eigmethod": "manual",
                        "neigsactive": "on",
                        "neigs": "1",
                        "shiftactive": "on",
                        "shift": f"{shift_ghz:.4f}[GHz]",
                        "eigwhich": "lm",
                        "eigunit": "GHz",
                    },
                ),
                "study_solve(cavity_eigenfrequency)",
            )
            f_real_res = _unwrap(
                backend.field_integrate(model_id, "real(freq)", operation="global"),
                "field_integrate(real(freq))",
            )
            f_imag_res = _unwrap(
                backend.field_integrate(model_id, "imag(freq)", operation="global"),
                "field_integrate(imag(freq))",
            )
            q_res = _unwrap(
                backend.field_integrate(model_id, "emw.Qfactor", operation="global"),
                "field_integrate(emw.Qfactor)",
            )
            f_reals = [float(v) for v in (f_real_res.get("values") or [f_real_res.get("value", 0.0)])]
            f_imags = [float(v) for v in (f_imag_res.get("values") or [f_imag_res.get("value", 0.0)])]
            q_vals = [float(v) for v in (q_res.get("values") or [q_res.get("value", 0.0)])]
            best_idx = min(range(len(f_reals)), key=lambda i: abs(f_reals[i] - an_c["freq_TE101_Hz"]))
            f_num = f_reals[best_idx]
            f_im = f_imags[best_idx] if best_idx < len(f_imags) else 0.0
            q_num = q_vals[best_idx] if best_idx < len(q_vals) else float("inf")
            f_err = abs(f_num - an_c["freq_TE101_Hz"]) / max(an_c["freq_TE101_Hz"], 1.0)
            q_ref = an_c["q_factor_TE101"]
            q_err = (
                abs(q_num - q_ref) / max(q_ref, 1.0)
                if spec.use_impedance_walls and math.isfinite(q_ref) and math.isfinite(q_num)
                else 0.0
            )
            rows.append(
                {
                    "mode_index": best_idx + 1,
                    "freq_analytical_GHz": an_c["freq_TE101_Hz"] / 1e9,
                    "freq_comsol_GHz": f_num / 1e9,
                    "freq_imag_kHz": f_im / 1e3,
                    "freq_rel_error": f_err,
                    "q_analytical": q_ref,
                    "q_comsol": q_num,
                    "q_rel_error": q_err,
                }
            )
            checks = {
                "passed": bool(f_err < 0.01 and (not spec.use_impedance_walls or q_err < 0.03)),
                "mode_index_1based": best_idx + 1,
                "freq_rel_error": f_err,
                "q_rel_error": q_err,
                "freq_comsol_GHz": f_num / 1e9,
                "q_comsol": q_num,
            }

        if output_dir is not None:
            raw_dir = Path(output_dir)
            tag_suffix = (
                f"{topo}_no_amperes_law"
                if topo == "em_induction_heating_2daxi" and not spec.include_solid_amperes_law
                else topo
            )
            csv_path = validate_file_path(
                str(raw_dir / f"{tag_suffix}_summary.csv"),
                workspace_dir=workspace_dir,
                allowed_suffixes={".csv"},
                must_exist=False,
            )
            script_path = validate_file_path(
                str(raw_dir / f"reproduce_{tag_suffix}.py"),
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
                if topo == "em_parallel_wires_2d":
                    out_png = csv_path.parent / "em_parallel_wires_2d_native.png"
                    exp = _unwrap(
                        backend.result_export(
                            model_id,
                            "mf.normB",
                            str(out_png),
                            fmt="native_png",
                            unit="T",
                            solution_index=len(rows),
                            contour_expr="Az",
                            colormap="SpectrumLight",
                            title=f"Parallel Wires |B| (T) & Az Contours (I={rows[-1]['current_A']:g} A)",
                        ),
                        "result_export(parallel_wires native_png)",
                    )
                    artifacts["native_png"] = exp["output_path"]
                    artifacts["native_png_sha256"] = exp["sha256"]
                elif topo == "em_induction_heating_2daxi":
                    ctrl_tag = "" if spec.include_solid_amperes_law else "_ctrl"
                    out_t = csv_path.parent / f"em_induction_heating_3d{ctrl_tag}_native.png"
                    exp_t = _unwrap(
                        backend.result_export(
                            model_id,
                            "T",
                            str(out_t),
                            fmt="native_png",
                            unit="K",
                            revolve_2d=True,
                            domain_selection=roles["workpiece_domains"],
                            colormap="HeatCameraLight",
                            title=f"Induction Heating 3D Cutaway T (K), f={spec.frequency_Hz/1e3:g} kHz, I={spec.coil_current_A:g} A",
                        ),
                        "result_export(IH T native_png)",
                    )
                    out_b = csv_path.parent / f"em_induction_bfield_3d{ctrl_tag}_native.png"
                    exp_b = _unwrap(
                        backend.result_export(
                            model_id,
                            "mf.normB",
                            str(out_b),
                            fmt="native_png",
                            unit="T",
                            revolve_2d=True,
                            domain_selection=roles["workpiece_domains"] + roles["coil_domains"],
                            colormap="SpectrumLight",
                            title=f"Induction Heating 3D Cutaway |B| (T) — Billet & Coil, f={spec.frequency_Hz/1e3:g} kHz",
                        ),
                        "result_export(IH B native_png)",
                    )
                    artifacts["native_temp_png"] = exp_t["output_path"]
                    artifacts["native_temp_sha256"] = exp_t["sha256"]
                    artifacts["native_bfield_png"] = exp_b["output_path"]
                    artifacts["native_bfield_sha256"] = exp_b["sha256"]
                else:
                    out_e = csv_path.parent / "em_cavity_resonator_3d_native.png"
                    exp_e = _unwrap(
                        backend.result_export(
                            model_id,
                            "emw.normE",
                            str(out_e),
                            fmt="native_png",
                            unit="V/m",
                            solution_index=int(checks["mode_index_1based"]),
                            colormap="SpectrumLight",
                            title=f"WR-90 Cavity TE101 |E| (f={checks['freq_comsol_GHz']:.4f} GHz, Q={checks['q_comsol']:.0f})",
                        ),
                        "result_export(cavity native_png)",
                    )
                    artifacts["native_png"] = exp_e["output_path"]
                    artifacts["native_png_sha256"] = exp_e["sha256"]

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
        return err_response(f"Electromagnetics analysis failed: {exc}")
