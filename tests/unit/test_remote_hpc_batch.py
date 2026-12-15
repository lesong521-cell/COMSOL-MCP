"""Unit tests for deep .mph inspection, Java codegen, SSH/Slurm runners, BatchBackend, and CLI."""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import numpy as np
import pytest

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.cli import main as cli_main
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.hpc import (
    BatchJobOutcome,
    SlurmSshBatchRunner,
    SshBatchRunner,
    validate_remote_path,
    validate_slurm_extra_arg,
    validate_slurm_option,
    validate_ssh_target,
)
from comsol_mcp.java_codegen import (
    BATCH_OK_SENTINEL,
    render_batch_job_java,
    render_standalone_java,
)
from comsol_mcp.mph_inspector import decode_comsol_encoded_value, inspect_mph_file
from comsol_mcp.server import create_server


def _write_synthetic_comsol64_mph(path: Path) -> None:
    modelinfo = """<?xml version="1.0" encoding="UTF-8"?>
<modelInfo comsolVersion="6.4.0.429" title="RemoteSensor" description="Test" lastComputationTime="12.5 s" lastComputationVersion="COMSOL 6.4.0.429" solvedFileSize="1024">
  <historyInfo createdIn="COMSOL Multiphysics 6.4 (Build: 429)" author="tester"/>
  <licenseInfo products="ACDC|HEATTRANSFER"/>
  <physicsInfo physics="Electrostatics"/>
  <geometryInfo><geom tag="geom1" dimension="3"/></geometryInfo>
</modelInfo>"""
    dmodel = """<?xml version="1.0" encoding="UTF-8"?>
<Model tag="Model1" name="sensor.mph">
  <ModelParam tag="param" name="Parameters">
    <expressions name="V_app" expr="5 [V]" descr="Applied voltage"/>
    <expressions name="T_op" expr="300 [K]" descr="Operating temperature"/>
  </ModelParam>
  <GeomList tag="geom">
    <GeomSequence tag="geom1" name="Geometry 1">
      <sdim>3</sdim>
      <GeomFeatureList tag="feature">
        <GeomFeature op="Block" tag="blk1" name="Block 1"/>
      </GeomFeatureList>
    </GeomSequence>
  </GeomList>
  <SelectionList tag="selection">
    <SelectionFeature tag="sel_top" name="Top">
      <selection selType="GEOMDIM"><explicit dim="2" geom="/geom/geom1" entities="6"/></selection>
    </SelectionFeature>
  </SelectionList>
  <MaterialList tag="material">
    <Material op="Common" tag="mat1" name="Copper">
      <selection selType="GEOMDIM"><explicit dim="3" geom="/geom/geom1" entities="1"/></selection>
      <MaterialModel op="def" tag="def" name="Basic">
        <param param="thermalconductivity" value="9|1,'400[W/(m*K)]'|1,'0'|1,'0'|1,'0'|1,'400[W/(m*K)]'|1,'0'|1,'0'|1,'0'|1,'400[W/(m*K)]'"/>
        <param param="density" value="1|1,'8960[kg/m^3]'"/>
        <param param="family" value="custom"/>
      </MaterialModel>
    </Material>
  </MaterialList>
  <PhysicsList tag="physics">
    <Physics op="Electrostatics" tag="es" name="Electrostatics">
      <geom>/geom/geom1</geom>
      <PhysicsFeatureList tag="feature">
        <PhysicsFeature op="FreeSpace" tag="fsp1" name="Free Space 1">
          <edim>3</edim>
        </PhysicsFeature>
        <PhysicsFeature op="ElectricPotential" tag="pot1" name="Electric Potential 1">
          <edim>2</edim>
          <selection selType="GEOMDIM"><explicit dim="2" geom="/geom/geom1" entities="6"/></selection>
          <param param="V0" value="1|1,'V_app'"/>
          <param param="hiddenButtonForSomething" value="1|1,'0'"/>
        </PhysicsFeature>
      </PhysicsFeatureList>
    </Physics>
  </PhysicsList>
  <MultiphysicsList tag="multiphysics">
    <MultiphysicsCoupling op="ElectromagneticHeating" tag="emh1" name="Electromagnetic Heating 1"/>
  </MultiphysicsList>
  <MeshList tag="mesh">
    <MeshSequence tag="mesh1" name="Mesh 1">
      <built>true</built>
      <buildOutput>1|4,'Tetrahedra','1200','0.4','0.8'</buildOutput>
    </MeshSequence>
  </MeshList>
  <StudyList tag="study">
    <Study tag="std1" name="Study 1">
      <StudyFeatureList tag="feature">
        <StudyFeature op="Stationary" tag="stat" name="Stationary">
          <propertyValue name="p:rtol" value="1e-6"/>
        </StudyFeature>
      </StudyFeatureList>
    </Study>
  </StudyList>
  <SolutionData tag="soldata">
    <SolutionNative tag="sol1">
      <analysisType>STATIONARY</analysisType>
      <pName>1,'V_app'</pName>
      <solnumDescriptions>2,'1','2'</solnumDescriptions>
    </SolutionNative>
  </SolutionData>
</Model>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("modelinfo.xml", modelinfo)
        zf.writestr("dmodel.xml", dmodel)
        zf.writestr("mesh1.mphbin", b"mesh")
        zf.writestr("sol1.mphphb", b"sol")


def test_deep_dmodel_xml_inspection_and_decoding(tmp_path: Path) -> None:
    assert decode_comsol_encoded_value("1|1,'2[cm]'") == "2[cm]"
    assert decode_comsol_encoded_value("1|3,'0','1[V/m]','0'") == ["0", "1[V/m]", "0"]
    assert (
        decode_comsol_encoded_value(
            "9|1,'0.26[W/(m*K)]'|1,'0'|1,'0'|1,'0'|1,'0.26[W/(m*K)]'|1,'0'|1,'0'|1,'0'|1,'0.26[W/(m*K)]'"
        )
        == "0.26[W/(m*K)]"
    )
    assert decode_comsol_encoded_value("1|0") == []

    mph_path = tmp_path / "remote_sensor.mph"
    _write_synthetic_comsol64_mph(mph_path)
    report = inspect_mph_file(str(mph_path), workspace_dir=tmp_path)
    assert report["ok"] is True
    meta = report["data"]["metadata"]
    assert meta["comsolVersion"] == "6.4.0.429"
    assert meta["used_products"] == ["ACDC", "HEATTRANSFER"]

    disc = report["data"]["discovered"]
    assert disc["parameters"] == ["T_op", "V_app"]
    assert disc["parameter_details"][0]["expr"] == "5 [V]"
    assert disc["materials"][0]["name"] == "Copper"
    assert disc["materials"][0]["property_groups"]["def"]["thermalconductivity"] == "400[W/(m*K)]"
    assert "family" not in disc["materials"][0]["property_groups"]["def"]
    phys = disc["physics_details"][0]
    assert phys["tag"] == "es"
    assert [e["tag"] for e in phys["excitations"]] == ["pot1"]
    assert phys["excitations"][0]["params"]["V0"] == "V_app"
    assert "hiddenButtonForSomething" not in phys["excitations"][0]["params"]
    assert disc["multiphysics"][0]["type"] == "ElectromagneticHeating"
    assert disc["mesh_details"][0]["built"] is True
    assert disc["study_details"][0]["steps"][0]["type"] == "Stationary"
    assert disc["solutions"][0]["num_solutions"] == 2


def test_java_codegen_batch_and_client_server_modes() -> None:
    ops = [
        {"op": "param_set", "params": {"V_app": "5 [V]", "note": 'line1\n"q"'}},
        {"op": "material_define", "tag": "mat1", "label": "Copper", "properties": {"electricconductivity": "5.9e7 [S/m]"}, "selection_mode": "all"},
        {"op": "physics_add", "tag": "ec", "interface": "ConductiveMedia", "geom_tag": "geom1"},
        {
            "op": "boundary_add",
            "physics_tag": "ec",
            "feature_tag": "pot1",
            "feature_type": "ElectricPotential",
            "dim": 2,
            "properties": {"V0": "V_app"},
            "selection_mode": "entities",
            "entities": [6],
            "mode": "upsert",
        },
        {"op": "mesh_build", "mesh_tag": "mesh1", "preset_hauto": 5, "element_type": "FreeTet"},
        {
            "op": "study_solve",
            "study_tag": "std1",
            "study_type": "Stationary",
            "auxiliary_sweep": {"param": "V_app", "values": [1.0, 2.0], "unit": "V", "continuation": "last"},
        },
    ]
    batch_java = render_batch_job_java(
        "JobRun",
        mode="solve",
        loaded_from="/scratch/in.mph",
        ops=ops,
        manifest_path="/scratch/manifest.json",
        output_mph="/scratch/out.mph",
        verify_reload=True,
        connect_mode="batch",
    )
    assert BATCH_OK_SENTINEL in batch_java
    assert 'ModelUtil.load("Model", "/scratch/in.mph")' in batch_java
    assert 'ModelUtil.load("Model_Verify", "/scratch/out.mph")' in batch_java
    assert 'step_std1_6.set("plistarr", new String[]{"1 2"})' in batch_java
    assert "ModelUtil.connect" not in batch_java

    cs_java = render_standalone_java(
        "RemoteClientJob",
        loaded_from="/scratch/in.mph",
        ops=ops,
        connect_mode="client-server",
        output_mph="/scratch/out.mph",
        verify_reload=True,
    )
    assert "ModelUtil.connect(host, port" in cs_java
    assert "ModelUtil.disconnect();" in cs_java
    assert "COMSOL_PASSWORD" in cs_java
    assert "secret" not in cs_java


def test_ssh_and_slurm_input_validation_rejects_injection() -> None:
    assert validate_ssh_target("user@hpc-login.edu") == "user@hpc-login.edu"
    for bad in ("", "-oProxyCommand=id", "user@host;rm -rf /", "a b"):
        with pytest.raises(ValueError):
            validate_ssh_target(bad)

    assert validate_remote_path("/scratch/u/a.mph", "/scratch/u") == "/scratch/u/a.mph"
    with pytest.raises(PermissionError):
        validate_remote_path("/etc/passwd", "/scratch/u")
    with pytest.raises(ValueError):
        validate_remote_path("/scratch/u/../etc/passwd", "/scratch/u")

    for bad_slurm in ("normal;id", "01:00:00\n#SBATCH", "gpu foo"):
        with pytest.raises(ValueError):
            validate_slurm_option("partition", bad_slurm)
    with pytest.raises(ValueError):
        validate_slurm_extra_arg("--qos=normal;id")


def test_slurm_ssh_runner_commands_polling_and_sentinel(tmp_path: Path) -> None:
    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="ssh",
        ssh_target="alice@cluster.edu",
        ssh_port=2222,
        remote_workdir="/scratch/alice/work",
        remote_comsol_bin="/opt/comsol64/multiphysics/bin/glnxa64/comsol",
        scheduler="slurm",
        slurm_mode="sbatch",
        slurm_nodes=1,
        slurm_ntasks=1,
        slurm_cpus_per_task=4,
        slurm_partition="compute",
        remote_setup_cmd="module load comsol/6.4",
        slurm_time="00:30:00",
        slurm_poll_interval=0.01,
    )
    runner = SlurmSshBatchRunner(cfg)
    calls: list[list[str]] = []
    scripts: list[str] = []
    poll_count = 0
    attempts = 0

    def fake_run(cmd: list[str], **kwargs: Any) -> Mock:
        nonlocal poll_count, attempts
        calls.append(cmd)
        inp = kwargs.get("input") or ""
        if inp:
            scripts.append(inp)
        res = Mock(returncode=0, stdout="", stderr="")
        if Path(cmd[0]).stem.lower() == "scp":
            # Simulate downloading manifest.json / batch.log
            local_dst = Path(cmd[-1])
            if local_dst.name == "manifest.json":
                attempts += 1
                if attempts == 1:
                    return Mock(returncode=1, stdout="", stderr="not visible yet")
                local_dst.write_text(
                    json.dumps({"ok": True, "sentinel": BATCH_OK_SENTINEL, "solved": True}),
                    encoding="utf-8",
                )
            elif local_dst.name == "batch.log":
                local_dst.write_text("COMSOL 6.4.0.429 done\n", encoding="utf-8")
            return res
        if "sbatch --parsable" in inp:
            res.stdout = "987654\n"
        elif "squeue -h -j" in inp:
            poll_count += 1
            res.stdout = "RUNNING|None\n" if poll_count == 1 else ""
        elif "sacct -n -P -j" in inp:
            res.stdout = "987654|COMPLETED|0:0|00:00:12\n"
        return res

    with patch("comsol_mcp.hpc.subprocess.run", side_effect=fake_run):
        outcome = runner.execute_java_job(
            class_name="TestJob",
            java_source="public class TestJob {}",
            job_dir=tmp_path / "job1",
            remote_job_dir="/scratch/alice/work/jobs/job1",
        )

    assert outcome.ok is True
    assert outcome.slurm_job_id == "987654"
    assert outcome.slurm_state == "COMPLETED"
    assert outcome.slurm_exit_code == "0:0"
    assert all("-p" in c or "-P" in c for c in calls)
    sbatch_text = (tmp_path / "job1" / "job.sbatch").read_text(encoding="utf-8")
    assert "#SBATCH --nodes=1" in sbatch_text
    assert "#SBATCH --ntasks=1" in sbatch_text
    assert "#SBATCH --cpus-per-task=4" in sbatch_text
    assert "#SBATCH --partition=compute" in sbatch_text
    assert "batch -np 4 -nosave" in sbatch_text
    assert attempts == 2
    assert "srun " not in sbatch_text
    assert "module load comsol/6.4" in sbatch_text

    def interrupted(cmd: list[str], **kwargs: Any) -> Mock:
        if "squeue -h -j" in kwargs.get("input", ""):
            raise KeyboardInterrupt
        return fake_run(cmd, **kwargs)

    with patch("comsol_mcp.hpc.subprocess.run", side_effect=interrupted), pytest.raises(KeyboardInterrupt):
        runner.execute_java_job(
            class_name="TestJob",
            java_source="public class TestJob {}",
            job_dir=tmp_path / "interrupted",
            remote_job_dir="/scratch/alice/work/jobs/interrupted",
        )
    assert any("scancel 987654" in command for command in scripts)

    # Sentinel check: even if exit code is 0, missing sentinel MUST fail
    def fake_run_bad_manifest(cmd: list[str], **kwargs: Any) -> Mock:
        inp = kwargs.get("input") or ""
        res = Mock(returncode=0, stdout="", stderr="")
        if Path(cmd[0]).stem.lower() == "scp":
            local_dst = Path(cmd[-1])
            if local_dst.name == "manifest.json":
                local_dst.write_text(json.dumps({"ok": True}), encoding="utf-8")
            return res
        if "sbatch --parsable" in inp:
            res.stdout = "112233\n"
        elif "sacct -n -P -j" in inp:
            res.stdout = "112233|COMPLETED|0:0|00:00:02\n"
        return res

    with patch("comsol_mcp.hpc.subprocess.run", side_effect=fake_run_bad_manifest):
        bad_outcome = runner.execute_java_job(
            class_name="TestBad",
            java_source="public class TestBad {}",
            job_dir=tmp_path / "job2",
            remote_job_dir="/scratch/alice/work/jobs/job2",
        )
    assert bad_outcome.ok is False


def test_ssh_remote_mph_inspection_via_unzip_mock(tmp_path: Path) -> None:
    mph_path = tmp_path / "cluster_model.mph"
    _write_synthetic_comsol64_mph(mph_path)
    with zipfile.ZipFile(mph_path) as zf:
        info_b64 = base64.b64encode(zf.read("modelinfo.xml")).decode("ascii")
        dmod_b64 = base64.b64encode(zf.read("dmodel.xml")).decode("ascii")

    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="ssh",
        ssh_target="alice@cluster.edu",
        remote_workdir="/scratch/alice",
    )
    runner = SshBatchRunner(cfg)
    fake_proc = Mock(
        returncode=0,
        stdout=f"__SIZE__=12345\n__SHA__={'a'*64}\n__INFO_B64__={info_b64}\n__DMOD_B64__={dmod_b64}\n",
        stderr="",
    )
    with patch("comsol_mcp.hpc.subprocess.run", return_value=fake_proc):
        rep = runner.inspect_remote_mph("/scratch/alice/cluster_model.mph")
    assert rep["ok"] is True
    assert rep["data"]["discovered"]["materials"][0]["name"] == "Copper"
    assert rep["data"]["discovered"]["physics_details"][0]["excitations"][0]["tag"] == "pot1"


class _FakeBatchRunner:
    is_remote = False

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.jobs: list[tuple[str, str]] = []

    def probe(self) -> dict[str, Any]:
        return {"ok": True, "transport": "fake", "reported_version": "COMSOL 6.4.0.429"}

    def inspect_remote_mph(self, remote_path: str) -> dict[str, Any]:
        raise NotImplementedError

    def file_sha256(self, path: str) -> str:
        p = Path(path)
        if p.is_file():
            return hashlib.sha256(p.read_bytes()).hexdigest()
        return hashlib.sha256(self.files[path]).hexdigest()

    def path_exists(self, path: str) -> bool:
        return Path(path).is_file() or path in self.files

    def copy_model_file(self, src: str, dst: str) -> None:
        data = Path(src).read_bytes() if Path(src).is_file() else self.files[src]
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(data)

    def upload_file(self, local_path: Path, remote_path: str) -> str:
        self.files[remote_path] = local_path.read_bytes()
        return remote_path

    def download_file(self, remote_path: str, local_path: Path) -> Path:
        data = Path(remote_path).read_bytes() if Path(remote_path).is_file() else self.files[remote_path]
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(data)
        return local_path

    def remove_job_dir(self, job_dir: str) -> None:
        p = Path(job_dir)
        if p.is_dir():
            for child in list(p.iterdir()):
                if child.is_file():
                    child.unlink()
            try:
                p.rmdir()
            except OSError:
                pass

    def execute_java_job(
        self,
        *,
        class_name: str,
        java_source: str,
        job_dir: Path,
        remote_job_dir: str | None = None,
        extra_downloads: list[tuple[str, Path]] | None = None,
        timeout_sec: float | None = None,
    ) -> BatchJobOutcome:
        del remote_job_dir, timeout_sec
        self.jobs.append((class_name, java_source))
        job_dir.mkdir(parents=True, exist_ok=True)
        if class_name.startswith("GeomInspect_"):
            if '"Rectangle"' in java_source or 'create("geom1", 2)' in java_source:
                return BatchJobOutcome(
                    ok=True,
                    manifest={
                        "ok": True,
                        "sentinel": BATCH_OK_SENTINEL,
                        "entities": {"domains": 1, "boundaries": 4, "edges": 4, "vertices": 4},
                        "bounding_box": [0.0, 2e-3, 0.0, 1e-2],
                        "domains": [{"id": 1, "bbox": [0.0, 2e-3, 0.0, 1e-2], "measure": 2e-5}],
                        "boundaries": [
                            {"id": 1, "bbox": [0.0, 0.0, 0.0, 1e-2], "measure": 1e-2},
                            {"id": 2, "bbox": [0.0, 2e-3, 0.0, 0.0], "measure": 2e-3},
                            {"id": 3, "bbox": [0.0, 2e-3, 1e-2, 1e-2], "measure": 2e-3},
                            {"id": 4, "bbox": [2e-3, 2e-3, 0.0, 1e-2], "measure": 1e-2},
                        ],
                        "selections": {},
                    },
                )
            return BatchJobOutcome(
                ok=True,
                manifest={
                    "ok": True,
                    "sentinel": BATCH_OK_SENTINEL,
                    "entities": {"domains": 1, "boundaries": 6, "edges": 12, "vertices": 8},
                    "bounding_box": [0.0, 0.1, 0.0, 0.02, 0.0, 0.02],
                    "domains": [{"id": 1, "bbox": [0.0, 0.1, 0.0, 0.02, 0.0, 0.02], "measure": 4e-5}],
                    "boundaries": [
                        {"id": 1, "bbox": [0.0, 0.0, 0.0, 0.02, 0.0, 0.02], "measure": 4e-4},
                        {"id": 2, "bbox": [0.0, 0.1, 0.0, 0.0, 0.0, 0.02], "measure": 2e-3},
                        {"id": 3, "bbox": [0.0, 0.1, 0.0, 0.02, 0.0, 0.0], "measure": 2e-3},
                        {"id": 4, "bbox": [0.0, 0.1, 0.02, 0.02, 0.0, 0.02], "measure": 2e-3},
                        {"id": 5, "bbox": [0.0, 0.1, 0.0, 0.02, 0.02, 0.02], "measure": 2e-3},
                        {"id": 6, "bbox": [0.1, 0.1, 0.0, 0.02, 0.0, 0.02], "measure": 4e-4},
                    ],
                    "selections": {},
                },
            )
        if class_name.startswith(("SolveJob_", "SaveModel_")):
            # Write dummy output_mph parsed from java_source model.save("...")
            for line in java_source.splitlines():
                if "model.save(" in line:
                    out_p = line.split('model.save("', 1)[1].split('")', 1)[0].replace("\\\\", "\\")
                    Path(out_p).parent.mkdir(parents=True, exist_ok=True)
                    Path(out_p).write_bytes(b"fake solved mph")
                    break
            return BatchJobOutcome(
                ok=True,
                manifest={
                    "ok": True,
                    "sentinel": BATCH_OK_SENTINEL,
                    "reload_verified": True,
                    "solved": True,
                    "mesh_elements": 1100,
                    "solution_datasets": [{"dataset_tag": "dset1", "solution_tag": "sol1", "study_tag": "std1"}],
                },
            )
        if class_name.startswith("EvalField_"):
            coords = np.array([[0.0, 0.01, 0.01], [0.05, 0.01, 0.01], [0.1, 0.01, 0.01]], dtype="<f8")
            vals = np.array([300.0, 350.0, 400.0], dtype="<f8")
            (job_dir / "coords.f64").write_bytes(coords.tobytes())
            (job_dir / "values.f64").write_bytes(vals.tobytes())
            return BatchJobOutcome(
                ok=True,
                manifest={
                    "ok": True,
                    "sentinel": BATCH_OK_SENTINEL,
                    "dataset_tag": "dset1",
                    "solution_tag": "sol1",
                    "study_tag": "std1",
                    "solution_index": 1,
                    "frames": 1,
                    "nodes": 3,
                    "dim": 3,
                },
                downloaded_files={"coords.f64": job_dir / "coords.f64", "values.f64": job_dir / "values.f64"},
            )
        if class_name.startswith("IntegField_"):
            return BatchJobOutcome(
                ok=True,
                manifest={
                    "ok": True,
                    "sentinel": BATCH_OK_SENTINEL,
                    "dataset_tag": "dset1",
                    "solution_tag": "sol1",
                    "study_tag": "std1",
                    "solution_index": 1,
                    "values": [16.0],
                },
            )
        if class_name.startswith("BatchPost_"):
            import re as _re

            ev_keys = _re.findall(r'jsonEscape\("(ev_\d+)"\)', java_source)
            int_keys = _re.findall(r'jsonEscape\("(int_\d+)"\)', java_source)
            dl_map = {rname: lpath for rname, lpath in (extra_downloads or [])}
            coords_2d = np.array(
                [[0.0, 0.0], [2e-3, 0.0], [0.0, 1e-2], [2e-3, 1e-2]], dtype="<f8"
            )
            ev_entries = []
            for ekey in ev_keys:
                idx_s = ekey.split("_", 1)[1]
                c_p = dl_map[f"coords_{idx_s}.f64"]
                v_p = dl_map[f"values_{idx_s}.f64"]
                c_p.write_bytes(coords_2d.tobytes())
                single_frame = 'solution_index":1' in java_source or "reqIdx = 2" in java_source
                vals_arr = (
                    np.array([300.0, 310.0, 305.0, 320.0], dtype="<f8")
                    if single_frame
                    else np.array(
                        [[300.0, 305.0, 302.0, 310.0], [300.0, 315.0, 310.0, 330.0]],
                        dtype="<f8",
                    )
                )
                v_p.write_bytes(vals_arr.tobytes())
                n_frames = 1 if vals_arr.ndim == 1 else vals_arr.shape[0]
                ev_entries.append(
                    {
                        "key": ekey,
                        "dataset_tag": "dset1",
                        "solution_tag": "sol1",
                        "study_tag": "std1",
                        "solution_index": 2 if n_frames == 2 else 2,
                        "frames": n_frames,
                        "nodes": 4,
                        "dim": 2,
                    }
                )
            int_entries = [
                {
                    "key": ikey,
                    "dataset_tag": "dset1",
                    "solution_tag": "sol1",
                    "study_tag": "std1",
                    "solution_index": 2,
                    "values": [100.0 * (k + 1), 250.0 * (k + 1)],
                }
                for k, ikey in enumerate(int_keys)
            ]
            return BatchJobOutcome(
                ok=True,
                manifest={
                    "ok": True,
                    "sentinel": BATCH_OK_SENTINEL,
                    "evaluations": ev_entries,
                    "integrations": int_entries,
                },
                downloaded_files=dl_map,
            )
        raise AssertionError(f"Unexpected class {class_name}")


def test_batch_backend_open_edit_solve_save_and_export(tmp_path: Path) -> None:
    src_mph = tmp_path / "input.mph"
    _write_synthetic_comsol64_mph(src_mph)
    src_sha = hashlib.sha256(src_mph.read_bytes()).hexdigest()

    cfg = ComsolMcpConfig(backend="batch", workspace_dir=tmp_path, batch_workdir=tmp_path / "jobs")
    backend = BatchBackend(cfg, runner=_FakeBatchRunner())
    mcp = create_server(cfg, backend=backend)

    doc = backend.doctor(check_live=True)
    assert doc["ok"] is True and doc["data"]["live_connected"] is True

    opened = backend.model_open(str(src_mph))
    assert opened["ok"] is True
    mid = opened["data"]["model_id"]
    assert opened["data"]["source_sha256"] == src_sha

    assert backend.material_define(mid, "mat2", "Aluminum", {}, preset="aluminum")["ok"] is True
    insp = backend.boundary_inspect(mid)
    assert insp["ok"] is True
    assert (
        backend.boundary_add(
            mid,
            "es",
            "pot1",
            "ElectricPotential",
            2,
            {"V0": "10 [V]"},
            selection_mode="entities",
            entities=[6],
            inspection_id=insp["data"]["inspection_id"],
            mode="upsert",
        )["ok"]
        is True
    )
    assert backend.mesh_build(mid, preset="normal")["ok"] is True
    solved = backend.study_solve(mid, study_tag="std1", study_type="Stationary")
    assert solved["ok"] is True and solved["data"]["reload_verified"] is True

    out_mph = tmp_path / "edited.mph"
    saved = backend.model_save(mid, str(out_mph))
    assert saved["ok"] is True
    assert saved["data"]["source_unchanged"] is True
    assert saved["data"]["reload_verified"] is True

    ev = backend.field_evaluate(mid, "T", unit="K", points=[[0.05, 0.01, 0.01]])
    assert ev["ok"] is True and ev["data"]["probes"][0]["value"] == pytest.approx(350.0)

    integ = backend.field_integrate(mid, "ec.Qh", operation="integral", entity_dim=3, unit="W")
    assert integ["ok"] is True and integ["data"]["value"] == pytest.approx(16.0)

    csv_path = tmp_path / "out.csv"
    assert backend.result_export(mid, "T", str(csv_path), fmt="csv")["ok"] is True
    assert csv_path.is_file()

    java_path = tmp_path / "EditedJob.java"
    assert backend.model_export_java(mid, str(java_path))["ok"] is True
    assert "public class EditedJob" in java_path.read_text(encoding="utf-8")
    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]


def test_hpc_cli_slurm_scripts_and_probe_java(capsys: pytest.CaptureFixture[str]) -> None:
    for mode, expected in [
        ("batch", "-nosave"),
        ("mphserver", "-silent -login auto"),
        ("mcp-http", "streamable-http"),
    ]:
        rc = cli_main(
            [
                "hpc",
                "slurm-script",
                "--mode",
                mode,
                "--slurm-nodes",
                "1",
                "--slurm-ntasks",
                "1",
                "--slurm-cpus-per-task",
                "4",
                "--slurm-partition",
                "cpu",
            ]
        )
        assert rc == 0
        out = capsys.readouterr().out
        assert "#SBATCH --cpus-per-task=4" in out
        assert expected in out

    rc2 = cli_main(["hpc", "probe-java", "--loaded-from", "/scratch/in.mph", "--output-mph", "/scratch/out.mph"])
    assert rc2 == 0
    jout = capsys.readouterr().out
    assert "ModelUtil.connect" in jout
    assert "ModelUtil.load" in jout


def test_live_backend_portfile_and_password_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    portfile = tmp_path / "srv.port"
    portfile.write_text("2044\n", encoding="utf-8")

    fake_mph = Mock(__version__="1.4.0")
    fake_mph.discovery.find_backends.return_value = [{"name": "6.4"}]
    fake_mph.discovery.backend.return_value = {"name": "6.4"}
    client = fake_mph.Client.return_value
    client.version = "6.4"
    client.java.getComsolVersion.return_value = "COMSOL Multiphysics 6.4.0.293"
    client.modules.return_value = ["COMSOL Multiphysics"]
    monkeypatch.setattr(LiveBackend, "_import_comsol", staticmethod(lambda: (fake_mph, object())))

    cfg = ComsolMcpConfig(
        comsol_version="6.4",
        comsol_host="hpc-node",
        comsol_portfile=portfile,
        comsol_user="alice",
        comsol_password="super-secret-password",
    )
    backend = LiveBackend(cfg)
    doc = backend.doctor(check_live=True)
    assert doc["ok"] is True
    assert "super-secret-password" not in json.dumps(doc)
    fake_mph.Client.assert_called_once_with(host=None, version="6.4")
    client.java.connect.assert_called_once_with("hpc-node", 2044, "alice", "super-secret-password")


def test_cli_hpc_doctor_infers_ssh_transport_and_probe_checks_apiplugins(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen_cmds: list[list[str]] = []
    seen_scripts: list[str] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(cmd)
        seen_scripts.append(str(kwargs.get("input", "")))
        assert Path(cmd[0]).stem.lower() == "ssh"
        assert "alice@hpc" in cmd
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=(
                "HOST=login01\n"
                "UNAME=x86_64\n"
                "COMSOL_BIN=/opt/comsol64/multiphysics/bin/comsol\n"
                "COMSOL_ROOT=/opt/comsol64/multiphysics\n"
                "COMSOL Multiphysics 6.4.0.429\n"
                "JAVA_BIN=/opt/temurin-21/bin/java\n"
                "LOGIN_PROPS_V64=yes\n"
                "REMOTE_WORKDIR_WRITABLE=yes\n"
                "/usr/bin/sbatch\n/usr/bin/squeue\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    rc = cli_main(
        [
            "hpc",
            "doctor",
            "--ssh-target",
            "alice@hpc",
            "--remote-workdir",
            "/scratch/alice",
            "--scheduler",
            "slurm",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    data = payload["data"]
    assert data["batch_transport"] == "ssh"
    assert data["scheduler"] == "slurm"
    assert data["probe"]["remote_comsol_root"] == "/opt/comsol64/multiphysics"
    assert data["probe"]["login_properties_v64"] is True
    assert data["probe"]["remote_workdir_writable"] is True
    assert seen_cmds[0][-2:] == ["bash", "-s"]
    script = seen_scripts[0]
    assert '[ -d "$_dir/apiplugins" ]' in script
    assert "LOGIN_PROPS_V64=" in script
    assert '"$COMSOL_BIN" -version' in script


def test_multi_solve_checkpoint_does_not_replay_prior_solves_and_dirty_save_keeps_unsolved(
    tmp_path: Path,
) -> None:
    src_mph = tmp_path / "base_solved.mph"
    _write_synthetic_comsol64_mph(src_mph)
    cfg = ComsolMcpConfig(backend="batch", workspace_dir=tmp_path, batch_workdir=tmp_path / "jobs")
    runner = _FakeBatchRunner()
    backend = BatchBackend(cfg, runner=runner)

    mid = backend.model_open(str(src_mph))["data"]["model_id"]
    assert backend.param_set(mid, {"V_app": "3 [V]"})["ok"] is True
    assert backend.geom_build(mid)["ok"] is True
    assert backend.mesh_build(mid, preset="normal")["ok"] is True
    assert backend.study_solve(mid, study_tag="std1", study_type="Stationary")["ok"] is True

    # Edit parameter again and run a second solve: checkpoint_mph must be used with only 1 std.run()
    assert backend.param_set(mid, {"V_app": "5 [V]"})["ok"] is True
    assert backend.geom_build(mid)["ok"] is True
    assert backend.mesh_build(mid, preset="normal")["ok"] is True
    assert backend.study_solve(mid, study_tag="std1", study_type="Stationary")["ok"] is True

    solve_jobs = [src for cname, src in runner.jobs if cname.startswith("SolveJob_")]
    assert len(solve_jobs) == 2
    assert solve_jobs[1].count(".run();") == 2  # mesh1.run() + std1.run() only, no prior solve replay
    assert "_solved.mph" in solve_jobs[1].splitlines()[17] or "ModelUtil.load" in solve_jobs[1]

    java_out = tmp_path / "MultiSolveClean.java"
    assert backend.model_export_java(mid, str(java_out))["ok"] is True
    java_txt = java_out.read_text(encoding="utf-8")
    assert java_txt.count("std_std1_") > 0
    assert java_txt.count(".run();") <= 3  # no duplicate std1.run()

    # Dirty save after edit without solve must NOT report solved=True
    mid2 = backend.model_open(str(src_mph))["data"]["model_id"]
    assert backend.param_set(mid2, {"V_app": "9 [V]"})["ok"] is True
    dirty_mph = tmp_path / "dirty_unsolved.mph"
    saved = backend.model_save(mid2, str(dirty_mph))
    assert saved["ok"] is True
    assert backend.get_model_tree(mid2)["solved"] is False


def test_boundary_inspect_reuses_geom_build_manifest_and_postprocess_prefetch_batches_queries(
    tmp_path: Path,
) -> None:
    from comsol_mcp.electrolyzer import analyze_electrolyzer, build_electrolyzer
    from comsol_mcp.models import ElectrolyzerSpec

    cfg = ComsolMcpConfig(backend="batch", workspace_dir=tmp_path, batch_workdir=tmp_path / "jobs")
    runner = _FakeBatchRunner()
    backend = BatchBackend(cfg, runner=runner)

    built_res = build_electrolyzer(
        backend,
        topology="scd_thermal_2d",
        spec=ElectrolyzerSpec(mesh_preset="coarse"),
    )
    assert built_res["ok"] is True, built_res
    mid = built_res["data"]["model_id"]

    # boundary_inspect after geom_build must reuse cached_geom_manifest (only 1 GeomInspect_ total)
    insp1 = backend.boundary_inspect(mid, position="x_min")
    assert insp1["ok"] is True
    geom_jobs = [c for c, _ in runner.jobs if c.startswith("GeomInspect_")]
    assert len(geom_jobs) == 1

    out_dir = tmp_path / "elec_out"
    res = analyze_electrolyzer(
        backend,
        mid,
        voltages=[1.6, 1.8],
        output_dir=str(out_dir),
        export_dashboard=True,
    )
    assert res["ok"] is True, res
    batch_posts = [c for c, _ in runner.jobs if c.startswith("BatchPost_")]
    single_evals = [c for c, _ in runner.jobs if c.startswith("EvalField_")]
    single_integs = [c for c, _ in runner.jobs if c.startswith("IntegField_")]
    assert len(batch_posts) == 1
    assert len(single_evals) == 0
    assert len(single_integs) == 0
    assert (out_dir / "electrolyzer_dashboard.png").is_file()

    # Repeated field_evaluate must hit eval_cache with 0 new jobs
    jobs_before = len(runner.jobs)
    ev = backend.field_evaluate(mid, "T", unit="K", stats_only=True)
    assert ev["ok"] is True
    assert len(runner.jobs) == jobs_before


def test_remote_client_server_prefsdir_nodefile_and_mcp_http_tokenfile(tmp_path: Path) -> None:
    from comsol_mcp.hpc import render_slurm_mcp_http_script

    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="ssh",
        java_exec_mode="client-server",
        ssh_target="alice@cluster.edu",
        remote_workdir="/scratch/alice",
        remote_portfile="/scratch/alice/srv.port",
        remote_nodefile="/scratch/alice/srv.node",
        remote_comsol_prefsdir="/scratch/alice/srv_prefs",
        comsol_host="localhost",
    )
    runner = SshBatchRunner(cfg)
    snippet = runner._execution_snippet("/scratch/alice/jobs/job1", "ProbeJob", 4)
    assert "_MCP_CS_HOST=$(tr -d '[:space:]' < /scratch/alice/srv.node)" in snippet
    assert 'COMSOL_HOST="$_MCP_CS_HOST"' in snippet
    assert "-Dcs.prefsdir=/scratch/alice/srv_prefs" in snippet

    script_http = render_slurm_mcp_http_script(partition="compute")
    assert "umask 077" in script_http
    assert "TOKENFILE=" in script_http
    assert "chmod 600" in script_http and "set -C" in script_http
    assert "-J " in script_http and "-L 8000:127.0.0.1:8000" in script_http
    assert "Auth token file (0600)" in script_http


def test_hpc_doctor_fails_when_slurm_binary_missing_and_import_enforces_remote_jail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_run_no_slurm(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=(
                "HOST=login01\n"
                "UNAME=x86_64\n"
                "COMSOL_BIN=/opt/comsol64/multiphysics/bin/comsol\n"
                "COMSOL_ROOT=/opt/comsol64/multiphysics\n"
                "REMOTE_WORKDIR_WRITABLE=yes\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run_no_slurm)
    rc = cli_main(
        ["hpc", "doctor", "--ssh-target", "alice@hpc", "--remote-workdir", "/scratch/alice", "--scheduler", "slurm"]
    )
    assert rc == 1
    rep = json.loads(capsys.readouterr().out)
    assert rep["ok"] is False
    assert "sbatch" in json.dumps(rep)

    # Remote inspect uses portable base64 | tr -d
    cfg = ComsolMcpConfig(
        backend="batch", batch_transport="ssh", ssh_target="alice@hpc", remote_workdir="/scratch/alice"
    )
    ssh_runner = SshBatchRunner(cfg)
    with patch("comsol_mcp.hpc.subprocess.run", side_effect=fake_run_no_slurm) as mock_sub:
        try:
            ssh_runner.inspect_remote_mph("/scratch/alice/a.mph")
        except Exception:
            pass
        assert "base64 | tr -d" in mock_sub.call_args.kwargs["input"]

    # Remote geom_operation(op="Import") enforces remote_workdir jail
    backend = BatchBackend(cfg, runner=ssh_runner)
    mid = backend.model_create("RemoteCad")["data"]["model_id"]
    blocked = backend.geom_operation(mid, "Import", "imp1", [], {"filename": "/etc/passwd.step"})
    assert blocked["ok"] is False

    # Truncated dmodel.xml triggers warning in mph_inspector
    trunc_mph = tmp_path / "trunc.mph"
    with zipfile.ZipFile(trunc_mph, "w") as zf:
        zf.writestr("dmodel.xml", "<Model><ModelParam>" + "x" * 200)
    with patch("comsol_mcp.mph_inspector._MAX_XML_BYTES", 64):
        insp_res = inspect_mph_file(str(trunc_mph), workspace_dir=tmp_path)
    assert insp_res["ok"] is True
    assert any("truncated" in w.lower() for w in insp_res["warnings"])


def test_remote_auto_stage_local_mph_open_and_download_mph(tmp_path: Path) -> None:
    local_mph = tmp_path / "laptop_model.mph"
    _write_synthetic_comsol64_mph(local_mph)

    class _RemoteFakeRunner(_FakeBatchRunner):
        is_remote = True

        def inspect_remote_mph(self, remote_path: str) -> dict[str, Any]:
            raise AssertionError("Should inspect local file directly before uploading.")

    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="ssh",
        ssh_target="alice@hpc",
        remote_workdir="/scratch/alice",
        workspace_dir=tmp_path,
        batch_workdir=tmp_path / "jobs",
    )
    runner = _RemoteFakeRunner()
    backend = BatchBackend(cfg, runner=runner)

    inspected = backend.inspect_file(str(local_mph))
    assert inspected["data"]["remote_staged_path"] in runner.files
    opened = backend.model_open(str(local_mph))
    assert opened["ok"] is True, opened
    assert opened["data"]["remote_staged_path"].startswith("/scratch/alice/staged/")
    assert opened["data"]["remote_staged_path"] in runner.files

    mid = opened["data"]["model_id"]
    assert not backend.model_save(mid, "local:" + str(local_mph))["ok"]
    assert not backend.model_download_mph(mid, str(local_mph))["ok"]
    dl_path = tmp_path / "downloaded_back.mph"
    dl_res = backend.model_download_mph(mid, str(dl_path))
    assert dl_res["ok"] is True, dl_res
    assert dl_path.is_file()


def test_config_toml_profile_and_hpc_init_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    toml_path = tmp_path / "hpc.toml"
    rc = cli_main(
        [
            "hpc",
            "init",
            "--ssh-target",
            "alice@cluster.edu",
            "--remote-workdir",
            "/scratch/alice/comsol",
            "--remote-setup-cmd",
            "module load comsol/6.4",
            "--scheduler",
            "slurm",
            "--slurm-partition",
            "compute",
            "--slurm-cpus-per-task",
            "8",
            "--ssh-multiplex",
            "--output",
            str(toml_path),
        ]
    )
    assert rc == 0
    out_txt = capsys.readouterr().out
    assert "codex mcp add comsol-hpc" in out_txt
    assert toml_path.is_file()

    monkeypatch.setenv("COMSOL_MCP_SLURM_PARTITION", "gpu")
    loaded = ComsolMcpConfig.from_env(config_path=toml_path)
    assert loaded.backend == "batch"
    assert loaded.batch_transport == "ssh"
    assert loaded.ssh_target == "alice@cluster.edu"
    assert loaded.remote_workdir == "/scratch/alice/comsol"
    assert loaded.slurm_cpus_per_task == 8
    assert loaded.ssh_multiplex is True
    assert loaded.slurm_partition == "gpu"  # env overrides TOML profile

def test_batch_save_requires_disk_reload_and_protects_source(tmp_path: Path) -> None:
    source = tmp_path / "base.mph"
    _write_synthetic_comsol64_mph(source)
    runner = _FakeBatchRunner()
    backend = BatchBackend(ComsolMcpConfig(backend="batch", workspace_dir=tmp_path), runner=runner)
    mid = backend.model_open(str(source))["data"]["model_id"]
    assert not backend.model_save(mid, str(source))["ok"]
    with patch.object(runner, "execute_java_job", return_value=BatchJobOutcome(
        ok=True, manifest={"ok": True, "reload_verified": False}
    )):
        target = tmp_path / "out.mph"
        target.write_bytes(b"stale")
        assert not backend.model_save(mid, str(target))["ok"]
