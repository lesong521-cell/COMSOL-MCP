"""Benchmark 14: Publication-grade 2D/3D Staggered Rib-Channel & PEMWE Electrolyzer Showcase.

Builds and solves three coupled COMSOL models via comsol_mcp backend APIs:
  1. 2D Staggered Rib-Channel Electrolyzer (SecondaryCurrentDistribution + HeatTransfer + ElectrochemicalHeating)
  2. 1D PEM Water Electrolyzer polarization sweep (1.45 - 2.05 V) with voltage-loss breakdown
  3. 3D Staggered Rib-Channel Electrolyzer (6.0 x 8.0 x 2.4 mm) for 3D isometric surface rendering

Exports two publication-grade figures into `--output-dir`:
  - comsol-electrolyzer-multiphysics.png  (2x2 COMSOL-style white-canvas multiphysics dashboard)
  - comsol-electrolyzer-3d.png            (Light-background 3D isometric surface benchmark figure)

Usage:
    python examples/14_electrolyzer_showcase_3d.py --backend mock
    python examples/14_electrolyzer_showcase_3d.py --live --output-dir outputs/bench14_electrolyzer_showcase
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.tri import LinearTriInterpolator, Triangulation

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight

THERMONEUTRAL_V = 1.481
_ELECTROLYZER_STEPS = [
    {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
    {"tag": "stat", "type": "Stationary", "params": {}},
]


def _find_entity(entries: list[dict[str, Any]], label: str) -> int:
    for item in entries:
        if label in item.get("labels", []):
            return int(item["id"])
    raise RuntimeError(f"Could not find entity with label '{label}'")


def _solve_2d_rib_channel(backend: Any, backend_mode: str, out_dir: Path) -> dict[str, Path]:
    model_id: str | None = None
    try:
        model_id = backend.model_create("Showcase_RibCell2D", dim=2)["data"]["model_id"]
        for tag, w, x0 in [("r1", "1.8e-3", "0"), ("r2", "2.4e-3", "1.8e-3"), ("r3", "1.8e-3", "4.2e-3")]:
            res = backend.geom_add_primitive(
                model_id, "Rectangle", tag, {"size": [w, "2.4e-3"], "pos": [x0, "0"]}
            )
            if not res["ok"]:
                raise RuntimeError(f"geom_add_primitive failed: {res['errors']}")

        built = backend.geom_build(model_id)
        if not built["ok"]:
            raise RuntimeError(f"geom_build failed: {built['errors']}")

        cat_bnds, ano_bnds, cool_bnds = [], [], []
        for b in built["data"]["boundaries"]:
            bid = int(b["id"])
            cx = float(b["centroid"][0])
            labels = b.get("labels", [])
            if "y_min" in labels:
                if cx < 1.8e-3 or cx > 4.2e-3:
                    cat_bnds.append(bid)
                else:
                    cool_bnds.append(bid)
            elif "y_max" in labels:
                if 1.8e-3 < cx < 4.2e-3:
                    ano_bnds.append(bid)
                else:
                    cool_bnds.append(bid)

        backend.material_define(
            model_id,
            "mat1",
            "MEA Electrolyte",
            {
                "density": "1980 [kg/m^3]",
                "thermalconductivity": "0.35 [W/(m*K)]",
                "heatcapacity": "1050 [J/(kg*K)]",
                "sigmal": "15 [S/m]",
            },
        )
        backend.physics_add(model_id, "cd", "SecondaryCurrentDistribution")
        backend.boundary_add(
            model_id,
            "cd",
            "es_cat",
            "ElectrodeSurface",
            1,
            {"phisext0": "0 [V]"},
            selection_mode="entities",
            entities=cat_bnds,
        )
        backend.boundary_add(
            model_id,
            "cd",
            "er1",
            "ElectrodeReaction",
            1,
            {
                "Eeq": "0 [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": "100 [A/m^2]",
                "alphaa": "0.5",
                "alphac": "0.5",
            },
            parent_feature="es_cat",
            mode="update",
        )
        backend.boundary_add(
            model_id,
            "cd",
            "es_ano",
            "ElectrodeSurface",
            1,
            {"phisext0": "2.0 [V]"},
            selection_mode="entities",
            entities=ano_bnds,
        )
        backend.boundary_add(
            model_id,
            "cd",
            "er1",
            "ElectrodeReaction",
            1,
            {
                "Eeq": "1.23 [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": "1 [A/m^2]",
                "alphaa": "0.5",
                "alphac": "0.5",
            },
            parent_feature="es_ano",
            mode="update",
        )

        backend.physics_add(model_id, "ht", "HeatTransfer")
        backend.boundary_add(
            model_id,
            "ht",
            "t_cool",
            "TemperatureBoundary",
            1,
            {"T0": "333.15 [K]"},
            selection_mode="entities",
            entities=cool_bnds,
        )
        backend.multiphysics_add(model_id, "ech1", "ElectrochemicalHeating")

        backend.mesh_build(model_id, preset="finer" if backend_mode == "live" else "normal")
        blocking, _ = run_preflight(backend.get_model_tree(model_id))
        if blocking:
            raise RuntimeError(f"2D preflight blocked: {blocking}")

        solved = backend.study_solve(model_id, study_tag="std1", steps=_ELECTROLYZER_STEPS)
        if not solved["ok"]:
            raise RuntimeError(f"2D study_solve failed: {solved['errors']}")

        csvs: dict[str, Path] = {}
        exports = {
            "phil": ("phil", "V"),
            "jnorm": ("sqrt(cd.Ilx^2+cd.Ily^2)", "A/m^2"),
            "ilx": ("cd.Ilx", "A/m^2"),
            "ily": ("cd.Ily", "A/m^2"),
            "temp": ("T", "K"),
        }
        for key, (expr, unit) in exports.items():
            path = out_dir / f"rib2d_{key}.csv"
            res = backend.result_export(model_id, expr, str(path), fmt="csv", unit=unit)
            if not res["ok"]:
                raise RuntimeError(f"2D result_export '{expr}' failed: {res['errors']}")
            csvs[key] = path
        (out_dir / "reproduce_rib2d.py").write_text(
            backend.get_model_script(model_id), encoding="utf-8"
        )
        return csvs
    finally:
        if model_id is not None:
            backend.model_close(model_id)


def _solve_pem1d_breakdown(backend: Any, backend_mode: str) -> list[dict[str, float]]:
    model_id: str | None = None
    voltages = [1.45, 1.55, 1.65, 1.75, 1.85, 1.95, 2.05]
    try:
        model_id = backend.model_create("Showcase_PEM1D", dim=1)["data"]["model_id"]
        backend.param_set(
            model_id,
            {
                "L_gdl": "200e-6 [m]",
                "L_mem": "180e-6 [m]",
                "E_cell": f"{voltages[0]:g} [V]",
                "T_op": "353.15 [K]",
            },
        )
        backend.geom_add_primitive(
            model_id,
            "Interval",
            "i1",
            {"specify": "coord", "coord": ["0", "L_gdl", "L_gdl+L_mem", "2*L_gdl+L_mem"]},
        )
        built = backend.geom_build(model_id)
        doms = built["data"]["domains"]
        dom_h2 = _find_entity(doms, "x_min_domain")
        dom_mem = _find_entity(doms, "x_interior_domain")
        dom_o2 = _find_entity(doms, "x_max_domain")
        pts = sorted(built["data"]["boundaries"], key=lambda b: b["centroid"][0])
        pt_h2_ext, pt_h2_cl, pt_o2_cl, pt_o2_ext = [int(p["id"]) for p in pts]

        backend.material_define(model_id, "mat_mem", "Nafion 117", {}, preset="nafion_117")
        backend.physics_add(
            model_id,
            "we",
            "WaterElectrolyzer",
            properties={
                "DefaultElectrodeReactionSettings": {"OperationMode": "Electrolyzer"},
                "H2GasMixture": {"H2O": "1", "H2O_l": "1"},
                "O2GasMixture": {"H2O": "1", "H2O_l": "1"},
            },
        )
        backend.boundary_add(
            model_id,
            "we",
            "icph1",
            "ElectrolytePhase",
            1,
            {"sigmal": "10 [S/m]", "minput_temperature": "T_op"},
            mode="update",
        )
        backend.boundary_add(
            model_id,
            "we",
            "h2gdl1",
            "H2GasDiffusionLayer",
            1,
            {"sigmas": "1000 [S/m]"},
            selection_mode="entities",
            entities=[dom_h2],
        )
        backend.boundary_add(
            model_id,
            "we",
            "mem1",
            "Membrane",
            1,
            {},
            selection_mode="entities",
            entities=[dom_mem],
        )
        backend.boundary_add(
            model_id,
            "we",
            "o2gdl1",
            "O2GasDiffusionLayer",
            1,
            {"sigmas": "1000 [S/m]"},
            selection_mode="entities",
            entities=[dom_o2],
        )
        backend.boundary_add(
            model_id,
            "we",
            "th2gde1",
            "ThinH2GasDiffusionElectrode",
            0,
            {},
            selection_mode="entities",
            entities=[pt_h2_cl],
        )
        backend.boundary_add(
            model_id,
            "we",
            "th2gder1",
            "ThinH2GasDiffusionElectrodeReaction",
            0,
            {"i0_ref": "100 [A/m^2]"},
            parent_feature="th2gde1",
            mode="update",
        )
        backend.boundary_add(
            model_id,
            "we",
            "to2gde1",
            "ThinO2GasDiffusionElectrode",
            0,
            {},
            selection_mode="entities",
            entities=[pt_o2_cl],
        )
        backend.boundary_add(
            model_id,
            "we",
            "to2gder1",
            "ThinO2GasDiffusionElectrodeReaction",
            0,
            {"i0_ref": "1e-2 [A/m^2]"},
            parent_feature="to2gde1",
            mode="update",
        )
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
        )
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
        )

        rows: list[dict[str, float]] = []
        for v_cell in voltages:
            backend.param_set(model_id, {"E_cell": f"{v_cell:g} [V]"})
            backend.geom_build(model_id)
            backend.mesh_build(model_id, preset="fine")
            solved = backend.study_solve(model_id, study_tag="std1", steps=_ELECTROLYZER_STEPS)
            if not solved["ok"]:
                raise RuntimeError(f"1D PEMWE solve failed at {v_cell} V: {solved['errors']}")

            j_res = backend.field_integrate(
                model_id,
                "we.Isx",
                operation="point",
                entity_dim=0,
                unit="A/m^2",
                selection_mode="entities",
                entities=[pt_o2_ext],
            )
            j_cm2 = abs(float(j_res["data"]["value"])) / 1e4

            ev_phil = backend.field_evaluate(model_id, "we.phil", unit="V", stats_only=True)
            dphi = float(ev_phil["data"]["stats"]["max"]) - float(ev_phil["data"]["stats"]["min"])

            if backend_mode == "live":
                e_o2 = float(
                    backend.field_integrate(
                        model_id,
                        "we.Eeq_to2gder1",
                        operation="point",
                        entity_dim=0,
                        unit="V",
                        selection_mode="entities",
                        entities=[pt_o2_cl],
                    )["data"]["value"]
                )
                e_h2 = float(
                    backend.field_integrate(
                        model_id,
                        "we.Eeq_th2gder1",
                        operation="point",
                        entity_dim=0,
                        unit="V",
                        selection_mode="entities",
                        entities=[pt_h2_cl],
                    )["data"]["value"]
                )
                e_rev = abs(e_o2 - e_h2)
            else:
                e_rev = 1.212

            eta_act = max(v_cell - e_rev - dphi, 0.0)
            eta_v = min(100.0, (THERMONEUTRAL_V / max(v_cell, 1e-6)) * 100.0)
            rows.append(
                {
                    "E_cell": v_cell,
                    "j_cm2": j_cm2,
                    "E_rev": e_rev,
                    "dphi_ohm": dphi,
                    "eta_act": eta_act,
                    "eta_V_pct": eta_v,
                }
            )
        return rows
    finally:
        if model_id is not None:
            backend.model_close(model_id)


def _solve_3d_rib_channel(backend: Any, backend_mode: str, out_dir: Path) -> tuple[Path, Path, int]:
    model_id: str | None = None
    try:
        model_id = backend.model_create("Showcase_RibCell3D", dim=3)["data"]["model_id"]
        for tag, w, x0 in [("b1", "1.8e-3", "0"), ("b2", "2.4e-3", "1.8e-3"), ("b3", "1.8e-3", "4.2e-3")]:
            res = backend.geom_add_primitive(
                model_id, "Block", tag, {"size": [w, "8.0e-3", "2.4e-3"], "pos": [x0, "0", "0"]}
            )
            if not res["ok"]:
                raise RuntimeError(f"3D geom_add_primitive failed: {res['errors']}")

        built = backend.geom_build(model_id)
        if not built["ok"]:
            raise RuntimeError(f"3D geom_build failed: {built['errors']}")

        cat_bnds, ano_bnds, cool_bnds = [], [], []
        for b in built["data"]["boundaries"]:
            bid = int(b["id"])
            cx = float(b["centroid"][0])
            labels = b.get("labels", [])
            if "z_min" in labels:
                if cx < 1.8e-3 or cx > 4.2e-3:
                    cat_bnds.append(bid)
                else:
                    cool_bnds.append(bid)
            elif "z_max" in labels:
                if 1.8e-3 < cx < 4.2e-3:
                    ano_bnds.append(bid)
                else:
                    cool_bnds.append(bid)

        backend.material_define(
            model_id,
            "mat1",
            "MEA Electrolyte",
            {
                "density": "1980 [kg/m^3]",
                "thermalconductivity": "0.35 [W/(m*K)]",
                "heatcapacity": "1050 [J/(kg*K)]",
                "sigmal": "15 [S/m]",
            },
        )
        backend.physics_add(model_id, "cd", "SecondaryCurrentDistribution")
        backend.boundary_add(
            model_id,
            "cd",
            "es_cat",
            "ElectrodeSurface",
            2,
            {"phisext0": "0 [V]"},
            selection_mode="entities",
            entities=cat_bnds,
        )
        backend.boundary_add(
            model_id,
            "cd",
            "er1",
            "ElectrodeReaction",
            2,
            {
                "Eeq": "0 [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": "100 [A/m^2]",
                "alphaa": "0.5",
                "alphac": "0.5",
            },
            parent_feature="es_cat",
            mode="update",
        )
        backend.boundary_add(
            model_id,
            "cd",
            "es_ano",
            "ElectrodeSurface",
            2,
            {"phisext0": "2.0 [V]"},
            selection_mode="entities",
            entities=ano_bnds,
        )
        backend.boundary_add(
            model_id,
            "cd",
            "er1",
            "ElectrodeReaction",
            2,
            {
                "Eeq": "1.23 [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": "1 [A/m^2]",
                "alphaa": "0.5",
                "alphac": "0.5",
            },
            parent_feature="es_ano",
            mode="update",
        )
        backend.physics_add(model_id, "ht", "HeatTransfer")
        backend.boundary_add(
            model_id,
            "ht",
            "t_cool",
            "TemperatureBoundary",
            2,
            {"T0": "333.15 [K]"},
            selection_mode="entities",
            entities=cool_bnds,
        )
        backend.multiphysics_add(model_id, "ech1", "ElectrochemicalHeating")

        backend.mesh_build(model_id, preset="fine" if backend_mode == "live" else "normal")
        blocking, _ = run_preflight(backend.get_model_tree(model_id))
        if blocking:
            raise RuntimeError(f"3D preflight blocked: {blocking}")

        solved = backend.study_solve(model_id, study_tag="std1", steps=_ELECTROLYZER_STEPS)
        if not solved["ok"]:
            raise RuntimeError(f"3D study_solve failed: {solved['errors']}")

        if backend_mode == "live":
            if (len(ano_bnds), len(cat_bnds), len(cool_bnds)) != (1, 2, 3):
                raise RuntimeError("Unexpected electrode or cooling selections")

            def current(ids: list[int]) -> float:
                result = backend.field_integrate(
                    model_id, "cd.itot", operation="integral", entity_dim=2,
                    selection_mode="entities", entities=ids, unit="A",
                )
                if not result["ok"]:
                    raise RuntimeError(result["errors"])
                return float(result["data"]["value"])

            anode, cathode = current(ano_bnds), current(cat_bnds)
            if not (np.isfinite([anode, cathode]).all() and anode > 0 > cathode):
                raise RuntimeError(f"Invalid electrode currents: {anode}, {cathode}")
            balance = abs(anode + cathode) / anode
            print(f"3D currents: {anode} A, {cathode} A; imbalance {balance:.6%}")
            if balance >= 0.02:
                raise RuntimeError("3D current imbalance >= 2%")
            saved = backend.model_save(model_id, str((out_dir / "rib3d.mph").resolve()))
            if not saved["ok"]:
                raise RuntimeError(saved["errors"])

        j_csv = out_dir / "rib3d_jnorm.csv"
        t_csv = out_dir / "rib3d_temp.csv"
        res_j = backend.result_export(
            model_id, "sqrt(cd.Ilx^2+cd.Ily^2+cd.Ilz^2)", str(j_csv), fmt="csv", unit="A/m^2"
        )
        res_t = backend.result_export(model_id, "T", str(t_csv), fmt="csv", unit="K")
        if not res_j["ok"] or not res_t["ok"]:
            raise RuntimeError("3D CSV export failed")
        n_nodes = int(res_t["data"]["rows"])
        if backend_mode == "live":
            j = np.loadtxt(j_csv, delimiter=",", skiprows=1)
            t = np.loadtxt(t_csv, delimiter=",", skiprows=1)
            if (not np.isfinite(j).all() or not np.isfinite(t).all()
                    or not np.array_equal(np.unique(j[:, :3], axis=0), np.unique(t[:, :3], axis=0))
                    or not t[:, 3].max() > 333.15 or not j[:, 3].max() > 0):
                raise RuntimeError("Invalid or unmatched 3D fields")
            _write_rows(out_dir / "rib3d.csv", [{
                "anode_A": anode, "cathode_A": cathode, "imbalance_pct": balance * 100,
                "j_rows": len(j), "t_rows": len(t), "coordinates": len(np.unique(t[:, :3], axis=0)), "T_min_K": t[:, 3].min(), "T_max_K": t[:, 3].max(),
                "J_max_A_m2": j[:, 3].max(),
            }])
        (out_dir / "reproduce_rib3d.py").write_text(
            backend.get_model_script(model_id), encoding="utf-8"
        )
        return j_csv, t_csv, n_nodes
    finally:
        if model_id is not None:
            backend.model_close(model_id)


def _add_comsol_cbar(fig: Any, mappable: Any, ax: Any, label: str, vmin: float, vmax: float) -> None:
    cbar = fig.colorbar(mappable, ax=ax, pad=0.045, fraction=0.048)
    cbar.set_label(label, fontsize=9.5, color="#1e293b")
    cbar.ax.tick_params(labelsize=8.5, colors="#334155")
    cbar.outline.set_edgecolor("#475569")
    cbar.outline.set_linewidth(0.75)
    cbar.ax.text(
        0.0,
        1.03,
        f"\u25b2 {vmax:.4g}",
        transform=cbar.ax.transAxes,
        ha="left",
        va="bottom",
        fontsize=8.5,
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
        fontsize=8.5,
        fontweight="bold",
        color="#0f172a",
    )


def _annotate_rib_cell_2d(ax: Any) -> None:
    for x0 in (1.8, 4.2):
        ax.axvline(x0, color="#0f172a", linestyle="--", linewidth=0.7, alpha=0.35, zorder=3)
    # Cathode ribs at bottom (y=0)
    for x_start, x_end in ((0.0, 1.8), (4.2, 6.0)):
        ax.plot([x_start, x_end], [0.0, 0.0], color="#0284c7", linewidth=4.2, solid_capstyle="butt", zorder=5)
    # Anode rib at top (y=2.4 mm)
    ax.plot([1.8, 4.2], [2.4, 2.4], color="#dc2626", linewidth=4.2, solid_capstyle="butt", zorder=5)
    ax.set_xlim(0.0, 6.0)
    ax.set_ylim(-0.04, 2.44)
    ax.set_xlabel("x [mm]", fontsize=9.5, color="#1e293b")
    ax.set_ylabel("y [mm]", fontsize=9.5, color="#1e293b")
    ax.tick_params(labelsize=8.5, colors="#334155")
    for spine in ax.spines.values():
        spine.set_edgecolor("#475569")
        spine.set_linewidth(0.8)


def _load_2d_tri(csv_path: Path, scale: float = 1.0) -> tuple[Triangulation, np.ndarray]:
    arr = np.loadtxt(csv_path, delimiter=",", skiprows=1)
    mask = np.isfinite(arr[:, 0]) & np.isfinite(arr[:, 1]) & np.isfinite(arr[:, 2])
    xy = arr[mask, :2] * 1e3
    vals = arr[mask, 2] * scale
    _, uniq_idx = np.unique(np.round(xy, 7), axis=0, return_index=True)
    uniq_idx = np.sort(uniq_idx)
    return Triangulation(xy[uniq_idx, 0], xy[uniq_idx, 1]), vals[uniq_idx]


def _render_multiphysics_dashboard(
    csvs: dict[str, Path],
    pem_rows: list[dict[str, float]],
    backend_mode: str,
    out_png: Path,
) -> None:
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    tri_phi, phil = _load_2d_tri(csvs["phil"], scale=1.0)
    tri_j, j_acm2 = _load_2d_tri(csvs["jnorm"], scale=1e-4)
    use_ma = float(np.max(j_acm2)) < 0.5
    j_vals = j_acm2 * 1e3 if use_ma else j_acm2
    j_unit = "mA/cm\u00b2" if use_ma else "A/cm\u00b2"
    tri_ilx, ilx = _load_2d_tri(csvs["ilx"], scale=1.0)
    tri_ily, ily = _load_2d_tri(csvs["ily"], scale=1.0)
    tri_t, temp_k = _load_2d_tri(csvs["temp"], scale=1.0)

    fig, axes = plt.subplots(2, 2, figsize=(14.0, 8.8), dpi=180, facecolor="#ffffff")
    source_tag = (
        "COMSOL Multiphysics (Live Solver)"
        if backend_mode == "live"
        else "comsol-mcp Mock Mode (Dry-Run Preview)"
    )
    fig.suptitle(
        "Water Electrolyzer Multiphysics Simulation Showcase",
        fontsize=17,
        fontweight="bold",
        color="#0f172a",
        y=0.975,
    )
    fig.text(
        0.5,
        0.938,
        f"{source_tag}  |  2D Staggered Rib-Channel Cell (2.0 V, 333.15 K) & 1D PEMWE Polarization",
        ha="center",
        fontsize=10.5,
        color="#475569",
    )

    # Panel 1: Electrolyte Potential + Current Streamlines
    ax1 = axes[0, 0]
    cf1 = ax1.tricontourf(tri_phi, phil, levels=36, cmap="turbo")
    if float(np.ptp(phil)) > 1e-9:
        ax1.tricontour(tri_phi, phil, levels=12, colors="#0f172a", linewidths=0.45, alpha=0.35)
    try:
        interp_u = LinearTriInterpolator(tri_ilx, ilx)
        interp_v = LinearTriInterpolator(tri_ily, ily)
        gx, gy = np.meshgrid(np.linspace(0.05, 5.95, 56), np.linspace(0.05, 2.35, 28))
        ug = np.ma.masked_invalid(interp_u(gx, gy))
        vg = np.ma.masked_invalid(interp_v(gx, gy))
        if np.any(~ug.mask) and np.any(~vg.mask):
            ax1.streamplot(
                gx,
                gy,
                np.nan_to_num(ug.filled(0.0)),
                np.nan_to_num(vg.filled(0.0)),
                color="#ffffff",
                density=1.05,
                linewidth=0.95,
                arrowsize=0.95,
            )
    except Exception:
        pass
    _annotate_rib_cell_2d(ax1)
    ax1.text(3.0, 2.24, "Anode OER (2.0 V)", ha="center", va="top", fontsize=8.0, color="#ffffff", fontweight="bold")
    ax1.text(0.9, 0.14, "Cathode (0 V)", ha="center", va="bottom", fontsize=7.5, color="#ffffff", fontweight="bold")
    ax1.text(5.1, 0.14, "Cathode (0 V)", ha="center", va="bottom", fontsize=7.5, color="#ffffff", fontweight="bold")
    ax1.set_title("Electrolyte Potential & Current Streamlines", fontsize=11.5, fontweight="bold", color="#0f172a", pad=12)
    _add_comsol_cbar(fig, cf1, ax1, "phil [V]", float(np.min(phil)), float(np.max(phil)))

    # Panel 2: Current Density Magnitude |J|
    ax2 = axes[0, 1]
    cf2 = ax2.tricontourf(tri_j, j_vals, levels=36, cmap="turbo")
    if float(np.ptp(j_vals)) > 1e-9:
        ax2.tricontour(tri_j, j_vals, levels=12, colors="#0f172a", linewidths=0.45, alpha=0.35)
    _annotate_rib_cell_2d(ax2)
    ax2.set_title(f"Current Density Magnitude |J| ({j_unit})", fontsize=11.5, fontweight="bold", color="#0f172a", pad=12)
    _add_comsol_cbar(fig, cf2, ax2, f"|J| [{j_unit}]", float(np.min(j_vals)), float(np.max(j_vals)))

    # Panel 3: Coupled Electrochemical Heating Temperature T
    ax3 = axes[1, 0]
    cf3 = ax3.tricontourf(tri_t, temp_k, levels=36, cmap="inferno")
    if float(np.ptp(temp_k)) > 1e-9:
        ax3.tricontour(tri_t, temp_k, levels=12, colors="#fef3c7", linewidths=0.5, alpha=0.45)
    _annotate_rib_cell_2d(ax3)
    ax3.text(3.0, 0.14, "Channel (333.15 K)", ha="center", va="bottom", fontsize=7.8, color="#fef3c7", fontweight="bold")
    ax3.set_title("Coupled Electrochemical Heating: Temperature (K)", fontsize=11.5, fontweight="bold", color="#0f172a", pad=12)
    _add_comsol_cbar(fig, cf3, ax3, "T [K]", float(np.min(temp_k)), float(np.max(temp_k)))

    # Panel 4: 1D PEMWE Polarization & Voltage Loss Breakdown
    ax4 = axes[1, 1]
    js = np.array([r["j_cm2"] for r in pem_rows])
    e_rev = np.array([r["E_rev"] for r in pem_rows])
    dphi = np.array([r["dphi_ohm"] for r in pem_rows])
    e_cell = np.array([r["E_cell"] for r in pem_rows])
    eta_v = np.array([r["eta_V_pct"] for r in pem_rows])

    ax4.fill_between(js, 0.0, e_rev, color="#cbd5e1", alpha=0.55, label="Reversible Voltage (E_rev)")
    ax4.fill_between(js, e_rev, e_rev + dphi, color="#0d9488", alpha=0.35, label="Ohmic Loss (dphi_l)")
    ax4.fill_between(js, e_rev + dphi, e_cell, color="#f59e0b", alpha=0.35, label="Activation Overpotential")
    ax4.plot(js, e_cell, marker="o", linewidth=2.3, color="#0f172a", label="Cell Voltage (E_cell)")
    ax4.set_xlabel("Current Density [A/cm\u00b2]", fontsize=9.5, color="#1e293b")
    ax4.set_ylabel("Cell Voltage [V]", fontsize=9.5, color="#0f172a")
    ax4.set_ylim(0.0, max(2.25, float(np.max(e_cell)) * 1.12))
    ax4.grid(True, linestyle="--", alpha=0.35)

    ax4_r = ax4.twinx()
    ax4_r.plot(js, eta_v, marker="s", linestyle="--", linewidth=1.8, color="#b45309", label="HHV Efficiency (%)")
    ax4_r.set_ylabel("HHV Voltage Efficiency [%]", fontsize=9.5, color="#b45309")
    ax4_r.set_ylim(60.0, 105.0)
    ax4_r.tick_params(labelsize=8.5, colors="#b45309")

    h1, l1 = ax4.get_legend_handles_labels()
    h2, l2 = ax4_r.get_legend_handles_labels()
    ax4.legend(h1 + h2, l1 + l2, loc="lower left", fontsize=7.6, frameon=True, facecolor="#ffffff", framealpha=0.92)
    ax4.set_title("1D PEMWE Polarization & Loss Breakdown", fontsize=11.5, fontweight="bold", color="#0f172a", pad=12)

    fig.subplots_adjust(left=0.055, right=0.94, top=0.88, bottom=0.075, wspace=0.28, hspace=0.32)
    fig.savefig(out_png, dpi=280, facecolor="#ffffff")
    plt.close(fig)


def _render_3d_studio_figure(
    j_csv: Path,
    t_csv: Path,
    n_nodes: int,
    backend_mode: str,
    out_png: Path,
) -> None:
    paper = "#f0f6ff"
    ink = "#131b23"
    muted = "#34495c"
    frame = "#8da1b4"

    plt.rcParams.update({"font.family": "DejaVu Sans"})
    fig = plt.figure(figsize=(13.2, 5.8), dpi=160, facecolor=paper)
    subtitle = (
        "COMSOL Multiphysics  /  Secondary current distribution & electrochemical heating"
        if backend_mode == "live"
        else "comsol-mcp Mock Mode  /  3D rib-channel electrolyzer preview"
    )
    fig.text(0.048, 0.905, "Water Electrolysis  /  3D Electrolyte", color=ink, fontsize=24, weight="normal")
    fig.text(0.048, 0.838, subtitle, fontsize=11.8, color=muted)
    fig.add_artist(plt.Line2D([0.048, 0.952], [0.785, 0.785], color=frame, lw=0.9))

    elevation, azimuth = np.deg2rad([25, -62])
    view = np.array(
        [
            [-np.sin(azimuth), -np.sin(elevation) * np.cos(azimuth)],
            [np.cos(azimuth), -np.sin(elevation) * np.sin(azimuth)],
            [0.0, np.cos(elevation)],
        ]
    )

    def _draw_3d_panel(left: float, csv_path: Path, title: str, cmap_name: str, scale: float) -> None:
        pts = np.loadtxt(csv_path, delimiter=",", skiprows=1)
        xyz = pts[:, :3] * 1e3  # mm: [0..6, 0..8, 0..2.4]
        vals = pts[:, 3] * scale
        vmin = float(np.nanmin(vals))
        vmax = float(np.nanmax(vals))
        if abs(vmax - vmin) < 1e-12:
            vmax = vmin + 1.0

        fig.text(left, 0.700, title, fontsize=15.0, weight="normal", color=ink)
        ax = fig.add_axes([left, 0.164, 0.355, 0.495], facecolor=paper)
        ax.set_axis_off()
        ax.set_aspect("equal")

        projected_faces = []
        cmap = matplotlib.colormaps[cmap_name]
        norm = Normalize(vmin, vmax, clip=True)

        # Visible outer faces for azimuth=-62, elevation=25: front y=0, right x=6.0, top z=2.4
        for axis, bound in ((0, 6.0), (1, 0.0), (2, 2.4)):
            face = np.isclose(xyz[:, axis], bound, rtol=0, atol=1e-4)
            if int(np.sum(face)) < 3:
                continue
            face_coords = xyz[face].copy()
            face_coords[:, axis] = bound
            face_vals = vals[face]
            plane = np.delete(face_coords, axis, axis=1)
            # Preserve all raw samples. Average coincident values only for surface shading.
            plane, first, inv = np.unique(plane, axis=0, return_index=True, return_inverse=True)
            inv = inv.ravel()
            face_vals = np.bincount(inv, weights=face_vals) / np.bincount(inv)
            mesh_tris = Triangulation(plane[:, 0], plane[:, 1]).triangles
            xy = face_coords[first] @ view
            ax.tripcolor(xy[:, 0], xy[:, 1], mesh_tris, face_vals,
                         shading="gouraud", cmap=cmap, norm=norm)
            projected_faces.append(xy)
        projected = np.concatenate(projected_faces)
        xy_min = projected.min(axis=0)
        xy_max = projected.max(axis=0)
        ax.set(xlim=(xy_min[0] - 0.35, xy_max[0] + 0.35), ylim=(xy_min[1] - 0.35, xy_max[1] + 0.35))

        # Outer box wireframe + rib/channel seam lines at x=1.8 mm and x=4.2 mm
        edges = [
            ((0.0, 0.0, 0.0), (6.0, 0.0, 0.0)),
            ((0.0, 0.0, 2.4), (6.0, 0.0, 2.4)),
            ((0.0, 8.0, 2.4), (6.0, 8.0, 2.4)),
            ((0.0, 0.0, 0.0), (0.0, 0.0, 2.4)),
            ((0.0, 0.0, 2.4), (0.0, 8.0, 2.4)),
            ((6.0, 0.0, 0.0), (6.0, 0.0, 2.4)),
            ((6.0, 0.0, 0.0), (6.0, 8.0, 0.0)),
            ((6.0, 0.0, 2.4), (6.0, 8.0, 2.4)),
            ((6.0, 8.0, 0.0), (6.0, 8.0, 2.4)),
            # Rib/channel interface seams
            ((1.8, 0.0, 0.0), (1.8, 0.0, 2.4)),
            ((4.2, 0.0, 0.0), (4.2, 0.0, 2.4)),
            ((1.8, 0.0, 2.4), (1.8, 8.0, 2.4)),
            ((4.2, 0.0, 2.4), (4.2, 8.0, 2.4)),
        ]
        for idx, line in enumerate(edges):
            is_seam = idx >= 9
            ax.plot(
                *(np.asarray(line) @ view).T,
                color="#24384d" if not is_seam else "#1b2736",
                alpha=0.48 if not is_seam else 0.38,
                lw=0.9 if not is_seam else 0.75,
                ls="-" if not is_seam else "--",
                zorder=3,
            )

        cax = fig.add_axes([left + 0.36, 0.18, 0.010, 0.46])
        ticks = np.linspace(vmin, vmax, 5)
        cbar = fig.colorbar(
            ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="vertical", ticks=ticks
        )
        fmt_str = "{:.2f}" if vmax > 200.0 and (vmax - vmin) < 20.0 else "{:.3g}"
        cbar.ax.set_yticklabels([fmt_str.format(t) for t in ticks])
        cbar.ax.tick_params(labelsize=10.5, color=muted, labelcolor=ink, length=4, pad=5)
        cbar.outline.set_edgecolor(frame)
        cbar.outline.set_linewidth(0.75)

    j_pts = np.loadtxt(j_csv, delimiter=",", skiprows=1)
    j_max_acm2 = float(np.nanmax(j_pts[:, 3]) * 1e-4)
    use_ma = j_max_acm2 < 0.5
    j_scale = 0.1 if use_ma else 1e-4  # A/m^2 -> mA/cm² (0.1) or A/cm² (1e-4)
    j_title = "Current density |J| (mA/cm\u00b2)" if use_ma else "Current density |J| (A/cm\u00b2)"

    _draw_3d_panel(0.048, j_csv, j_title, "turbo", j_scale)
    _draw_3d_panel(0.525, t_csv, "Coupled temperature (K)", "inferno", 1.0)

    fig.add_artist(plt.Line2D([0.048, 0.952], [0.118, 0.118], color=frame, lw=0.9))
    fig.text(
        0.048,
        0.065,
        (
            f"6.0 x 8.0 x 2.4 mm  |  Staggered cathode (z=0) & anode (z=2.4 mm) ribs  |  "
            f"E_cell = 2.0 V  |  T_cool = 333.15 K  |  {n_nodes:,} temperature samples"
        ),
        color=muted,
        fontsize=10.8,
    )
    fig.savefig(out_png, dpi=320, facecolor=paper)
    plt.close(fig)


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run_showcase(backend_mode: str, output_dir: Path) -> int:
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend="live" if backend_mode == "live" else "mock",
        cores=2,
        workspace_dir=output_dir.resolve(),
    )
    backend = create_backend(cfg)
    try:
        csvs_2d = _solve_2d_rib_channel(backend, backend_mode, output_dir)
        pem_rows = _solve_pem1d_breakdown(backend, backend_mode)
        _write_rows(output_dir / f"pem-losses-{backend_mode}.csv", pem_rows)
        j_csv_3d, t_csv_3d, n_nodes_3d = _solve_3d_rib_channel(backend, backend_mode, output_dir)

        dash_png = out_png = output_dir / "comsol-electrolyzer-multiphysics.png"
        hero_3d_png = output_dir / "comsol-electrolyzer-3d.png"
        _render_multiphysics_dashboard(csvs_2d, pem_rows, backend_mode, dash_png)
        _render_3d_studio_figure(j_csv_3d, t_csv_3d, n_nodes_3d, backend_mode, hero_3d_png)

        print("=== Benchmark 14: Electrolyzer Showcase ===")
        print(f"Backend          : {backend_mode}")
        print(f"3D temperature samples    : {n_nodes_3d}")
        print(f"Dashboard PNG    : {out_png.resolve()}")
        print(f"3D Studio PNG    : {hero_3d_png.resolve()}")
        return 0
    finally:
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark 14: Publication-grade 2D/3D electrolyzer showcase figures"
    )
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/bench14_electrolyzer_showcase"),
    )
    args = parser.parse_args()
    mode = "live" if args.live else args.backend
    return run_showcase(mode, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
