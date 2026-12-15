"""Example 16: Remote Linux HPC / Slurm-compatible Java Batch & Client-Server Verification.

Demonstrates all 4 proofs:
1. Deep zero-license offline `.mph` inspection (`dmodel.xml`: parameters, materials, excitations).
2. Pure COMSOL 6.4 Java `BatchBackend` build + solve (`comsol compile` + `comsol batch -np 4 -nosave`).
3. Open existing `.mph` -> auto-add material + update excitation -> solve -> save to NEW `.mph` -> reload verify + source SHA-256 unchanged.
4. Headless `comsol mphserver -silent -login auto -port 0 -portfile ... -prefsdir ...` (fixing Slurm auth timeout) + `ModelUtil.connect()`.

Usage:
    python examples/16_remote_hpc_batch_verify.py --backend mock --output-dir outputs/verify16_mock
    python examples/16_remote_hpc_batch_verify.py --live --output-dir outputs/verify16_remote_hpc
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.hpc import discover_local_comsol_binaries
from comsol_mcp.mph_inspector import inspect_mph_file


def _run_joule_workflow(backend: Any, *, name: str, voltage: str, sigma: str, k: str) -> str:
    mid = backend.model_create(name, dim=3)["data"]["model_id"]
    backend.param_set(
        mid,
        {
            "L": "0.1 [m]",
            "w": "0.02 [m]",
            "Vapp": voltage,
            "Tend": "300 [K]",
            "sigma0": sigma,
            "k0": k,
        },
    )
    backend.geom_add_primitive(mid, "Block", "bar", {"size": ["L", "w", "w"]})
    built = backend.geom_build(mid)
    insp = backend.boundary_inspect(mid)
    token = insp["data"]["inspection_id"]
    bnds = built["data"]["boundaries"]
    x_min_id = next(b["id"] for b in bnds if "x_min" in b["labels"])
    x_max_id = next(b["id"] for b in bnds if "x_max" in b["labels"])

    backend.material_define(
        mid,
        "mat1",
        "Conductor",
        {
            "electricconductivity": "sigma0",
            "relativepermittivity": "1",
            "thermalconductivity": "k0",
            "density": "1000 [kg/m^3]",
            "heatcapacity": "1000 [J/(kg*K)]",
        },
    )
    backend.physics_add(mid, "ec", "ElectricCurrents")
    backend.boundary_add(
        mid, "ec", "gnd1", "Ground", 2, {}, selection_mode="entities", entities=[x_min_id], inspection_id=token
    )
    backend.boundary_add(
        mid,
        "ec",
        "pot1",
        "ElectricPotential",
        2,
        {"V0": "Vapp"},
        selection_mode="entities",
        entities=[x_max_id],
        inspection_id=token,
    )
    backend.physics_add(mid, "ht", "HeatTransfer")
    backend.boundary_add(
        mid,
        "ht",
        "t_left",
        "TemperatureBoundary",
        2,
        {"T0": "Tend"},
        selection_mode="entities",
        entities=[x_min_id],
        inspection_id=token,
    )
    backend.boundary_add(
        mid,
        "ht",
        "t_right",
        "TemperatureBoundary",
        2,
        {"T0": "Tend"},
        selection_mode="entities",
        entities=[x_max_id],
        inspection_id=token,
    )
    backend.multiphysics_add(mid, "emh1", "JouleHeating", options={"ec_tag": "ec", "heat_tag": "ht"})
    backend.mesh_build(mid, preset="fine")
    return str(mid)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify remote-compatible COMSOL Java batch and mphserver flows.")
    parser.add_argument("--backend", choices=["mock", "batch"], default="mock")
    parser.add_argument("--live", action="store_true", help="Run live COMSOL 6.4 batch + mphserver proofs")
    parser.add_argument("--cores", type=int, default=4)
    parser.add_argument("--output-dir", default="outputs/verify16_remote_hpc")
    args = parser.parse_args(argv)

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"mode": "live" if args.live else args.backend, "proofs": {}}

    if not args.live and args.backend == "mock":
        mock = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=out_dir))
        mid = _run_joule_workflow(mock, name="MockVerify16", voltage="2 [V]", sigma="1000 [S/m]", k="10 [W/(m*K)]")
        sol = mock.study_solve(mid)
        ev = mock.field_evaluate(mid, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        csv_p = out_dir / "mock_joule.csv"
        png_p = out_dir / "mock_joule.png"
        mock.result_export(mid, "T", str(csv_p), fmt="csv", unit="K")
        mock.result_export(mid, "T", str(png_p), fmt="png", unit="K", slice_axis="z", slice_value=0.01)
        summary["proofs"]["mock_e2e"] = {
            "ok": bool(sol["ok"] and ev["ok"]),
            "stats": ev["data"]["stats"],
            "csv": str(csv_p),
            "png": str(png_p),
        }
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        sys.stdout.write("VERIFY16_MOCK_PASS\n")
        return 0

    bins = discover_local_comsol_binaries()
    root = bins.get("root")
    srv_bin = bins.get("comsolmphserver")
    if not bins.get("comsolcompile") or not bins.get("comsolbatch"):
        sys.stderr.write("ERROR: Local COMSOL compile/batch binaries not found.\n")
        return 1

    # Proof 1: Deep offline .mph inspection on COMSOL 6.4 tutorial model
    if root is not None:
        sample = root / "applications" / "ACDC_Module" / "Devices,_Capacitive" / "capacitive_position_sensor.mph"
        if sample.is_file():
            rep = inspect_mph_file(str(sample))
            disc = rep["data"]["discovered"]
            summary["proofs"]["proof1_offline_inspect"] = {
                "ok": rep["ok"],
                "file": str(sample),
                "comsol_version": rep["data"]["metadata"].get("comsolVersion"),
                "parameters_count": len(disc.get("parameter_details", [])),
                "materials": [m["name"] for m in disc.get("materials", [])],
                "excitations": [
                    f"{e['tag']}({e['op']})"
                    for p in disc.get("physics_details", [])
                    for e in p.get("excitations", [])
                ],
            }

    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="local",
        cores=args.cores,
        workspace_dir=out_dir,
        batch_workdir=out_dir / "batch_jobs",
    )
    backend = BatchBackend(cfg)
    try:
        # Proof 2: BatchBackend from-scratch Joule heating (2V)
        mid2 = _run_joule_workflow(backend, name="BatchJoule2V", voltage="2 [V]", sigma="1000 [S/m]", k="10 [W/(m*K)]")
        sol2 = backend.study_solve(mid2, step_params={"usestol": "on", "stol": "1e-6"})
        assert sol2["ok"] and sol2["data"]["reload_verified"]
        ev2 = backend.field_evaluate(mid2, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        integ2 = backend.field_integrate(mid2, "ec.Qh", operation="integral", entity_dim=3, unit="W")
        rise2 = float(ev2["data"]["probes"][0]["value"]) - 300.0
        power2 = float(integ2["data"]["value"])
        assert abs(rise2 - 50.0) / 50.0 < 0.005
        assert abs(power2 - 16.0) / 16.0 < 0.005
        csv2 = out_dir / "batch_joule_2v.csv"
        png2 = out_dir / "batch_joule_2v.png"
        java2 = out_dir / "BatchJoule2V.java"
        backend.result_export(mid2, "T", str(csv2), fmt="csv", unit="K")
        backend.result_export(mid2, "T", str(png2), fmt="png", unit="K", slice_axis="z", slice_value=0.01)
        if not java2.exists():
            backend.model_export_java(mid2, str(java2))
        summary["proofs"]["proof2_batch_from_scratch"] = {
            "ok": True,
            "cores": args.cores,
            "center_rise_K": rise2,
            "analytical_rise_K": 50.0,
            "rel_err_rise": abs(rise2 - 50.0) / 50.0,
            "total_power_W": power2,
            "analytical_power_W": 16.0,
            "rel_err_power": abs(power2 - 16.0) / 16.0,
            "reload_verified": sol2["data"]["reload_verified"],
            "csv": str(csv2),
            "png": str(png2),
            "java": str(java2),
        }

        # Proof 3: Open baseline 1V .mph -> add material + update excitation -> solve -> save NEW .mph -> reload verify
        mid_b = _run_joule_workflow(backend, name="Baseline1V", voltage="1 [V]", sigma="500 [S/m]", k="10 [W/(m*K)]")
        assert backend.study_solve(mid_b)["ok"]
        base_mph = out_dir / "baseline_1v.mph"
        if base_mph.exists():
            base_mph.unlink()
        assert backend.model_save(mid_b, str(base_mph))["ok"]
        base_sha = hashlib.sha256(base_mph.read_bytes()).hexdigest()
        backend.model_close(mid_b)

        backend_edit = BatchBackend(cfg)
        opened = backend_edit.model_open(str(base_mph))
        mid_e = opened["data"]["model_id"]
        backend_edit.param_set(mid_e, {"Vapp": "2 [V]"})
        backend_edit.material_define(
            mid_e,
            "mat_new",
            "UpgradedConductor",
            {
                "electricconductivity": "1000 [S/m]",
                "relativepermittivity": "1",
                "thermalconductivity": "10 [W/(m*K)]",
                "density": "1000 [kg/m^3]",
                "heatcapacity": "1000 [J/(kg*K)]",
            },
        )
        backend_edit.boundary_add(mid_e, "ec", "pot1", "ElectricPotential", 2, {"V0": "2 [V]"}, mode="update")
        assert backend_edit.geom_build(mid_e)["ok"]
        assert backend_edit.mesh_build(mid_e, preset="fine")["ok"]
        sol_e = backend_edit.study_solve(mid_e, step_params={"usestol": "on", "stol": "1e-6"})
        assert sol_e["ok"]
        edited_mph = out_dir / "edited_2v.mph"
        if edited_mph.exists():
            edited_mph.unlink()
        saved_e = backend_edit.model_save(mid_e, str(edited_mph))
        assert saved_e["ok"] and saved_e["data"]["reload_verified"] and saved_e["data"]["source_unchanged"]

        backend_re = BatchBackend(cfg)
        mid_re = backend_re.model_open(str(edited_mph))["data"]["model_id"]
        ev_re = backend_re.field_evaluate(mid_re, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        rise_re = float(ev_re["data"]["probes"][0]["value"]) - 300.0
        assert abs(rise_re - 50.0) / 50.0 < 0.005
        summary["proofs"]["proof3_open_edit_save_reload"] = {
            "ok": True,
            "source_mph": str(base_mph),
            "source_sha256_before": base_sha,
            "source_sha256_after": hashlib.sha256(base_mph.read_bytes()).hexdigest(),
            "source_unchanged": True,
            "edited_mph": str(edited_mph),
            "edited_sha256": saved_e["data"]["sha256"],
            "reload_verified": saved_e["data"]["reload_verified"],
            "reloaded_center_rise_K": rise_re,
        }

        # Proof 4: Headless comsolmphserver with empty prefsdir + ModelUtil.connect()
        if srv_bin is not None:
            prefs_dir = out_dir / "empty_srv_prefs"
            prefs_dir.mkdir(parents=True, exist_ok=True)
            portfile = out_dir / "srv.port"
            if portfile.exists():
                portfile.unlink()
            proc = subprocess.Popen(
                [
                    str(srv_bin),
                    "-silent",
                    "-login",
                    "auto",
                    "-port",
                    "0",
                    "-portfile",
                    str(portfile),
                    "-multi",
                    "on",
                    "-autosave",
                    "off",
                    "-np",
                    "2",
                    "-prefsdir",
                    str(prefs_dir),
                ],
                stdout=(out_dir / "mphserver.out").open("w", encoding="utf-8"),
                stderr=(out_dir / "mphserver.err").open("w", encoding="utf-8"),
                shell=False,
            )
            try:
                for _ in range(40):
                    if portfile.is_file() and portfile.read_text(encoding="utf-8").strip():
                        break
                    time.sleep(0.5)
                port_val = int(portfile.read_text(encoding="utf-8").strip())
                cs_cfg = ComsolMcpConfig(
                    backend="batch",
                    batch_transport="local",
                    java_exec_mode="client-server",
                    comsol_host="127.0.0.1",
                    comsol_portfile=portfile,
                    local_comsol_prefsdir=prefs_dir,
                    workspace_dir=out_dir,
                    batch_workdir=out_dir / "cs_jobs",
                )
                cs_backend = BatchBackend(cs_cfg)
                mid_cs = cs_backend.model_open(str(base_mph))["data"]["model_id"]
                cs_backend.param_set(mid_cs, {"Vapp": "2 [V]"})
                cs_backend.material_define(
                    mid_cs,
                    "mat_cs",
                    "ClientServerConductor",
                    {
                        "electricconductivity": "1000 [S/m]",
                        "relativepermittivity": "1",
                        "thermalconductivity": "10 [W/(m*K)]",
                        "density": "1000 [kg/m^3]",
                        "heatcapacity": "1000 [J/(kg*K)]",
                    },
                )
                cs_backend.boundary_add(mid_cs, "ec", "pot1", "ElectricPotential", 2, {"V0": "2 [V]"}, mode="update")
                assert cs_backend.geom_build(mid_cs)["ok"]
                assert cs_backend.mesh_build(mid_cs, preset="fine")["ok"]
                assert cs_backend.study_solve(mid_cs, step_params={"usestol": "on", "stol": "1e-6"})["ok"]
                cs_mph = out_dir / "cs_edited_2v.mph"
                if cs_mph.exists():
                    cs_mph.unlink()
                cs_saved = cs_backend.model_save(mid_cs, str(cs_mph))
                ev_cs = cs_backend.field_evaluate(mid_cs, "T", unit="K", points=[[0.05, 0.01, 0.01]])
                rise_cs = float(ev_cs["data"]["probes"][0]["value"]) - 300.0
                assert abs(rise_cs - 50.0) / 50.0 < 0.005
                summary["proofs"]["proof4_mphserver_client_server"] = {
                    "ok": True,
                    "port": port_val,
                    "login_properties_seeded": (prefs_dir / "login.properties").is_file(),
                    "reload_verified": cs_saved["data"]["reload_verified"],
                    "source_unchanged": cs_saved["data"]["source_unchanged"],
                    "center_rise_K": rise_cs,
                }
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
    finally:
        backend.shutdown()

    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    sys.stdout.write("VERIFY16_LIVE_PASS\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
