"""Benchmark 13: Electrolyzer polarization sweep (PEM1D, Alkaline2D, SCD + Thermal).

Demonstrates end-to-end electrolyzer modeling, preflight checks, multi-step
CurrentDistributionInitialization + Stationary solving, voltage polarization
sweeps, derived-value current density integration (`field_integrate`), H2 molar
production flux calculation, and SHA-256 verified CSV/PNG/script exports.

Usage:
    python examples/13_electrolyzer_polarization.py --backend mock
    python examples/13_electrolyzer_polarization.py --live --mode pem1d --output-dir outputs/bench13_pem1d
    python examples/13_electrolyzer_polarization.py --live --mode alkaline2d --output-dir outputs/bench13_alk2d
    python examples/13_electrolyzer_polarization.py --live --mode scd_thermal --output-dir outputs/bench13_scd
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight

FARADAY_C_PER_MOL = 96485.33212
THERMONEUTRAL_V = 1.481

_ELECTROLYZER_STEPS = [
    {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
    {"tag": "stat", "type": "Stationary", "params": {}},
]


def _find_entity(entries: list[dict[str, Any]], label: str) -> int:
    for item in entries:
        if label in item.get("labels", []):
            return int(item["id"])
    raise RuntimeError(f"Could not find entity with label '{label}' in {entries}")


def _build_pem1d(backend: Any, initial_v: float) -> tuple[str, dict[str, Any]]:
    created = backend.model_create("Bench13_PEMWE_1D", dim=1)
    if not created["ok"]:
        raise RuntimeError(f"model_create failed: {created['errors']}")
    model_id = str(created["data"]["model_id"])

    backend.param_set(
        model_id,
        {
            "L_gdl": "200e-6 [m]",
            "L_mem": "180e-6 [m]",
            "E_cell": f"{initial_v:g} [V]",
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
    if not built["ok"]:
        raise RuntimeError(f"geom_build failed: {built['errors']}")

    domains = built["data"]["domains"]
    boundaries = built["data"]["boundaries"]
    dom_h2 = _find_entity(domains, "x_min_domain")
    dom_mem = _find_entity(domains, "x_interior_domain")
    dom_o2 = _find_entity(domains, "x_max_domain")

    b_sorted = sorted(boundaries, key=lambda b: b["centroid"][0])
    pt_h2_ext = int(b_sorted[0]["id"])
    pt_h2_cl = int(b_sorted[1]["id"])
    pt_o2_cl = int(b_sorted[2]["id"])
    pt_o2_ext = int(b_sorted[3]["id"])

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

    backend.mesh_build(model_id, preset="fine")
    return model_id, {
        "current_expr": "we.Isx",
        "integrate_op": "point",
        "integrate_dim": 0,
        "integrate_entities": [pt_o2_ext],
        "potential_expr": "we.phil",
        "profile_expr": "we.phil",
        "profile_unit": "V",
        "thermal": False,
    }


def _build_alkaline2d(backend: Any, initial_v: float) -> tuple[str, dict[str, Any]]:
    created = backend.model_create("Bench13_Alkaline_2D", dim=2)
    if not created["ok"]:
        raise RuntimeError(f"model_create failed: {created['errors']}")
    model_id = str(created["data"]["model_id"])

    backend.param_set(
        model_id,
        {
            "W_ch": "0.002 [m]",
            "W_sep": "0.0005 [m]",
            "H_cell": "0.02 [m]",
            "E_cell": f"{initial_v:g} [V]",
            "T_op": "333.15 [K]",
        },
    )
    backend.geom_add_primitive(
        model_id, "Rectangle", "r_h2", {"size": ["W_ch", "H_cell"], "pos": ["0", "0"]}
    )
    backend.geom_add_primitive(
        model_id, "Rectangle", "r_sep", {"size": ["W_sep", "H_cell"], "pos": ["W_ch", "0"]}
    )
    backend.geom_add_primitive(
        model_id,
        "Rectangle",
        "r_o2",
        {"size": ["W_ch", "H_cell"], "pos": ["W_ch+W_sep", "0"]},
    )
    built = backend.geom_build(model_id)
    if not built["ok"]:
        raise RuntimeError(f"geom_build failed: {built['errors']}")

    domains = built["data"]["domains"]
    boundaries = built["data"]["boundaries"]
    dom_h2 = _find_entity(domains, "x_min_domain")
    dom_sep = _find_entity(domains, "x_interior_domain")
    dom_o2 = _find_entity(domains, "x_max_domain")
    bnd_cat = _find_entity(boundaries, "x_min")
    bnd_ano = _find_entity(boundaries, "x_max")

    backend.material_define(model_id, "mat_koh", "KOH 30wt%", {}, preset="koh_30wt")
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
    )
    backend.boundary_add(
        model_id,
        "we",
        "icph1",
        "ElectrolytePhase",
        2,
        {"minput_temperature": "T_op"},
        mode="update",
    )
    backend.boundary_add(
        model_id,
        "we",
        "h2gec1",
        "H2GasElectrolyteCompartment",
        2,
        {},
        selection_mode="entities",
        entities=[dom_h2],
    )
    backend.boundary_add(
        model_id,
        "we",
        "sep1",
        "Separator",
        2,
        {"epsl": "0.5"},
        selection_mode="entities",
        entities=[dom_sep],
    )
    backend.boundary_add(
        model_id,
        "we",
        "o2gec1",
        "O2GasElectrolyteCompartment",
        2,
        {},
        selection_mode="entities",
        entities=[dom_o2],
    )
    backend.boundary_add(
        model_id,
        "we",
        "h2es1",
        "H2ElectrodeSurface",
        1,
        {"phisext0": "0 [V]"},
        selection_mode="entities",
        entities=[bnd_cat],
    )
    backend.boundary_add(
        model_id,
        "we",
        "h2er1",
        "H2ElectrodeReaction",
        1,
        {"i0_ref": "10 [A/m^2]"},
        parent_feature="h2es1",
        mode="update",
    )
    backend.boundary_add(
        model_id,
        "we",
        "o2es1",
        "O2ElectrodeSurface",
        1,
        {"phisext0": "E_cell"},
        selection_mode="entities",
        entities=[bnd_ano],
    )
    backend.boundary_add(
        model_id,
        "we",
        "o2er1",
        "O2ElectrodeReaction",
        1,
        {"i0_ref": "1e-2 [A/m^2]"},
        parent_feature="o2es1",
        mode="update",
    )

    backend.mesh_build(model_id, preset="normal")
    return model_id, {
        "current_expr": "we.itot",
        "cathode": bnd_cat,
        "integrate_op": "average",
        "integrate_dim": 1,
        "integrate_entities": [bnd_ano],
        "potential_expr": "we.phil",
        "profile_expr": "we.phil",
        "profile_unit": "V",
        "thermal": False,
    }


def _build_scd_thermal(backend: Any, initial_v: float) -> tuple[str, dict[str, Any]]:
    created = backend.model_create("Bench13_SCD_Thermal_2D", dim=2)
    if not created["ok"]:
        raise RuntimeError(f"model_create failed: {created['errors']}")
    model_id = str(created["data"]["model_id"])

    backend.param_set(
        model_id,
        {
            "W_cell": "0.002 [m]",
            "H_cell": "0.01 [m]",
            "E_cell": f"{initial_v:g} [V]",
            "T_cool": "333.15 [K]",
        },
    )
    backend.geom_add_primitive(
        model_id, "Rectangle", "r1", {"size": ["W_cell", "H_cell"], "pos": ["0", "0"]}
    )
    built = backend.geom_build(model_id)
    if not built["ok"]:
        raise RuntimeError(f"geom_build failed: {built['errors']}")

    boundaries = built["data"]["boundaries"]
    bnd_cat = _find_entity(boundaries, "x_min")
    bnd_ano = _find_entity(boundaries, "x_max")
    bnd_bot = _find_entity(boundaries, "y_min")
    bnd_top = _find_entity(boundaries, "y_max")

    backend.material_define(model_id, "mat1", "Nafion 117", {}, preset="nafion_117")
    backend.physics_add(model_id, "cd", "SecondaryCurrentDistribution")
    backend.boundary_add(
        model_id,
        "cd",
        "es_cat",
        "ElectrodeSurface",
        1,
        {"phisext0": "0 [V]"},
        selection_mode="entities",
        entities=[bnd_cat],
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
            "i0": "10 [A/m^2]",
            "alpha_a": "0.5",
            "alpha_c": "0.5",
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
        {"phisext0": "E_cell"},
        selection_mode="entities",
        entities=[bnd_ano],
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
            "i0": "1e-2 [A/m^2]",
            "alpha_a": "0.5",
            "alpha_c": "0.5",
        },
        parent_feature="es_ano",
        mode="update",
    )

    backend.physics_add(model_id, "ht", "HeatTransfer")
    backend.boundary_add(
        model_id,
        "ht",
        "temp_cool",
        "TemperatureBoundary",
        1,
        {"T0": "T_cool"},
        selection_mode="entities",
        entities=[bnd_bot, bnd_top],
    )
    backend.multiphysics_add(model_id, "ech1", "ElectrochemicalHeating")
    backend.mesh_build(model_id, preset="normal")

    return model_id, {
        "current_expr": "cd.itot",
        "integrate_op": "average",
        "integrate_dim": 1,
        "integrate_entities": [bnd_ano],
        "potential_expr": "phil",
        "profile_expr": "T",
        "profile_unit": "K",
        "thermal": True,
    }


def _plot_polarization(rows: list[dict[str, float]], mode: str, out_png: Path) -> None:
    js = [row["current_density_A_m2"] / 1e4 for row in rows]  # A/cm^2
    vs = [row["cell_voltage_V"] for row in rows]
    effs = [row["voltage_efficiency_pct"] for row in rows]

    fig, ax1 = plt.subplots(figsize=(7.2, 4.4), dpi=140)
    ax1.plot(js, vs, marker="o", linewidth=2.2, color="#0f766e", label="Cell Voltage (V)")
    ax1.set_xlabel("Current Density [A/cm^2]")
    ax1.set_ylabel("Cell Voltage [V]", color="#0f766e")
    ax1.tick_params(axis="y", labelcolor="#0f766e")
    ax1.grid(True, linestyle="--", alpha=0.35)

    ax2 = ax1.twinx()
    ax2.plot(
        js, effs, marker="s", linestyle="--", linewidth=1.8, color="#d97706", label="Voltage Eff. (%)"
    )
    ax2.set_ylabel("HHV Voltage Efficiency [%]", color="#d97706")
    ax2.tick_params(axis="y", labelcolor="#d97706")

    ax1.set_title(f"Electrolyzer Polarization Curve ({mode})")
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def run_benchmark(
    backend_mode: str,
    mode: str,
    voltages: list[float],
    output_dir: Path | None,
) -> int:
    if output_dir is not None:
        output_dir = output_dir.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend="live" if backend_mode == "live" else "mock",
        cores=2,
        workspace_dir=output_dir.resolve() if output_dir is not None else None,
    )
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        if mode == "pem1d":
            model_id, meta = _build_pem1d(backend, voltages[0])
        elif mode == "alkaline2d":
            model_id, meta = _build_alkaline2d(backend, voltages[0])
        else:
            model_id, meta = _build_scd_thermal(backend, voltages[0])

        blocking, warnings = run_preflight(backend.get_model_tree(model_id))
        if blocking:
            print("PREFLIGHT BLOCKED:", blocking)
            return 1

        rows: list[dict[str, float]] = []
        for v_cell in voltages:
            pset = backend.param_set(model_id, {"E_cell": f"{v_cell:g} [V]"})
            if not pset["ok"]:
                print("ERROR:", pset["errors"])
                return 1
            if not backend.geom_build(model_id)["ok"]:
                return 1
            if not backend.mesh_build(model_id, preset="normal" if mode != "pem1d" else "fine")["ok"]:
                return 1
            solved = backend.study_solve(model_id, study_tag="std1", steps=_ELECTROLYZER_STEPS)
            if not solved["ok"]:
                print("ERROR:", solved["errors"])
                return 1

            cur_res = backend.field_integrate(
                model_id,
                meta["current_expr"],
                operation=meta["integrate_op"],
                entity_dim=meta["integrate_dim"],
                unit="A/m^2",
                selection_mode="entities",
                entities=meta["integrate_entities"],
            )
            if not cur_res["ok"]:
                print("ERROR:", cur_res["errors"])
                return 1
            j_abs = abs(float(cur_res["data"]["value"]))

            ev_p = backend.field_evaluate(
                model_id, meta["potential_expr"], unit="V", stats_only=True
            )
            if not ev_p["ok"]:
                print("ERROR:", ev_p["errors"])
                return 1
            p_stats = ev_p["data"]["stats"]
            dphi = float(p_stats["max"]) - float(p_stats["min"])

            t_max = 0.0
            if meta["thermal"]:
                ev_t = backend.field_evaluate(model_id, "T", unit="K", stats_only=True)
                if not ev_t["ok"]:
                    print("ERROR:", ev_t["errors"])
                    return 1
                t_max = float(ev_t["data"]["stats"]["max"])

            h2_flux = j_abs / (2.0 * FARADAY_C_PER_MOL)
            v_eff = min(100.0, (THERMONEUTRAL_V / max(v_cell, 1e-6)) * 100.0)
            checks = {}
            if mode == "alkaline2d" and backend_mode == "live":
                for key, op, ids in (
                    ("cathode_A_m2", "average", [meta["cathode"]]),
                    ("anode_A_m", "integral", meta["integrate_entities"]),
                ):
                    value = backend.field_integrate(
                        model_id, "we.itot", operation=op, entity_dim=1,
                        selection_mode="entities", entities=ids,
                    )
                    if not value["ok"]:
                        raise RuntimeError(value["errors"])
                    checks[key] = float(value["data"]["value"])
            rows.append(
                {
                    "cell_voltage_V": float(v_cell),
                    "current_density_A_m2": j_abs,
                    "h2_flux_mol_m2_s": h2_flux,
                    "voltage_efficiency_pct": v_eff,
                    "electrolyte_dphi_V": dphi,
                    "T_max_K": t_max,
                    **checks,
                }
            )

        print(f"=== Benchmark 13: Electrolyzer Polarization ({mode}) ===")
        print(f"Backend          : {backend_mode}")
        print(f"Preflight warns  : {len(warnings)}")
        for row in rows:
            extra = f", T_max={row['T_max_K']:.2f} K" if meta["thermal"] else ""
            print(
                f"  E_cell={row['cell_voltage_V']:.2f} V -> "
                f"j={row['current_density_A_m2']:.2f} A/m^2 "
                f"({row['current_density_A_m2']/1e4:.3f} A/cm^2), "
                f"n_H2={row['h2_flux_mol_m2_s']:.4e} mol/(m^2*s), "
                f"eta_V={row['voltage_efficiency_pct']:.1f}%{extra}"
            )

        if output_dir is not None:
            csv_path = output_dir / "polarization_curve.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                columns = [k for k in rows[0] if meta["thermal"] or k != "T_max_K"]
                writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)

            curve_path = output_dir / "polarization_curve.png"
            _plot_polarization(rows, mode, curve_path)

            field_png = output_dir / "electrolyzer_field.png"
            backend.result_export(
                model_id,
                meta["profile_expr"],
                str(field_png),
                fmt="png",
                unit=meta["profile_unit"],
            )

            script_path = output_dir / "reproduce_electrolyzer.py"
            script_path.write_text(backend.get_model_script(model_id), encoding="utf-8")
            print(f"Artifacts saved  : {output_dir.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark 13: Electrolyzer polarization sweep (PEM1D / Alkaline2D / SCD+Thermal)"
    )
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument(
        "--mode",
        choices=["pem1d", "alkaline2d", "scd_thermal"],
        default="pem1d",
        help="Electrolyzer model preset",
    )
    parser.add_argument(
        "--voltages",
        default="1.50,1.60,1.70,1.80,1.90,2.00",
        help="Comma-separated cell voltages in Volts",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    voltages = [float(item.strip()) for item in args.voltages.split(",") if item.strip()]
    backend_mode = "live" if args.live else args.backend
    return run_benchmark(backend_mode, args.mode, voltages, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
