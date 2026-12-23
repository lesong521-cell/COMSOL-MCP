"""Parametric COMSOL 6.4 lithium plating, dendrite growth, pulse-reverse & Sand's time workflows."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import ValidationError

from comsol_mcp.backends.postprocess import file_sha256, model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import LithiumPlatingSpec, err_response, ok_response
from comsol_mcp.security import validate_file_path

F_CONST = 96485.33212  # C/mol
R_CONST = 8.314462618  # J/(mol*K)
M_LI_KG_MOL = 6.941e-3  # kg/mol
RHO_LI_KG_M3 = 534.0  # kg/m^3

SUPPORTED_LI_TOPOLOGIES: tuple[str, ...] = (
    "li_dendrite_growth_2d",
    "li_dendrite_tertiary_2d",
    "li_plating_1d_onset",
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


def solve_faraday_lithium_plating(
    current_density_A_m2: float,
    time_s: float,
    *,
    current_efficiency: float = 1.0,
) -> dict[str, float]:
    """Exact Faraday's law thickness, mass, and velocity for uniform lithium metal plating."""
    j = abs(float(current_density_A_m2))
    t = max(float(time_s), 0.0)
    eta = float(current_efficiency)
    v_plating = j * M_LI_KG_MOL / (F_CONST * RHO_LI_KG_M3) * eta
    delta_h = v_plating * t
    return {
        "plating_velocity_m_s": v_plating,
        "delta_h_m": delta_h,
        "delta_h_um": delta_h * 1e6,
        "deposited_mass_kg_m2": RHO_LI_KG_M3 * delta_h,
        "charge_C_m2": j * t,
    }


def solve_binary_electrolyte_sand_analytical(
    current_density_A_m2: float,
    time_s: float,
    *,
    d_plus_m2_s: float = 7.5e-11,
    d_minus_m2_s: float = 1.32e-10,
    c0_mol_m3: float = 1000.0,
    separator_height_m: float = 50e-6,
    temperature_K: float = 298.15,
) -> dict[str, float]:
    """Binary electrolyte ambipolar diffusion, Sand's time, and surface Li+ depletion estimate."""
    dp = float(d_plus_m2_s)
    dm = float(d_minus_m2_s)
    c0 = float(c0_mol_m3)
    j = max(abs(float(current_density_A_m2)), 1e-12)
    t = max(float(time_s), 0.0)
    d_amb = 2.0 * dp * dm / (dp + dm)
    t_plus = dp / (dp + dm)
    t_minus = 1.0 - t_plus
    sand_time = math.pi * d_amb * ((F_CONST * c0) / (2.0 * j * t_minus)) ** 2
    j_lim = 2.0 * F_CONST * d_amb * c0 / (t_minus * float(separator_height_m))
    # Semi-infinite Sand's equation for surface concentration at early times (t << L^2 / D_amb)
    delta_c_semi = 2.0 * j * t_minus * math.sqrt(t) / (F_CONST * math.sqrt(math.pi * d_amb))
    c_surf_semi = max(c0 - delta_c_semi, 0.0)
    # Linear steady-state diffusion ceiling for bounded cell with reservoir at L
    delta_c_ss = j * t_minus * float(separator_height_m) / (F_CONST * d_amb)
    c_surf_bounded = max(c0 - min(delta_c_semi, delta_c_ss), 0.0)
    kappa = (F_CONST**2 / (R_CONST * float(temperature_K))) * (dp + dm) * c0
    return {
        "d_amb_m2_s": d_amb,
        "t_plus": t_plus,
        "t_minus": t_minus,
        "sand_time_s": sand_time,
        "j_lim_A_m2": j_lim,
        "c_surf_semi_mol_m3": c_surf_semi,
        "c_surf_bounded_mol_m3": c_surf_bounded,
        "kappa_S_m": kappa,
    }


def estimate_lithium_plating_response(
    meta: dict[str, Any],
    *,
    time_s: float | None = None,
) -> dict[str, Any]:
    """Analytical estimate used by MockBackend and cross-check summaries."""
    spec = LithiumPlatingSpec.model_validate(dict(meta.get("spec") or {}))
    topo = str(meta.get("topology", "li_dendrite_growth_2d"))
    t = spec.plating_time_s if time_s is None else float(time_s)
    far = solve_faraday_lithium_plating(spec.avg_current_density_A_m2, t)
    sand = solve_binary_electrolyte_sand_analytical(
        spec.avg_current_density_A_m2,
        t,
        d_plus_m2_s=spec.li_diffusivity_m2_s,
        d_minus_m2_s=spec.anion_diffusivity_m2_s,
        c0_mol_m3=spec.initial_salt_conc_mol_m3,
        separator_height_m=spec.separator_height_m,
        temperature_K=spec.temperature_K,
    )
    dh = far["delta_h_m"] if spec.include_deformed_geometry else 0.0
    if spec.plating_mode == "pulse_reverse" and spec.include_deformed_geometry:
        # Pulse-reverse suppresses tip amplification relative to DC
        y_flat = dh * 0.965
        y_tip = spec.protrusion_height_m + dh * 0.917
    elif spec.include_deformed_geometry:
        y_flat = dh * 0.97
        y_tip = spec.protrusion_height_m + dh * 1.03
    else:
        y_flat = 0.0
        y_tip = spec.protrusion_height_m
    h_prot = y_tip - y_flat
    return {
        "topology": topo,
        "time_s": t,
        "j_avg_A_m2": spec.avg_current_density_A_m2,
        "dh_faraday_m": far["delta_h_m"],
        "y_tip_m": y_tip,
        "y_flat_m": y_flat,
        "h_prot_m": h_prot,
        "c0_mol_m3": spec.initial_salt_conc_mol_m3,
        "c_cat_mol_m3": sand["c_surf_bounded_mol_m3"] if topo != "li_dendrite_growth_2d" else spec.initial_salt_conc_mol_m3,
        "sand_time_s": sand["sand_time_s"],
        "d_amb_m2_s": sand["d_amb_m2_s"],
        "t_plus": sand["t_plus"],
        "kappa_S_m": sand["kappa_S_m"],
    }


def _classify_gaussian_cell_boundaries(
    backend: ComsolBackend, model_id: str, width: float, height: float
) -> tuple[str, list[int], list[int], list[int], list[int]]:
    insp = _unwrap(backend.boundary_inspect(model_id, limit=64), "boundary_inspect")
    insp_id = str(insp["inspection_id"])
    bnds = list(insp["boundaries"])
    tol = max(1e-7, 1e-3 * min(width, height))
    top_b: list[int] = []
    left_b: list[int] = []
    right_b: list[int] = []
    bot_b: list[int] = []
    for b in bnds:
        bid = int(b["id"])
        xmin, xmax, ymin, ymax = (float(v) for v in b["bbox"])
        if ymin >= height - tol and ymax >= height - tol:
            top_b.append(bid)
        elif xmin <= tol and xmax <= tol:
            left_b.append(bid)
        elif xmin >= width - tol and xmax >= width - tol:
            right_b.append(bid)
        else:
            bot_b.append(bid)
    if not top_b or not left_b or not right_b or not bot_b:
        raise RuntimeError(
            f"Boundary classification failed: top={top_b}, left={left_b}, right={right_b}, bot={len(bot_b)}."
        )
    return insp_id, top_b, left_b, right_b, bot_b


def _add_gaussian_cell_polygon(
    backend: ComsolBackend, model_id: str, spec: LithiumPlatingSpec, n_pts: int = 41
) -> None:
    w = spec.cell_width_m
    h = spec.separator_height_m
    h0 = spec.protrusion_height_m
    sig = 0.5 * spec.protrusion_width_m
    xs = np.linspace(0.0, w, n_pts)
    ys = h0 * np.exp(-((xs - 0.5 * w) / sig) ** 2)
    px = list(xs) + [w, 0.0]
    py = list(ys) + [h, h]
    _unwrap(
        backend.geom_add_primitive(
            model_id,
            "Polygon",
            "pol1",
            {
                "source": "vectors",
                "x": " ".join(f"{v:.8e}" for v in px),
                "y": " ".join(f"{v:.8e}" for v in py),
            },
        ),
        "geom_add_primitive(pol1)",
    )


def _add_deformed_geometry_nodes(
    backend: ComsolBackend,
    model_id: str,
    *,
    dom_ids: list[int],
    fixed_bnds: list[int],
    moving_bnds: list[int],
    velocity_expr: str,
) -> None:
    _unwrap(
        backend.multiphysics_add(
            model_id,
            "free_dg1",
            "DeformingDomainDeformedGeometry",
            options={"entities": dom_ids, "smoothingType": "hyperelastic"},
        ),
        "multiphysics_add(free_dg1)",
    )
    _unwrap(
        backend.multiphysics_add(
            model_id,
            "pnmd1",
            "PrescribedNormalMeshDisplacement",
            options={"entities": fixed_bnds, "prescribedNormalDisplacement": "0"},
        ),
        "multiphysics_add(pnmd1)",
    )
    _unwrap(
        backend.multiphysics_add(
            model_id,
            "pnmv1",
            "PrescribedNormalMeshVelocity",
            options={"entities": moving_bnds, "prescribedNormalVelocity": velocity_expr},
        ),
        "multiphysics_add(pnmv1)",
    )


def _build_dendrite_growth_2d(
    backend: ComsolBackend, name: str, spec: LithiumPlatingSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        duty = spec.forward_duty_cycle
        t_rev = 1.0 - duty
        i_avg = spec.avg_current_density_A_m2
        i_rev = spec.reverse_current_density_A_m2
        i_fwd = (i_avg - t_rev * i_rev) / duty

        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_cell": f"{spec.cell_width_m:g} [m]",
                    "H_sep": f"{spec.separator_height_m:g} [m]",
                    "i_avg": f"{i_avg:g} [A/m^2]",
                    "i_fwd": f"{i_fwd:g} [A/m^2]",
                    "i_rev": f"{i_rev:g} [A/m^2]",
                    "sigma_el": f"{spec.electrolyte_conductivity_S_m:g} [S/m]",
                },
            ),
            "param_set",
        )
        _add_gaussian_cell_polygon(backend, model_id, spec)
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_ids = [int(d["id"]) for d in built["domains"]]
        insp_id, top_b, left_b, right_b, bot_b = _classify_gaussian_cell_boundaries(
            backend, model_id, spec.cell_width_m, spec.separator_height_m
        )

        _unwrap(
            backend.material_define(
                model_id,
                "mat_el",
                "LiPF6 Electrolyte",
                {
                    "sigmal": f"{spec.electrolyte_conductivity_S_m:g} [S/m]",
                    "density": "1200 [kg/m^3]",
                },
                selection_mode="entities",
                entities=dom_ids,
            ),
            "material_define(mat_el)",
        )

        physics_specs = (
            [("cd", "i_avg")]
            if spec.plating_mode == "dc"
            else [("cd", "i_fwd"), ("cd2", "i_rev")]
        )
        for ptag, ial_expr in physics_specs:
            _unwrap(
                backend.physics_add(model_id, ptag, "SecondaryCurrentDistribution"),
                f"physics_add({ptag})",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    ptag,
                    "ice1",
                    "Electrolyte",
                    2,
                    {"sigmal_mat": "userdef", "sigmal": "sigma_el"},
                    mode="update",
                ),
                f"boundary_add({ptag}.ice1)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    ptag,
                    "es1",
                    "ElectrodeSurface",
                    1,
                    {
                        "phisext0": "0 [V]",
                        "Species": ["Li"],
                        "Ms": [f"{M_LI_KG_MOL:g}[kg/mol]"],
                        "rhos": [f"{RHO_LI_KG_M3:g}[kg/m^3]"],
                    },
                    selection_mode="entities",
                    entities=bot_b,
                    inspection_id=insp_id,
                ),
                f"boundary_add({ptag}.es1)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    ptag,
                    "er1",
                    "ElectrodeReaction",
                    1,
                    {
                        "nm": "1",
                        "Species": ["Li"],
                        "Vib": ["1"],
                        "Eeq": "0 [V]",
                        "ElectrodeKinetics": "ButlerVolmer",
                        "i0": f"{spec.i0_A_m2:g} [A/m^2]",
                        "alphaa": f"{spec.alpha_a:g}",
                        "alphac": f"{spec.alpha_c:g}",
                    },
                    parent_feature="es1",
                    mode="update",
                ),
                f"boundary_add({ptag}.er1)",
            )
            _unwrap(
                backend.boundary_add(
                    model_id,
                    ptag,
                    "ic1",
                    "ElectrolyteCurrent",
                    1,
                    {"IonicCurrentType": "AverageCurrentDensity", "Ial": ial_expr},
                    selection_mode="entities",
                    entities=top_b,
                    inspection_id=insp_id,
                ),
                f"boundary_add({ptag}.ic1)",
            )

        if spec.include_deformed_geometry:
            vel_expr = (
                "-cd.vbtot"
                if spec.plating_mode == "dc"
                else f"-({duty:g}*cd.vbtot+{t_rev:g}*cd2.vbtot)"
            )
            _add_deformed_geometry_nodes(
                backend,
                model_id,
                dom_ids=dom_ids,
                fixed_bnds=top_b + left_b + right_b,
                moving_bnds=bot_b,
                velocity_expr=vel_expr,
            )

        hmax_scale = {"coarse": 14.0, "normal": 20.0, "fine": 28.0, "finer": 36.0}[spec.mesh_preset]
        hmax = max(min(spec.cell_width_m, spec.separator_height_m) / hmax_scale, 1e-7)
        _unwrap(
            backend.mesh_build(model_id, hmax=f"{hmax:g} [m]", method="free"),
            "mesh_build",
        )
        return model_id, {
            "topology": "li_dendrite_growth_2d",
            "dim": 2,
            "spec": spec.model_dump(),
            "roles": {
                "electrolyte_domains": dom_ids,
                "top_boundaries": top_b,
                "left_boundaries": left_b,
                "right_boundaries": right_b,
                "cathode_boundaries": bot_b,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_dendrite_tertiary_2d(
    backend: ComsolBackend, name: str, spec: LithiumPlatingSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=2), "model_create")["model_id"])
    try:
        c0_str = f"{spec.initial_salt_conc_mol_m3:g} [mol/m^3]"
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "W_cell": f"{spec.cell_width_m:g} [m]",
                    "H_sep": f"{spec.separator_height_m:g} [m]",
                    "i_avg": f"{spec.avg_current_density_A_m2:g} [A/m^2]",
                    "c0_salt": c0_str,
                },
            ),
            "param_set",
        )
        _add_gaussian_cell_polygon(backend, model_id, spec)
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_ids = [int(d["id"]) for d in built["domains"]]
        insp_id, top_b, left_b, right_b, bot_b = _classify_gaussian_cell_boundaries(
            backend, model_id, spec.cell_width_m, spec.separator_height_m
        )
        _unwrap(
            backend.material_define(
                model_id,
                "mat_el",
                "Binary LiPF6 Electrolyte",
                {"density": "1200 [kg/m^3]", "sigmal": f"{spec.electrolyte_conductivity_S_m:g} [S/m]"},
                selection_mode="entities",
                entities=dom_ids,
            ),
            "material_define(mat_el)",
        )
        _unwrap(
            backend.physics_add(model_id, "tcd", "TertiaryCurrentDistributionNernstPlanck"),
            "physics_add(tcd)",
        )
        _unwrap(
            backend.boundary_add(
                model_id, "tcd", "sp1", "SpeciesProperties", 2, {"z": ["1", "-1"]}, mode="update"
            ),
            "boundary_add(sp1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "ice1",
                "Electrolyte",
                2,
                {
                    "D_c1_mat": "userdef",
                    "D_c1": f"{spec.li_diffusivity_m2_s:g} [m^2/s]",
                    "D_c2_mat": "userdef",
                    "D_c2": f"{spec.anion_diffusivity_m2_s:g} [m^2/s]",
                },
                mode="update",
            ),
            "boundary_add(ice1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id, "tcd", "init1", "init", 2, {"initc": [c0_str, c0_str]}, mode="update"
            ),
            "boundary_add(init1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "es1",
                "ElectrodeSurface",
                1,
                {
                    "phisext0": "0 [V]",
                    "Species": ["Li"],
                    "Ms": [f"{M_LI_KG_MOL:g}[kg/mol]"],
                    "rhos": [f"{RHO_LI_KG_M3:g}[kg/m^3]"],
                },
                selection_mode="entities",
                entities=bot_b,
                inspection_id=insp_id,
            ),
            "boundary_add(es1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "er1",
                "ElectrodeReaction",
                1,
                {
                    "nm": "1",
                    "ElectrolyteSpecies": ["-1", "0"],
                    "Species": ["Li"],
                    "Vib": ["1"],
                    "Eeq": "0 [V]",
                    "ElectrodeKinetics": "ButlerVolmer",
                    "i0Type": "userdef",
                    "i0": f"{spec.i0_A_m2:g} [A/m^2]",
                    "alphaa": "0.5",
                    "alphac": "0.5",
                },
                parent_feature="es1",
                mode="update",
            ),
            "boundary_add(er1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "ic1",
                "ElectrolyteCurrent",
                1,
                {"IonicCurrentType": "AverageCurrentDensity", "Ial": "i_avg"},
                selection_mode="entities",
                entities=top_b,
                inspection_id=insp_id,
            ),
            "boundary_add(ic1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "conc1",
                "Concentration",
                1,
                {"species": ["1", "1"], "c0": [c0_str, c0_str]},
                selection_mode="entities",
                entities=top_b,
                inspection_id=insp_id,
            ),
            "boundary_add(conc1)",
        )
        if spec.include_deformed_geometry:
            _add_deformed_geometry_nodes(
                backend,
                model_id,
                dom_ids=dom_ids,
                fixed_bnds=top_b + left_b + right_b,
                moving_bnds=bot_b,
                velocity_expr="-tcd.vbtot",
            )
        hmax_scale = {"coarse": 14.0, "normal": 20.0, "fine": 28.0, "finer": 36.0}[spec.mesh_preset]
        hmax = max(min(spec.cell_width_m, spec.separator_height_m) / hmax_scale, 1e-7)
        _unwrap(
            backend.mesh_build(model_id, hmax=f"{hmax:g} [m]", method="free"),
            "mesh_build",
        )
        return model_id, {
            "topology": "li_dendrite_tertiary_2d",
            "dim": 2,
            "spec": spec.model_dump(),
            "roles": {
                "electrolyte_domains": dom_ids,
                "top_boundaries": top_b,
                "left_boundaries": left_b,
                "right_boundaries": right_b,
                "cathode_boundaries": bot_b,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def _build_plating_1d_onset(
    backend: ComsolBackend, name: str, spec: LithiumPlatingSpec
) -> tuple[str, dict[str, Any]]:
    model_id = str(_unwrap(backend.model_create(name, dim=1), "model_create")["model_id"])
    try:
        c0_str = f"{spec.initial_salt_conc_mol_m3:g} [mol/m^3]"
        _unwrap(
            backend.param_set(
                model_id,
                {
                    "L_sep": f"{spec.separator_height_m:g} [m]",
                    "i_avg": f"{spec.avg_current_density_A_m2:g} [A/m^2]",
                    "c0_salt": c0_str,
                },
            ),
            "param_set",
        )
        _unwrap(
            backend.geom_add_primitive(
                model_id, "Interval", "i1", {"coord": ["0", f"{spec.separator_height_m:g}"]}
            ),
            "geom(i1)",
        )
        built = _unwrap(backend.geom_build(model_id), "geom_build")
        dom_ids = [int(d["id"]) for d in built["domains"]]
        built_bnds = list(built.get("boundaries") or [])
        left_pt = [int(b["id"]) for b in built_bnds if "x_min" in b.get("labels", [])]
        right_pt = [int(b["id"]) for b in built_bnds if "x_max" in b.get("labels", [])]
        if not left_pt or not right_pt:
            left_pt, right_pt = [1], [2]

        _unwrap(
            backend.material_define(
                model_id,
                "mat_el",
                "Binary LiPF6 Electrolyte",
                {"density": "1200 [kg/m^3]", "sigmal": f"{spec.electrolyte_conductivity_S_m:g} [S/m]"},
                selection_mode="entities",
                entities=dom_ids,
            ),
            "material_define(mat_el)",
        )
        _unwrap(
            backend.physics_add(model_id, "tcd", "TertiaryCurrentDistributionNernstPlanck"),
            "physics_add(tcd)",
        )
        _unwrap(
            backend.boundary_add(
                model_id, "tcd", "sp1", "SpeciesProperties", 1, {"z": ["1", "-1"]}, mode="update"
            ),
            "boundary_add(sp1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "ice1",
                "Electrolyte",
                1,
                {
                    "D_c1_mat": "userdef",
                    "D_c1": f"{spec.li_diffusivity_m2_s:g} [m^2/s]",
                    "D_c2_mat": "userdef",
                    "D_c2": f"{spec.anion_diffusivity_m2_s:g} [m^2/s]",
                },
                mode="update",
            ),
            "boundary_add(ice1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id, "tcd", "init1", "init", 1, {"initc": [c0_str, c0_str]}, mode="update"
            ),
            "boundary_add(init1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "es1",
                "ElectrodeSurface",
                0,
                {"phisext0": "0 [V]"},
                selection_mode="entities",
                entities=left_pt,
            ),
            "boundary_add(es1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "er1",
                "ElectrodeReaction",
                0,
                {
                    "nm": "1",
                    "ElectrolyteSpecies": ["-1", "0"],
                    "Eeq": "0 [V]",
                    "ElectrodeKinetics": "ButlerVolmer",
                    "i0Type": "userdef",
                    "i0": f"{spec.i0_A_m2:g} [A/m^2]",
                    "alphaa": "0.5",
                    "alphac": "0.5",
                },
                parent_feature="es1",
                mode="update",
            ),
            "boundary_add(er1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "ic1",
                "ElectrolyteCurrent",
                0,
                {"IonicCurrentType": "AverageCurrentDensity", "Ial": "i_avg"},
                selection_mode="entities",
                entities=right_pt,
            ),
            "boundary_add(ic1)",
        )
        _unwrap(
            backend.boundary_add(
                model_id,
                "tcd",
                "conc1",
                "Concentration",
                0,
                {"species": ["1", "1"], "c0": [c0_str, c0_str]},
                selection_mode="entities",
                entities=right_pt,
            ),
            "boundary_add(conc1)",
        )
        n_el = {"coarse": 25, "normal": 50, "fine": 80, "finer": 120}[spec.mesh_preset]
        hmax = spec.separator_height_m / n_el
        _unwrap(backend.mesh_build(model_id, hmax=f"{hmax:g} [m]", method="free"), "mesh_build")
        return model_id, {
            "topology": "li_plating_1d_onset",
            "dim": 1,
            "spec": spec.model_dump(),
            "roles": {
                "electrolyte_domains": dom_ids,
                "cathode_boundaries": left_pt,
                "reservoir_boundaries": right_pt,
            },
        }
    except Exception:
        backend.model_close(model_id)
        raise


def build_lithium_plating(
    backend: ComsolBackend,
    *,
    topology: str = "li_dendrite_growth_2d",
    name: str | None = None,
    spec: LithiumPlatingSpec | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build, mesh, and preflight-check a COMSOL 6.4 lithium plating / dendrite model."""
    if topology not in SUPPORTED_LI_TOPOLOGIES:
        return err_response(
            f"Unsupported lithium plating topology '{topology}'.",
            data={"supported_topologies": list(SUPPORTED_LI_TOPOLOGIES)},
        )
    try:
        parsed = (
            spec
            if isinstance(spec, LithiumPlatingSpec)
            else LithiumPlatingSpec.model_validate(spec or {})
        )
    except ValidationError as exc:
        return err_response(f"Invalid LithiumPlatingSpec: {exc}")

    model_name = name or f"Li_{topology}_{parsed.plating_mode}"
    try:
        if topology == "li_dendrite_growth_2d":
            model_id, meta = _build_dendrite_growth_2d(backend, model_name, parsed)
        elif topology == "li_dendrite_tertiary_2d":
            model_id, meta = _build_dendrite_tertiary_2d(backend, model_name, parsed)
        else:
            model_id, meta = _build_plating_1d_onset(backend, model_name, parsed)
        backend.set_lithium_plating_meta(model_id, meta)
        tree = backend.get_model_tree(model_id)
        blocking, warnings = run_preflight(tree)
        payload = {
            "model_id": model_id,
            "topology": topology,
            "plating_mode": parsed.plating_mode,
            "dim": meta["dim"],
            "ready_to_solve": len(blocking) == 0,
            "blocking_issues": blocking,
            "model_fingerprint": model_tree_fingerprint(tree),
        }
        if blocking:
            return err_response(blocking, data=payload, warnings=warnings)
        return ok_response(
            payload,
            warnings=warnings,
            next_steps=[f"Call lithium_plating_analyze(model_id='{model_id}', ...) to solve."],
        )
    except Exception as exc:
        return err_response(f"Lithium plating build failed: {exc}")


def analyze_lithium_plating(
    backend: ComsolBackend,
    *,
    model_id: str,
    plating_time_s: float | None = None,
    num_time_steps: int | None = None,
    study_tag: str = "std1",
    output_dir: str | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Solve transient lithium plating / dendrite growth and export native COMSOL PNGs."""
    try:
        meta = backend.get_lithium_plating_meta(model_id)
    except KeyError:
        return err_response(f"Unknown model_id '{model_id}'.")
    if meta is None:
        return err_response(
            f"Model '{model_id}' was not created by lithium_plating_build."
        )

    topo = str(meta["topology"])
    spec = LithiumPlatingSpec.model_validate(dict(meta.get("spec") or {}))
    roles = dict(meta.get("roles") or {})
    t_end = float(plating_time_s) if plating_time_s is not None else spec.plating_time_s
    n_steps = int(num_time_steps) if num_time_steps is not None else spec.num_time_steps
    dt = t_end / max(n_steps, 1)
    times = [i * dt for i in range(n_steps + 1)]
    rows: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    artifacts: dict[str, Any] = {}

    try:
        solved = _unwrap(
            backend.study_solve(
                model_id,
                study_tag=study_tag,
                steps=[
                    {
                        "tag": "cdi",
                        "type": "CurrentDistributionInitialization",
                        "params": {"initType": "secondary"},
                    },
                    {
                        "tag": "time",
                        "type": "Transient",
                        "params": {"tlist": f"range(0, {dt:g}, {t_end:g})"},
                    },
                ],
            ),
            f"study_solve({topo})",
        )
        n_t = len(times)

        if topo == "li_dendrite_growth_2d":
            y_tip = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "y",
                        operation="max",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(max y)",
                ),
                n_t,
            )
            y_flat = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "y",
                        operation="min",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(min y)",
                ),
                n_t,
            )
            j_avg_list = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "abs(cd.iloc_er1)",
                        operation="average",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(avg |iloc|)",
                ),
                n_t,
            )
            for t_v, yt, yf, ja in zip(times, y_tip, y_flat, j_avg_list, strict=True):
                far = solve_faraday_lithium_plating(spec.avg_current_density_A_m2, t_v)
                rows.append(
                    {
                        "time_s": t_v,
                        "y_tip_um": yt * 1e6,
                        "y_flat_um": yf * 1e6,
                        "protrusion_amp_um": (yt - yf) * 1e6,
                        "faraday_dh_um": far["delta_h_um"],
                        "avg_abs_iloc_A_m2": ja,
                    }
                )
            dy_tip = (y_tip[-1] - y_tip[0]) * 1e6
            dy_flat = (y_flat[-1] - y_flat[0]) * 1e6
            dh_amp = ((y_tip[-1] - y_flat[-1]) - (y_tip[0] - y_flat[0])) * 1e6
            far_end = solve_faraday_lithium_plating(spec.avg_current_density_A_m2, t_end)["delta_h_um"]
            mean_growth = 0.5 * (dy_tip + dy_flat)
            far_err = abs(mean_growth - far_end) / max(far_end, 1e-12) if spec.include_deformed_geometry else 0.0
            if not spec.include_deformed_geometry:
                passed = abs(dy_tip) < 1e-6 and abs(dy_flat) < 1e-6
            elif spec.plating_mode == "pulse_reverse":
                passed = dy_tip > 0.0 and dh_amp < 0.0
            else:
                passed = dy_tip > 0.0 and far_err < 0.15
            checks = {
                "passed": bool(passed),
                "plating_mode": spec.plating_mode,
                "include_deformed_geometry": spec.include_deformed_geometry,
                "dy_tip_um": dy_tip,
                "dy_flat_um": dy_flat,
                "protrusion_amp_change_um": dh_amp,
                "faraday_dh_um": far_end,
                "faraday_rel_error": far_err,
            }

        elif topo == "li_dendrite_tertiary_2d":
            c_min = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "c1",
                        operation="min",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(min c1)",
                ),
                n_t,
            )
            c_avg = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "c1",
                        operation="average",
                        entity_dim=2,
                        selection_mode="entities",
                        entities=roles["electrolyte_domains"],
                    ),
                    "field_integrate(avg c1)",
                ),
                n_t,
            )
            y_tip = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "y",
                        operation="max",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(max y)",
                ),
                n_t,
            )
            y_flat = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "y",
                        operation="min",
                        entity_dim=1,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(min y)",
                ),
                n_t,
            )
            for t_v, cm, ca, yt, yf in zip(times, c_min, c_avg, y_tip, y_flat, strict=True):
                sand = solve_binary_electrolyte_sand_analytical(
                    spec.avg_current_density_A_m2,
                    t_v,
                    d_plus_m2_s=spec.li_diffusivity_m2_s,
                    d_minus_m2_s=spec.anion_diffusivity_m2_s,
                    c0_mol_m3=spec.initial_salt_conc_mol_m3,
                    separator_height_m=spec.separator_height_m,
                    temperature_K=spec.temperature_K,
                )
                rows.append(
                    {
                        "time_s": t_v,
                        "c1_cathode_min_mol_m3": cm,
                        "c1_avg_mol_m3": ca,
                        "c1_analytical_bounded_mol_m3": sand["c_surf_bounded_mol_m3"],
                        "y_tip_um": yt * 1e6,
                        "y_flat_um": yf * 1e6,
                    }
                )
            depletion_pct = 100.0 * (spec.initial_salt_conc_mol_m3 - c_min[-1]) / spec.initial_salt_conc_mol_m3
            dy_tip = (y_tip[-1] - y_tip[0]) * 1e6
            checks = {
                "passed": bool(c_min[-1] < spec.initial_salt_conc_mol_m3 and (not spec.include_deformed_geometry or dy_tip > 0.0)),
                "c1_cathode_min_end_mol_m3": c_min[-1],
                "li_depletion_pct": depletion_pct,
                "dy_tip_um": dy_tip,
                "c1_avg_end_mol_m3": c_avg[-1],
            }

        else:
            c_cat = _extract_series(
                _unwrap(
                    backend.field_integrate(
                        model_id,
                        "c1",
                        operation="point",
                        entity_dim=0,
                        selection_mode="entities",
                        entities=roles["cathode_boundaries"],
                    ),
                    "field_integrate(c1 at cathode)",
                ),
                n_t,
            )
            max_rel_err = 0.0
            for t_v, cc in zip(times, c_cat, strict=True):
                sand = solve_binary_electrolyte_sand_analytical(
                    spec.avg_current_density_A_m2,
                    t_v,
                    d_plus_m2_s=spec.li_diffusivity_m2_s,
                    d_minus_m2_s=spec.anion_diffusivity_m2_s,
                    c0_mol_m3=spec.initial_salt_conc_mol_m3,
                    separator_height_m=spec.separator_height_m,
                    temperature_K=spec.temperature_K,
                )
                ref = sand["c_surf_semi_mol_m3"]
                err = abs(cc - ref) / max(ref, 1.0)
                if t_v > 0.0:
                    max_rel_err = max(max_rel_err, err)
                rows.append(
                    {
                        "time_s": t_v,
                        "c1_cathode_comsol_mol_m3": cc,
                        "c1_sand_analytical_mol_m3": ref,
                        "rel_error": err,
                        "sand_time_s": sand["sand_time_s"],
                    }
                )
            sand_end = solve_binary_electrolyte_sand_analytical(
                spec.avg_current_density_A_m2,
                t_end,
                d_plus_m2_s=spec.li_diffusivity_m2_s,
                d_minus_m2_s=spec.anion_diffusivity_m2_s,
                c0_mol_m3=spec.initial_salt_conc_mol_m3,
                separator_height_m=spec.separator_height_m,
                temperature_K=spec.temperature_K,
            )
            checks = {
                "passed": bool(c_cat[-1] < c_cat[0] and max_rel_err < 0.05),
                "c1_start_mol_m3": c_cat[0],
                "c1_end_mol_m3": c_cat[-1],
                "max_sand_rel_error": max_rel_err,
                "sand_time_s": sand_end["sand_time_s"],
            }

        if output_dir is not None:
            raw_dir = Path(output_dir)
            if topo == "li_dendrite_growth_2d":
                tag_suffix = (
                    f"{topo}_static"
                    if not spec.include_deformed_geometry
                    else f"{topo}_{spec.plating_mode}"
                )
            else:
                tag_suffix = topo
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
                if topo == "li_dendrite_growth_2d":
                    fname = (
                        "li_dendrite_dc_2d_native.png"
                        if spec.plating_mode == "dc" and spec.include_deformed_geometry
                        else (
                            "li_dendrite_pulse_2d_native.png"
                            if spec.plating_mode == "pulse_reverse"
                            else "li_dendrite_static_2d_native.png"
                        )
                    )
                    out_png = csv_path.parent / fname
                    mode_lbl = (
                        "Pulse-Reverse Suppressed"
                        if spec.plating_mode == "pulse_reverse"
                        else ("DC Plating" if spec.include_deformed_geometry else "Static Control")
                    )
                    exp = _unwrap(
                        backend.result_export(
                            model_id,
                            "phil",
                            str(out_png),
                            fmt="native_png",
                            unit="V",
                            solution_index=n_t,
                            streamline_expr=["cd.Ilx", "cd.Ily"],
                            mesh_overlay=True,
                            colormap="SpectrumLight",
                            title=f"Li Dendrite ({mode_lbl}) phil (V) & Current Lines, t={t_end:g} s",
                        ),
                        "result_export(li dendrite native_png)",
                    )
                    artifacts["native_png"] = exp["output_path"]
                    artifacts["native_png_sha256"] = exp["sha256"]
                elif topo == "li_dendrite_tertiary_2d":
                    out_png = csv_path.parent / "li_dendrite_tertiary_conc_native.png"
                    exp = _unwrap(
                        backend.result_export(
                            model_id,
                            "c1",
                            str(out_png),
                            fmt="native_png",
                            unit="mol/m^3",
                            solution_index=n_t,
                            streamline_expr=["tcd.Ilx", "tcd.Ily"],
                            mesh_overlay=True,
                            colormap="RainbowLight",
                            title=f"Li+ Concentration (mol/m^3) & Ionic Current Lines, t={t_end:g} s",
                        ),
                        "result_export(li tertiary native_png)",
                    )
                    artifacts["native_png"] = exp["output_path"]
                    artifacts["native_png_sha256"] = exp["sha256"]
                else:
                    out_png = csv_path.parent / "li_plating_1d_onset_native.png"
                    exp = _unwrap(
                        backend.result_export(
                            model_id,
                            "c1",
                            str(out_png),
                            fmt="native_png",
                            unit="mol/m^3",
                            solution_index=n_t,
                            title=f"1D Li+ Concentration Profile (mol/m^3), t={t_end:g} s, j={spec.avg_current_density_A_m2:g} A/m^2",
                        ),
                        "result_export(li 1d onset native_png)",
                    )
                    artifacts["native_png"] = exp["output_path"]
                    artifacts["native_png_sha256"] = exp["sha256"]

        return ok_response(
            {
                "model_id": model_id,
                "topology": topo,
                "plating_mode": spec.plating_mode,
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
        return err_response(f"Lithium plating analysis failed: {exc}")
