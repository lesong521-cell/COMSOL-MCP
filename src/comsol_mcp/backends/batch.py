"""Batch & Remote Linux HPC/Slurm COMSOL backend using pure Java API execution."""

from __future__ import annotations

import re
import shutil
import threading
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from comsol_mcp.backends.base_state import BaseModelState, normalize_auxiliary_sweep
from comsol_mcp.backends.boundaries import check_explicit, check_faces, inspect_faces
from comsol_mcp.backends.postprocess import (
    backup_existing_file,
    compute_field_stats_and_probes,
    export_field_csv,
    export_field_png,
    file_sha256,
    model_tree_fingerprint,
)
from comsol_mcp.codegen import ScriptRecorder
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.couplings import resolve_coupling
from comsol_mcp.guardrails.expressions import check_unit_hint, lint_expression
from comsol_mcp.guardrails.registry import (
    MATERIAL_PRESETS,
    STUDY_TYPES,
    get_material_preset,
    normalize_feature_properties,
    normalize_material_properties,
    normalize_physics_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.hpc import (
    BatchJobOutcome,
    BatchRunner,
    SshBatchRunner,
    create_batch_runner,
    validate_remote_path,
)
from comsol_mcp.java_codegen import render_batch_job_java, render_standalone_java
from comsol_mcp.models import SelectionRef, err_response, ok_response
from comsol_mcp.mph_inspector import inspect_mph_file
from comsol_mcp.security import CAD_IMPORT_SUFFIXES, validate_file_path, validate_tag
from comsol_mcp.spatial import classify_boundaries, classify_domains


@dataclass
class _BatchModelState(BaseModelState):
    java_ops: list[dict[str, Any]] = field(default_factory=list)
    ops_since_checkpoint: list[dict[str, Any]] = field(default_factory=list)
    source_path: str | None = None
    source_sha256: str | None = None
    checkpoint_mph: str | None = None
    solved_mph: str | None = None
    solution_datasets: list[dict[str, Any]] = field(default_factory=list)
    dirty_since_solve: bool = False
    dirty_since_save: bool = False
    last_job: dict[str, Any] | None = None
    cached_geom_manifest: dict[str, Any] | None = None
    eval_cache: dict[tuple[Any, ...], tuple[np.ndarray, np.ndarray, dict[str, Any]]] = field(
        default_factory=dict
    )
    integ_cache: dict[tuple[Any, ...], dict[str, Any]] = field(default_factory=dict)
    owned_job_dirs: list[tuple[Path, str]] = field(default_factory=list)
    remote_staged_source: bool = False
    original_open_path: str | None = None

    def invalidate_mesh(self) -> None:
        super().invalidate_mesh()
        self.eval_cache.clear()
        self.integ_cache.clear()

    def invalidate_geometry(self) -> None:
        super().invalidate_geometry()
        self.cached_geom_manifest = None


class BatchBackend:
    """COMSOL backend executing pure COMSOL 6.4 Java API jobs locally or over SSH/Slurm."""

    _JAVA_RESERVED = frozenset(
        """
        abstract assert boolean break byte case catch char class const continue default do
        double else enum extends final finally float for goto if implements import instanceof
        int interface long native new package private protected public return short static
        strictfp super switch synchronized this throw throws transient try void volatile while
        _ true false null var yield record sealed permits Model ModelUtil String
        """.split()
    )

    def __init__(
        self,
        config: ComsolMcpConfig | None = None,
        *,
        runner: BatchRunner | None = None,
    ) -> None:
        self.config = config or ComsolMcpConfig.from_env()
        self.runner: BatchRunner = runner or create_batch_runner(self.config)
        self._lock = threading.RLock()
        self._models: dict[str, _BatchModelState] = {}
        self._workdir = (
            self.config.batch_workdir
            or (self.config.workspace_dir / ".comsol_mcp_batch" if self.config.workspace_dir else None)
            or Path.cwd() / ".comsol_mcp_batch"
        )
        self._temp_dirs: list[Path] = []

    def _missing_model(self, model_id: str) -> dict[str, Any]:
        return err_response(
            f"Unknown model_id '{model_id}'.",
            next_steps=["Call model_create or model_manage(action='list') to inspect models."],
        )

    def _new_job_dir(self, prefix: str) -> tuple[Path, str]:
        job_tag = f"{prefix}_{uuid.uuid4().hex[:8]}"
        local_dir = self._workdir / job_tag
        local_dir.mkdir(parents=True, exist_ok=True)
        remote_dir: str
        if self.runner.is_remote:
            base = (self.config.remote_workdir or "/tmp/comsol_mcp_work").rstrip("/")
            remote_dir = f"{base}/jobs/{job_tag}"
        else:
            remote_dir = str(local_dir)
        return local_dir, remote_dir

    def _remote_or_local_mph(self, remote_dir: str, local_dir: Path, filename: str) -> str:
        if self.runner.is_remote:
            return f"{remote_dir}/{filename}"
        return str(local_dir / filename)

    def _active_input_mph(self, state: _BatchModelState) -> tuple[str | None, list[dict[str, Any]]]:
        """Return (loaded_from, remaining_ops) choosing the freshest checkpoint."""
        return state.checkpoint_mph, list(state.ops_since_checkpoint)

    def _record_op(self, state: _BatchModelState, op: dict[str, Any]) -> None:
        state.java_ops.append(op)
        state.ops_since_checkpoint.append(dict(op))
        state.eval_cache.clear()
        state.integ_cache.clear()

    def _cleanup_job_dir(self, local_dir: Path, remote_dir: str) -> None:
        if self.config.keep_remote_jobs:
            return
        with suppress(Exception):
            shutil.rmtree(local_dir, ignore_errors=True)
        if self.runner.is_remote:
            with suppress(Exception):
                self.runner.remove_job_dir(remote_dir)

    def _is_explicit_local_path(self, raw_path: str) -> bool:
        stripped = raw_path.strip()
        if stripped.startswith("local:"):
            return True
        if re.match(r"^[A-Za-z]:[\\/]", stripped) or stripped.startswith("\\\\"):
            return True
        if self.config.workspace_dir is not None:
            p = Path(stripped).expanduser()
            if p.is_absolute():
                try:
                    resolved = p.resolve()
                except OSError:
                    return False
                rw = (self.config.remote_workdir or "").rstrip("/")
                if rw and (stripped == rw or stripped.startswith(rw + "/")):
                    return False
                return resolved.is_relative_to(self.config.workspace_dir.expanduser().resolve())
        return False

    @staticmethod
    def _slurm_meta(outcome: BatchJobOutcome) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "elapsed_sec": round(outcome.elapsed_sec, 3),
            "job_dir": outcome.job_dir,
        }
        if outcome.slurm_job_id:
            meta["slurm_job_id"] = outcome.slurm_job_id
            meta["slurm_state"] = outcome.slurm_state
            meta["slurm_exit_code"] = outcome.slurm_exit_code
            meta["slurm_elapsed"] = outcome.slurm_elapsed
        return meta

    def _fail_outcome(self, prefix: str, outcome: BatchJobOutcome) -> dict[str, Any]:
        err_msg = str(outcome.manifest.get("error") or "COMSOL batch job failed.")
        data: dict[str, Any] = self._slurm_meta(outcome)
        if outcome.batch_log_tail:
            data["batch_log_tail"] = outcome.batch_log_tail
        if outcome.stderr:
            data["stderr_tail"] = outcome.stderr[-2000:]
        return err_response(f"{prefix}: {err_msg}", data=data)

    def _run_inspect_geom(
        self,
        state: _BatchModelState,
        *,
        inspect_range: tuple[int, int] | None = None,
    ) -> BatchJobOutcome:
        local_dir, remote_dir = self._new_job_dir("geom")
        class_name = f"GeomInspect_{uuid.uuid4().hex[:8]}"
        manifest_target = self._remote_or_local_mph(remote_dir, local_dir, "manifest.json")
        loaded_from, ops = self._active_input_mph(state)
        java_src = render_batch_job_java(
            class_name,
            mode="inspect_geom",
            model_name=state.name,
            dim=state.dim,
            component_tag=state.component_tag,
            geom_tag=state.geom_tag,
            loaded_from=loaded_from,
            ops=ops,
            manifest_path=manifest_target,
            connect_mode=self.config.java_exec_mode,
            inspect_range=inspect_range,
        )
        outcome = self.runner.execute_java_job(
            class_name=class_name,
            java_source=java_src,
            job_dir=local_dir,
            remote_job_dir=remote_dir if self.runner.is_remote else None,
        )
        if outcome.ok:
            self._cleanup_job_dir(local_dir, remote_dir)
        return outcome

    def doctor(self, check_live: bool = False) -> dict[str, Any]:
        info: dict[str, Any] = {
            "backend": "batch",
            "batch_transport": self.config.batch_transport,
            "java_exec_mode": self.config.java_exec_mode,
            "scheduler": self.config.scheduler,
            "slurm_mode": self.config.slurm_mode if self.config.scheduler == "slurm" else None,
            "cores": self.config.slurm_cpus_per_task or self.config.cores or 4,
            "ssh_target": self.config.ssh_target,
            "remote_workdir": self.config.remote_workdir,
            "workspace_dir": str(self.config.workspace_dir) if self.config.workspace_dir else None,
            "comsol_host": self.config.comsol_host,
            "comsol_port": self.config.comsol_port,
            "comsol_user_configured": bool(self.config.comsol_user),
            "comsol_password_configured": bool(self.config.comsol_password),
            "open_models": len(self._models),
            "live_connected": False,
        }
        warnings: list[str] = []
        if check_live:
            try:
                probe_res = self.runner.probe()
                info["probe"] = probe_res
                info["live_connected"] = bool(probe_res.get("ok"))
                if not probe_res.get("ok"):
                    return err_response(
                        f"Batch runner probe failed: {probe_res.get('error') or probe_res.get('stderr') or 'unavailable'}",
                        data=info,
                        warnings=warnings,
                    )
            except Exception as exc:
                return err_response(f"Batch runner probe failed: {exc}", data=info, warnings=warnings)
        return ok_response(info, warnings=warnings)

    def inspect_file(self, path: str) -> dict[str, Any]:
        """Inspect a `.mph` file on local disk or remote SSH filesystem without launching COMSOL."""
        if self.runner.is_remote:
            raw = path[6:] if path.startswith("local:") else path
            local_cand = Path(raw).expanduser()
            if path.startswith("local:") or self._is_explicit_local_path(raw) or local_cand.is_file():
                report = inspect_mph_file(raw, workspace_dir=self.config.workspace_dir)
                if report.get("ok"):
                    staged = self.model_upload_mph(raw)
                    if not staged.get("ok"):
                        return staged
                    report["data"]["remote_staged_path"] = staged["data"]["remote_path"]
                return report
            try:
                return self.runner.inspect_remote_mph(raw)
            except Exception as exc:
                return err_response(str(exc))
        return inspect_mph_file(path, workspace_dir=self.config.workspace_dir)

    def model_create(
        self,
        name: str,
        dim: int = 3,
        component_tag: str = "comp1",
        geom_tag: str = "geom1",
        axisymmetric: bool = False,
    ) -> dict[str, Any]:
        try:
            component_tag = validate_tag(component_tag, "component_tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        if axisymmetric and dim not in (1, 2):
            return err_response("axisymmetric=True is only supported for 1D or 2D geometries.")

        model_id = f"batch_{uuid.uuid4().hex[:8]}"
        recorder = ScriptRecorder(
            model_name=name,
            dim=dim,
            component_tag=component_tag,
            geom_tag=geom_tag,
            session_mode=self.config.session,
            cores=self.config.cores,
            comsol_version=self.config.comsol_version,
            axisymmetric=axisymmetric,
        )
        with self._lock:
            self._models[model_id] = _BatchModelState(
                model_id=model_id,
                name=name,
                dim=dim,
                component_tag=component_tag,
                geom_tag=geom_tag,
                recorder=recorder,
                axisymmetric=axisymmetric,
                dirty_since_save=True,
            )
        return ok_response(
            {
                "model_id": model_id,
                "name": name,
                "dim": dim,
                "component_tag": component_tag,
                "geom_tag": geom_tag,
                "backend": "batch",
                "batch_transport": self.config.batch_transport,
                "scheduler": self.config.scheduler,
            },
            next_steps=["Set parameters with param_set or add geometry via geom_add_primitive."],
        )

    def model_open(self, path: str, name: str | None = None) -> dict[str, Any]:
        remote_staged_source = False
        original_open_path: str | None = None
        if self.runner.is_remote:
            raw = path[6:] if path.startswith("local:") else path
            local_cand = Path(raw).expanduser()
            is_local = path.startswith("local:") or self._is_explicit_local_path(raw) or local_cand.is_file()
            if is_local:
                try:
                    target = validate_file_path(
                        raw,
                        workspace_dir=self.config.workspace_dir,
                        allowed_suffixes={".mph"},
                        must_exist=True,
                    )
                except (ValueError, PermissionError, FileNotFoundError) as exc:
                    return err_response(str(exc))
                report = inspect_mph_file(str(target), workspace_dir=self.config.workspace_dir)
                if not report.get("ok"):
                    return report
                base = (self.config.remote_workdir or "/tmp/comsol_mcp_work").rstrip("/")
                staged_remote = f"{base}/staged/{uuid.uuid4().hex[:8]}_{target.name}"
                try:
                    target_str = self.runner.upload_file(target, staged_remote)
                    if self.runner.file_sha256(target_str) != report["data"]["sha256"]:
                        return err_response("Staged MPH checksum mismatch.")
                except Exception as exc:
                    return err_response(f"Failed to stage local .mph to remote cluster: {exc}")
                model_stem = target.stem
                remote_staged_source = True
                original_open_path = str(target)
            else:
                try:
                    target_str = validate_remote_path(raw, self.config.remote_workdir)
                    report = self.runner.inspect_remote_mph(target_str)
                except Exception as exc:
                    return err_response(str(exc))
                model_stem = Path(target_str).stem
                original_open_path = target_str
        else:
            try:
                target = validate_file_path(
                    path,
                    workspace_dir=self.config.workspace_dir,
                    allowed_suffixes={".mph"},
                    must_exist=True,
                )
            except (ValueError, PermissionError, FileNotFoundError) as exc:
                return err_response(str(exc))
            target_str = str(target)
            report = inspect_mph_file(target_str, workspace_dir=self.config.workspace_dir)
            model_stem = target.stem
            original_open_path = target_str

        if not report.get("ok"):
            return report

        data = report["data"]
        discovered = data.get("discovered") or {}
        components = discovered.get("components") or ["comp1"]
        geometries = discovered.get("geometries") or []
        comp_tag = str(components[0]) if components else "comp1"
        geom_tag = str(geometries[0]["tag"]) if geometries else "geom1"
        dim = int(geometries[0].get("sdim") or 3) if geometries else 3

        params_map: dict[str, str] = {}
        for p in discovered.get("parameter_details") or []:
            params_map[str(p["name"])] = str(p.get("expr", ""))
        if not params_map:
            for pname in discovered.get("parameters") or []:
                params_map[str(pname)] = ""

        materials: list[dict[str, Any]] = []
        for mat in discovered.get("materials") or []:
            flat_props: dict[str, str] = {}
            for grp, gvals in (mat.get("property_groups") or {}).items():
                for k, v in gvals.items():
                    flat_props[k if grp == "def" else f"{grp}.{k}"] = str(v)
            materials.append(
                {
                    "tag": mat["tag"],
                    "label": mat.get("name", mat["tag"]),
                    "properties": flat_props,
                    "selection": mat.get("selection"),
                }
            )

        physics_map: dict[str, dict[str, Any]] = {}
        for p in discovered.get("physics_details") or []:
            physics_map[p["tag"]] = {
                "tag": p["tag"],
                "interface": p.get("type", "loaded"),
                "geom_tag": p.get("geom") or geom_tag,
                "boundaries": [
                    {
                        "tag": f["tag"],
                        "type": f.get("op", ""),
                        "dim": f.get("edim", dim),
                        "properties": f.get("params", {}),
                        "selection": f.get("selection"),
                    }
                    for f in (p.get("features") or [])
                ],
                "excitations": p.get("excitations") or [],
            }
        if not physics_map:
            for p in discovered.get("physics") or []:
                physics_map[p["tag"]] = {
                    "tag": p["tag"],
                    "interface": p.get("type", "loaded"),
                    "geom_tag": geom_tag,
                    "boundaries": [],
                }

        couplings = [
            {"tag": mp["tag"], "coupling": mp.get("type", "loaded"), "options": {}}
            for mp in (discovered.get("multiphysics") or [])
        ]

        mesh_details = discovered.get("mesh_details") or []
        if mesh_details:
            mesh_info: dict[str, Any] = {
                "built": bool(mesh_details[0].get("built")),
                "mesh_tag": mesh_details[0]["tag"],
            }
        elif discovered.get("mesh_tags"):
            mesh_info = {"built": True, "mesh_tag": discovered["mesh_tags"][0]}
        else:
            mesh_info = {"built": False}

        studies = [
            {"study_tag": st["tag"], "study_type": "loaded", "steps": st.get("steps", [])}
            for st in (discovered.get("study_details") or [])
        ]
        if not studies:
            studies = [{"study_tag": st, "study_type": "loaded"} for st in (discovered.get("study_tags") or [])]

        solutions = discovered.get("solutions") or []
        sol_bins = int((data.get("inventory") or {}).get("solution_binaries") or 0)
        solved = bool(solutions or sol_bins > 0)

        model_name = name or model_stem
        model_id = f"batch_{uuid.uuid4().hex[:8]}"
        recorder = ScriptRecorder(
            model_name=model_name,
            dim=dim,
            component_tag=comp_tag,
            geom_tag=geom_tag,
            session_mode=self.config.session,
            cores=self.config.cores,
            comsol_version=self.config.comsol_version,
            loaded_from=target_str,
        )
        state = _BatchModelState(
            model_id=model_id,
            name=model_name,
            dim=dim,
            component_tag=comp_tag,
            geom_tag=geom_tag,
            recorder=recorder,
            params=params_map,
            geom_built=bool(geometries) or bool(mesh_info.get("built")),
            materials=materials,
            physics=physics_map,
            multiphysics=couplings,
            mesh=mesh_info,
            studies=studies,
            solved=solved,
            source_path=target_str,
            source_sha256=str(data.get("sha256") or ""),
            checkpoint_mph=target_str,
            solved_mph=target_str if solved else None,
            remote_staged_source=remote_staged_source,
            original_open_path=original_open_path,
        )
        with self._lock:
            self._models[model_id] = state

        open_data: dict[str, Any] = {
            "model_id": model_id,
            "name": model_name,
            "component_tag": comp_tag,
            "geom_tag": geom_tag,
            "dim": dim,
            "mesh_built": bool(mesh_info.get("built")),
            "solved": solved,
            "opened_from": original_open_path or target_str,
            "source_sha256": state.source_sha256,
            "materials": materials,
            "physics": list(physics_map.values()),
            "multiphysics": couplings,
        }
        if remote_staged_source:
            open_data["remote_staged_path"] = target_str
        return ok_response(open_data)

    def model_save(self, model_id: str, path: str) -> dict[str, Any]:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)

        download_local_target: Path | None = None
        backup_path: Path | None = None
        if self.runner.is_remote:
            raw = path[6:] if path.startswith("local:") else path
            if path.startswith("local:") or self._is_explicit_local_path(raw):
                try:
                    download_local_target = validate_file_path(
                        raw,
                        workspace_dir=self.config.workspace_dir,
                        allowed_suffixes={".mph"},
                        must_exist=False,
                    )
                except (ValueError, PermissionError) as exc:
                    return err_response(str(exc))
                download_local_target.parent.mkdir(parents=True, exist_ok=True)
                if str(download_local_target) == state.original_open_path:
                    return err_response("Choose a new local path to preserve the source.")
                backup_path = backup_existing_file(download_local_target)
                base = (self.config.remote_workdir or "/tmp/comsol_mcp_work").rstrip("/")
                target_str = f"{base}/staged/{uuid.uuid4().hex[:8]}_{download_local_target.name}"
            else:
                try:
                    target_str = validate_remote_path(raw, self.config.remote_workdir)
                except (ValueError, PermissionError) as exc:
                    return err_response(str(exc))
                if PurePosixPath(target_str).suffix.lower() != ".mph":
                    return err_response(
                        f"Disallowed file extension for '{target_str}'. Expected '.mph'."
                    )
        else:
            try:
                target = validate_file_path(
                    path,
                    workspace_dir=self.config.workspace_dir,
                    allowed_suffixes={".mph"},
                    must_exist=False,
                )
            except (ValueError, PermissionError) as exc:
                return err_response(str(exc))
            target.parent.mkdir(parents=True, exist_ok=True)
            backup_path = backup_existing_file(target)
            target_str = str(target)

        warnings: list[str] = []
        if state.source_path and target_str == state.source_path:
            return err_response("Choose a new .mph path to preserve the opened source.")
        with self._lock:
            local_dir, remote_dir = self._new_job_dir("save")
            class_name = f"SaveModel_{uuid.uuid4().hex[:8]}"
            manifest_target = self._remote_or_local_mph(remote_dir, local_dir, "manifest.json")
            loaded_from, ops = self._active_input_mph(state)
            java_src = render_batch_job_java(
                class_name,
                mode="apply_and_save",
                model_name=state.name,
                dim=state.dim,
                component_tag=state.component_tag,
                geom_tag=state.geom_tag,
                loaded_from=loaded_from,
                ops=ops,
                manifest_path=manifest_target,
                output_mph=target_str,
                verify_reload=True,
                connect_mode=self.config.java_exec_mode,
            )
            outcome = self.runner.execute_java_job(
                class_name=class_name,
                java_source=java_src,
                job_dir=local_dir,
                remote_job_dir=remote_dir if self.runner.is_remote else None,
            )
            if not outcome.ok:
                return self._fail_outcome("Failed to save model via COMSOL batch", outcome)
            self._cleanup_job_dir(local_dir, remote_dir)
            saved_sha = self.runner.file_sha256(target_str)
            reload_verified = bool(outcome.manifest.get("reload_verified"))
            if not reload_verified or (state.solved and not state.dirty_since_solve
                                       and not outcome.manifest.get("solution_datasets")):
                return err_response("Saved MPH failed disk reload or lost its solution.")
            state.dirty_since_save = False
            state.checkpoint_mph = target_str
            state.ops_since_checkpoint.clear()
            if outcome.manifest.get("solved") and not state.dirty_since_solve:
                state.solved = True
                state.solved_mph = target_str
                state.solution_datasets = outcome.manifest.get("solution_datasets") or []
            elif state.dirty_since_solve:
                state.solved = False
                state.solved_mph = None
            job_meta = self._slurm_meta(outcome)
            state.last_job = job_meta

        save_data: dict[str, Any] = {
            "model_id": model_id,
            "saved_path": target_str,
            "sha256": saved_sha,
            "reload_verified": reload_verified,
            "backend": "batch",
            **job_meta,
        }
        if download_local_target is not None:
            try:
                self.runner.download_file(target_str, download_local_target)
            except Exception as exc:
                return err_response(f"Saved remotely at '{target_str}', but local download failed: {exc}")
            save_data["remote_saved_path"] = target_str
            save_data["saved_path"] = str(download_local_target)
            if file_sha256(download_local_target) != saved_sha:
                return err_response("Downloaded MPH checksum mismatch.")
        if state.source_path and state.source_sha256:
            current_src_sha = self.runner.file_sha256(state.source_path)
            save_data["source_path"] = state.original_open_path or state.source_path
            save_data["source_sha256"] = current_src_sha
            if current_src_sha != state.source_sha256:
                return err_response("Source MPH checksum changed during save.")
            save_data["source_unchanged"] = True
        if backup_path is not None:
            save_data["backup_path"] = str(backup_path)
        return ok_response(save_data, warnings=warnings)

    def model_upload_mph(self, local_path: str, remote_path: str | None = None) -> dict[str, Any]:
        """Upload a local `.mph` archive to the remote execution filesystem (no JVM required)."""
        try:
            src = validate_file_path(
                local_path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={".mph"},
                must_exist=True,
            )
        except (ValueError, PermissionError, FileNotFoundError) as exc:
            return err_response(str(exc))
        local_sha = file_sha256(src)
        if not self.runner.is_remote:
            return ok_response(
                {
                    "local_path": str(src),
                    "remote_path": str(src),
                    "sha256": local_sha,
                    "transport": "local",
                }
            )
        base = (self.config.remote_workdir or "/tmp/comsol_mcp_work").rstrip("/")
        if remote_path and PurePosixPath(remote_path).suffix.lower() != ".mph":
            return err_response("Upload destination must end in .mph.")
        dst = remote_path or f"{base}/staged/{uuid.uuid4().hex[:8]}_{src.name}"
        try:
            uploaded_path = self.runner.upload_file(src, dst)
            remote_sha = self.runner.file_sha256(uploaded_path)
            if remote_sha != local_sha:
                return err_response("Uploaded MPH checksum mismatch.")
        except Exception as exc:
            return err_response(f"Failed to upload .mph file: {exc}")
        return ok_response(
            {
                "local_path": str(src),
                "remote_path": uploaded_path,
                "sha256": local_sha,
                "remote_sha256": remote_sha,
                "sha256_verified": local_sha == remote_sha,
                "transport": "ssh",
            }
        )

    def model_download_mph(self, model_id: str, local_path: str) -> dict[str, Any]:
        """Ensure the model's latest checkpoint is saved remotely and download it locally."""
        try:
            dst = validate_file_path(
                local_path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={".mph"},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            needs_save = state.dirty_since_save or not (state.solved_mph or state.checkpoint_mph)
            remote_src = state.solved_mph or state.checkpoint_mph

        if str(dst) in (state.source_path, state.original_open_path):
            return err_response("Choose a new download path to preserve the source.")
        if needs_save or not remote_src:
            if self.runner.is_remote:
                base = (self.config.remote_workdir or "/tmp/comsol_mcp_work").rstrip("/")
                remote_target = f"{base}/staged/{uuid.uuid4().hex[:8]}_{dst.name}"
            else:
                remote_target = str(dst)
            saved = self.model_save(model_id, remote_target)
            if not saved.get("ok"):
                return saved
            remote_src = str(saved["data"]["saved_path"])

        dst.parent.mkdir(parents=True, exist_ok=True)
        backup_path = backup_existing_file(dst)
        try:
            if remote_src != str(dst):
                self.runner.download_file(remote_src, dst)
            if self.runner.file_sha256(remote_src) != file_sha256(dst):
                return err_response("Downloaded MPH checksum mismatch.")
        except Exception as exc:
            return err_response(f"Failed to download .mph file from '{remote_src}': {exc}")
        out: dict[str, Any] = {
            "model_id": model_id,
            "remote_path": remote_src,
            "local_path": str(dst),
            "sha256": file_sha256(dst),
            "backend": "batch",
        }
        if backup_path is not None:
            out["backup_path"] = str(backup_path)
        return ok_response(out)

    def model_export_java(self, model_id: str, path: str) -> dict[str, Any]:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            try:
                requested = Path(path).expanduser()
                name = requested.stem
                if (
                    not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*\.java", requested.name)
                    or name in self._JAVA_RESERVED
                    or re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", name, re.I)
                ):
                    return err_response("Expected a non-reserved Java class name, e.g. Bar2V.java.")
                if requested.is_symlink():
                    return err_response("Java export cannot target a symbolic link.")
                target = validate_file_path(
                    path, workspace_dir=self.config.workspace_dir, allowed_suffixes={".java"}
                )
                if target.exists() or target.name != requested.name:
                    return err_response("Java export requires a new file. Choose a different name.")
                target.parent.mkdir(parents=True, exist_ok=True)
                java_source = render_standalone_java(
                    name,
                    model_name=state.name,
                    dim=state.dim,
                    axisymmetric=state.axisymmetric,
                    component_tag=state.component_tag,
                    geom_tag=state.geom_tag,
                    loaded_from=state.source_path,
                    ops=state.java_ops,
                    connect_mode=self.config.java_exec_mode,
                    output_mph=state.solved_mph,
                    verify_reload=bool(state.solved_mph),
                )
                java_bytes = java_source.encode("utf-8")
                with target.open("xb") as fh:
                    fh.write(java_bytes)
                digest = file_sha256(target)
            except Exception as exc:
                return err_response(f"Failed to export Java source: {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "saved_path": str(target),
                "sha256": digest,
                "class_name": name,
                "format": "Java",
                "backend": "batch",
            }
        )

    def model_close(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            dirs = list(state.owned_job_dirs)
            del self._models[model_id]
        for ldir, rdir in dirs:
            self._cleanup_job_dir(ldir, rdir)
        return ok_response({"model_id": model_id, "closed": True})

    def model_list(self) -> dict[str, Any]:
        with self._lock:
            items = [m.to_summary() for m in self._models.values()]
        return ok_response({"models": items, "count": len(items)})

    def get_model_tree(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            tree = state.to_tree()
            tree["solution_datasets"] = list(state.solution_datasets)
            if state.source_path:
                tree["source_path"] = state.source_path
                tree["source_sha256"] = state.source_sha256
            return tree

    def model_inspect(self, model_id: str) -> dict[str, Any]:
        try:
            tree = self.get_model_tree(model_id)
        except KeyError:
            return self._missing_model(model_id)
        return ok_response({"tree": tree})

    def get_model_script(self, model_id: str) -> str:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return state.recorder.render()

    def get_electrolyzer_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return dict(state.electrolyzer_meta) if state.electrolyzer_meta is not None else None

    def set_electrolyzer_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.electrolyzer_meta = dict(meta)

    def get_air_cathode_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return dict(state.air_cathode_meta) if state.air_cathode_meta is not None else None

    def set_air_cathode_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.air_cathode_meta = dict(meta)

    def get_pv_module_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return dict(state.pv_module_meta) if state.pv_module_meta is not None else None

    def set_pv_module_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.pv_module_meta = dict(meta)

    def get_electrostatic_force_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return (
                dict(state.electrostatic_force_meta)
                if state.electrostatic_force_meta is not None
                else None
            )

    def set_electrostatic_force_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.electrostatic_force_meta = dict(meta)

    def get_electromagnetics_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return (
                dict(state.electromagnetics_meta)
                if state.electromagnetics_meta is not None
                else None
            )

    def set_electromagnetics_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.electromagnetics_meta = dict(meta)

    def get_lithium_plating_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return (
                dict(state.lithium_plating_meta)
                if state.lithium_plating_meta is not None
                else None
            )

    def set_lithium_plating_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.lithium_plating_meta = dict(meta)

    def get_ultrasonic_ndt_meta(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            return (
                dict(state.ultrasonic_ndt_meta)
                if state.ultrasonic_ndt_meta is not None
                else None
            )

    def set_ultrasonic_ndt_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                raise KeyError(f"Unknown model_id '{model_id}'")
            state.ultrasonic_ndt_meta = dict(meta)

    def model_export_script(self, model_id: str) -> dict[str, Any]:
        try:
            script = self.get_model_script(model_id)
        except KeyError:
            return self._missing_model(model_id)
        return ok_response({"model_id": model_id, "script": script})

    def param_set(self, model_id: str, params: dict[str, str]) -> dict[str, Any]:
        warnings: list[str] = []
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            for k, v in params.items():
                if state.params.get(k) != v:
                    state.invalidate_geometry()
                state.params[k] = v
                hint = check_unit_hint(k, v)
                if hint:
                    warnings.append(hint)
            self._record_op(state, {"op": "param_set", "params": dict(params)})
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_params(params)
            snapshot = dict(state.params)
        return ok_response({"model_id": model_id, "params": snapshot}, warnings=warnings)

    def geom_add_primitive(
        self,
        model_id: str,
        shape: str,
        tag: str,
        properties: dict[str, Any],
        geom_tag: str = "geom1",
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            entry = {
                "shape": shape,
                "tag": tag,
                "geom_tag": geom_tag,
                "properties": dict(properties),
            }
            state.primitives.append(entry)
            self._record_op(
                state,
                {
                    "op": "geom_primitive",
                    "shape": shape,
                    "tag": tag,
                    "geom_tag": geom_tag,
                    "properties": dict(properties),
                },
            )
            state.invalidate_geometry()
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_primitive(shape, tag, properties)
        return ok_response(
            {"model_id": model_id, "primitive": entry},
            next_steps=["Call geom_build after adding geometry features."],
        )

    def geom_operation(
        self,
        model_id: str,
        op: str,
        tag: str,
        inputs: list[str],
        properties: dict[str, Any] | None = None,
        geom_tag: str = "geom1",
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        props = dict(properties or {})
        if op == "Import" and not props.get("filename"):
            return err_response("Import requires a CAD filename.")
        if op == "Import" and "filename" in props:
            raw_import = str(props["filename"])
            if self.runner.is_remote:
                local_cand = Path(raw_import).expanduser()
                if local_cand.is_file():
                    try:
                        resolved_import = validate_file_path(
                            raw_import,
                            workspace_dir=self.config.workspace_dir,
                            allowed_suffixes=CAD_IMPORT_SUFFIXES,
                            must_exist=True,
                        )
                    except (ValueError, PermissionError, FileNotFoundError) as exc:
                        return err_response(str(exc))
                    base = (self.config.remote_workdir or "/tmp/comsol_mcp_work").rstrip("/")
                    staged_cad = f"{base}/staged/{uuid.uuid4().hex[:8]}_{resolved_import.name}"
                    try:
                        props["filename"] = self.runner.upload_file(resolved_import, staged_cad)
                    except Exception as exc:
                        return err_response(f"Failed to stage local CAD file: {exc}")
                else:
                    try:
                        r_import = validate_remote_path(raw_import, self.config.remote_workdir or "/tmp/comsol_mcp_work")
                    except (ValueError, PermissionError) as exc:
                        return err_response(str(exc))
                    suf = PurePosixPath(r_import).suffix.lower()
                    if suf not in CAD_IMPORT_SUFFIXES:
                        allowed_str = ", ".join(sorted(CAD_IMPORT_SUFFIXES))
                        return err_response(
                            f"Disallowed file extension '{suf or '<none>'}' for '{r_import}'. Allowed extensions: {allowed_str}."
                        )
                    if isinstance(self.runner, SshBatchRunner):
                        try:
                            self.runner.check_remote_file(r_import)
                        except (OSError, ValueError) as exc:
                            return err_response(str(exc))
                    props["filename"] = r_import
            else:
                try:
                    resolved_import = validate_file_path(
                        raw_import,
                        workspace_dir=self.config.workspace_dir,
                        allowed_suffixes=CAD_IMPORT_SUFFIXES,
                        must_exist=True,
                    )
                    props["filename"] = str(resolved_import)
                except (ValueError, PermissionError, FileNotFoundError) as exc:
                    return err_response(str(exc))

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            entry = {
                "op": op,
                "tag": tag,
                "inputs": list(inputs),
                "geom_tag": geom_tag,
                "properties": props,
            }
            state.operations.append(entry)
            self._record_op(
                state,
                {
                    "op": "geom_operation",
                    "geom_op": op,
                    "tag": tag,
                    "inputs": list(inputs),
                    "geom_tag": geom_tag,
                    "properties": props,
                },
            )
            state.invalidate_geometry()
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_geom_op(op, tag, inputs, props)
        return ok_response(
            {"model_id": model_id, "operation": entry},
            next_steps=["Call geom_build to finalize geometry."],
        )

    def geom_build(self, model_id: str, geom_tag: str = "geom1") -> dict[str, Any]:
        try:
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            state.invalidate_geometry()
            state.geom_tag = geom_tag
            outcome = self._run_inspect_geom(state)
            if not outcome.ok:
                return self._fail_outcome(f"Failed to build geometry '{geom_tag}'", outcome)

            man = outcome.manifest
            counts = man.get("entities") or {"domains": 0, "boundaries": 0, "edges": 0, "vertices": 0}
            bounds = [float(v) for v in (man.get("bounding_box") or [])]
            raw_doms = man.get("domains") or []
            raw_bnds = man.get("boundaries") or []
            domain_catalog = (
                classify_domains(bounds, raw_doms, state.dim)
                if raw_doms and state.dim in (1, 2, 3)
                else []
            )
            boundary_catalog = (
                classify_boundaries(bounds, raw_bnds, state.dim)
                if raw_bnds and state.dim in (1, 2, 3)
                else []
            )
            sel_counts = man.get("selections") or {}
            for stag, s_entry in state.selections.items():
                if stag in sel_counts:
                    s_entry["matched_entities"] = list(sel_counts[stag])

            state.geom_built = True
            state.bounds = bounds
            state.domain_catalog = domain_catalog
            state.boundary_catalog = boundary_catalog
            state.cached_geom_manifest = dict(man)
            self._record_op(state, {"op": "geom_build", "geom_tag": geom_tag})
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_geom_build()

        return ok_response(
            {
                "model_id": model_id,
                "geom_tag": geom_tag,
                "built": True,
                "entities": counts,
                "bounding_box": bounds,
                "domains": domain_catalog,
                "domain_catalog_truncated": int(counts.get("domains", 0)) > 64,
                "boundaries": boundary_catalog,
                "boundary_catalog_truncated": int(counts.get("boundaries", 0)) > 64,
                **self._slurm_meta(outcome),
            },
            next_steps=["Define materials and physics interfaces."],
        )

    def selection_create(
        self,
        model_id: str,
        tag: str,
        kind: str,
        entity_dim: int,
        params: dict[str, Any],
        inspection_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
        except ValueError as exc:
            return err_response(str(exc))

        norm_kind, w1 = normalize_selection_kind(kind)
        norm_params, w2 = normalize_selection_params(norm_kind, entity_dim, params)
        matched_entities: list[int] | None = None
        extra_warnings: list[str] = []

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            try:
                check_explicit(state, entity_dim, norm_params, inspection_id)
            except Exception as exc:
                return err_response(str(exc), warnings=[*w1, *w2])

            op_entry = {
                "op": "selection_create",
                "tag": tag,
                "kind": norm_kind,
                "entity_dim": entity_dim,
                "params": dict(norm_params),
            }
            self._record_op(state, op_entry)
            if state.geom_built:
                outcome = self._run_inspect_geom(state)
                if not outcome.ok:
                    state.java_ops.pop()
                    state.ops_since_checkpoint.pop()
                    return self._fail_outcome(
                        f"Failed to create selection '{tag}' ({norm_kind})", outcome
                    )
                matched = (outcome.manifest.get("selections") or {}).get(tag)
                if matched is not None:
                    matched_entities = [int(x) for x in matched]

            entry = {
                "tag": tag,
                "kind": norm_kind,
                "entity_dim": entity_dim,
                "params": norm_params,
                "matched_entities": matched_entities,
            }
            state.selections[tag] = entry
            state.solved = False
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_selection(tag, norm_kind, norm_params)

        if matched_entities is not None and len(matched_entities) == 0:
            extra_warnings.append(
                f"Selection '{tag}' matched 0 entities; verify coordinates and units."
            )
        return ok_response(
            {"model_id": model_id, "selection": entry},
            warnings=[*w1, *w2, *extra_warnings],
        )

    def material_define(
        self,
        model_id: str,
        tag: str,
        label: str,
        properties: dict[str, Any],
        preset: str | None = None,
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        entity_dim: int | None = None,
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        merged: dict[str, Any] = {}
        if preset:
            preset_vals = get_material_preset(preset)
            if preset_vals is None:
                return err_response(
                    f"Unknown material preset '{preset}'.",
                    data={"available_presets": sorted(MATERIAL_PRESETS.keys())},
                )
            merged.update(preset_vals)
        merged.update(properties)
        if not merged:
            return err_response("Material properties cannot be empty without a preset.")

        _, _, mat_warnings = normalize_material_properties(merged)
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            entry: dict[str, Any] = {
                "tag": tag,
                "label": label,
                "properties": merged,
                "selection": selection.model_dump(),
            }
            if entity_dim is not None:
                entry["entity_dim"] = int(entity_dim)
            state.materials = [m for m in state.materials if m.get("tag") != tag]
            state.materials.append(entry)
            op: dict[str, Any] = {
                "op": "material_define",
                "tag": tag,
                "label": label,
                "properties": dict(merged),
                "selection_mode": selection.mode,
                "selection_name": selection.name,
                "entities": selection.entities,
            }
            if entity_dim is not None:
                op["entity_dim"] = int(entity_dim)
            self._record_op(state, op)
            state.solved = False
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_material(
                tag,
                label,
                merged,
                selection.mode,
                selection.name,
                selection.entities,
                entity_dim=entity_dim,
            )
        return ok_response({"model_id": model_id, "material": entry}, warnings=mat_warnings)

    def physics_add(
        self,
        model_id: str,
        tag: str,
        interface: str,
        geom_tag: str = "geom1",
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        properties: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        resolved, warnings, errors = validate_physics_tag(
            interface, session_mode="client-server", comsol_version=self.config.comsol_version
        )
        if errors:
            return err_response(errors, warnings=warnings)
        props, phys_warnings = normalize_physics_properties(resolved, properties)
        warnings.extend(phys_warnings)

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            entry: dict[str, Any] = {
                "tag": tag,
                "interface": resolved,
                "geom_tag": geom_tag,
                "default_features": [],
                "properties": props,
                "boundaries": [],
            }
            if selection_mode != "all" or selection_name is not None or entities is not None:
                entry["selection"] = selection.model_dump()
            state.physics[tag] = entry
            self._record_op(
                state,
                {
                    "op": "physics_add",
                    "tag": tag,
                    "interface": resolved,
                    "geom_tag": geom_tag,
                    "selection_mode": selection.mode,
                    "selection_name": selection.name,
                    "entities": selection.entities,
                    "properties": props,
                },
            )
            state.solved = False
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_physics(
                tag,
                resolved,
                geom_tag,
                selection_mode=selection.mode,
                selection_name=selection.name,
                entities=selection.entities,
                properties=props,
            )
        return ok_response(
            {"model_id": model_id, "physics": entry},
            warnings=warnings,
            next_steps=[f"Add boundary conditions to '{tag}' with boundary_add."],
        )

    def boundary_inspect(
        self,
        model_id: str,
        offset: int = 0,
        limit: int = 64,
        position: str | None = None,
        expected_count: int | None = None,
        expected_measure: float | None = None,
        allow_subset: bool = False,
    ) -> dict[str, Any]:
        try:
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.geom_built:
                    return err_response("Call geom_build before boundary_inspect.")
                cached = state.cached_geom_manifest
                cached_total = int((cached.get("entities") or {}).get("boundaries", 0)) if cached else 0
                cached_bnds = (cached.get("boundaries") or []) if cached else []
                if cached is not None and cached_total > 0 and len(cached_bnds) == cached_total:
                    man = cached
                    total = cached_total
                else:
                    outcome = self._run_inspect_geom(state, inspect_range=(offset, offset + limit))
                    if not outcome.ok:
                        return self._fail_outcome("Failed to inspect boundaries", outcome)
                    man = outcome.manifest
                    total = int((man.get("entities") or {}).get("boundaries", 0))
                bounds = [float(v) for v in (man.get("bounding_box") or state.bounds)]

                def _fetch(start: int, stop: int) -> list[dict[str, Any]]:
                    all_bnds = man.get("boundaries") or []
                    if len(all_bnds) == total and 0 <= start <= stop <= total:
                        raw_bnds = all_bnds[start:stop]
                    elif start == offset and stop <= offset + limit and all_bnds:
                        raw_bnds = all_bnds
                    else:
                        sub = self._run_inspect_geom(state, inspect_range=(start, stop))
                        if not sub.ok:
                            raise RuntimeError(sub.manifest.get("error") or "Boundary range failed.")
                        raw_bnds = sub.manifest.get("boundaries") or []
                    return classify_boundaries(bounds, raw_bnds, state.dim)

                return inspect_faces(
                    state,
                    total,
                    _fetch,
                    offset,
                    limit,
                    position,
                    expected_count,
                    expected_measure,
                    allow_subset=allow_subset,
                )
        except Exception as exc:
            return err_response(f"Failed to inspect boundaries: {exc}")

    def boundary_add(
        self,
        model_id: str,
        physics_tag: str,
        feature_tag: str,
        feature_type: str,
        dim: int,
        properties: dict[str, Any],
        selection_mode: str | None = None,
        selection_name: str | None = None,
        entities: list[int] | None = None,
        inspection_id: str | None = None,
        parent_feature: str | None = None,
        mode: str = "upsert",
    ) -> dict[str, Any]:
        try:
            physics_tag = validate_tag(physics_tag, "physics_tag")
            feature_tag = validate_tag(feature_tag, "feature_tag")
            if parent_feature:
                for seg in parent_feature.split("/"):
                    validate_tag(seg, "parent_feature")
            no_sel_given = selection_mode is None and selection_name is None and entities is None
            if no_sel_given and (parent_feature is not None or mode == "update"):
                selection: SelectionRef | None = None
            else:
                selection = SelectionRef.from_parts(selection_mode or "all", selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        if mode not in {"upsert", "create", "update"}:
            return err_response(f"Unsupported mode '{mode}'. Use 'upsert', 'create', or 'update'.")

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            phys_entry = state.physics.get(physics_tag)
            if phys_entry is None:
                return err_response(f"Unknown physics_tag '{physics_tag}'.")

            if selection is not None and not parent_feature:
                try:
                    check_faces(state, phys_entry["geom_tag"], dim, selection, inspection_id)
                except Exception as exc:
                    return err_response(str(exc))

            warnings: list[str] = []
            resolved_type = feature_type.strip()
            if resolved_type:
                resolved_type, w_tag = validate_boundary_tag(
                    phys_entry["interface"], resolved_type, dim=dim
                )
                warnings.extend(w_tag)
            else:
                resolved_type = feature_tag

            norm_props, w_props = normalize_feature_properties(
                phys_entry["interface"], resolved_type, properties
            )
            warnings.extend(w_props)
            for val in norm_props.values():
                warnings.extend(lint_expression(str(val)))

            sel_dump = selection.model_dump() if selection is not None else None
            bc: dict[str, Any] = {
                "tag": feature_tag,
                "type": resolved_type,
                "dim": dim,
                "parent_feature": parent_feature,
                "mode": mode,
                "properties": dict(norm_props),
                "selection": sel_dump,
            }
            replaced = False
            for idx, old in enumerate(phys_entry["boundaries"]):
                if old.get("tag") == feature_tag and old.get("parent_feature") == parent_feature:
                    bc["properties"] = {**old.get("properties", {}), **norm_props}
                    if bc["selection"] is None:
                        bc["selection"] = old.get("selection")
                    phys_entry["boundaries"][idx] = bc
                    replaced = True
                    break
            if not replaced:
                phys_entry["boundaries"].append(bc)

            self._record_op(
                state,
                {
                    "op": "boundary_add",
                    "physics_tag": physics_tag,
                    "feature_tag": feature_tag,
                    "feature_type": resolved_type,
                    "dim": dim,
                    "properties": dict(norm_props),
                    "selection_mode": selection.mode if selection is not None else None,
                    "selection_name": selection.name if selection is not None else None,
                    "entities": selection.entities if selection is not None else None,
                    "parent_feature": parent_feature,
                    "mode": mode,
                },
            )
            state.solved = False
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_boundary(
                physics_tag,
                feature_tag,
                resolved_type,
                dim,
                norm_props,
                selection.mode if selection is not None else None,
                selection.name if selection is not None else None,
                selection.entities if selection is not None else None,
                parent_feature=parent_feature,
                mode=mode,
            )
        return ok_response({"model_id": model_id, "boundary": bc}, warnings=warnings)

    def multiphysics_add(
        self,
        model_id: str,
        tag: str,
        coupling: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
        except ValueError as exc:
            return err_response(str(exc))

        opts = dict(options or {})
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)

            if coupling == "ThermalExpansion":
                solid_tag = str(opts.get("solid_tag", "solid"))
                if solid_tag not in state.physics:
                    return err_response(
                        f"ThermalExpansion requires SolidMechanics interface '{solid_tag}' first."
                    )
                tref = str(opts.get("Tref", "293.15 [K]"))
                temp_expr = str(opts.get("temp_expr", "T"))
                alpha = opts.get("alpha")
                entry: dict[str, Any] = {
                    "tag": tag,
                    "coupling": "ThermalExpansion",
                    "options": {"solid_tag": solid_tag, "Tref": tref, "temp_expr": temp_expr},
                }
                if alpha is not None:
                    entry["options"]["alpha"] = str(alpha)
                state.multiphysics.append(entry)
                self._record_op(
                    state,
                    {
                        "op": "multiphysics_add",
                        "tag": tag,
                        "coupling": "ThermalExpansion",
                        "solid_tag": solid_tag,
                        "tref": tref,
                        "temp_expr": temp_expr,
                        "alpha": str(alpha) if alpha is not None else None,
                    },
                )
                state.recorder.record_thermal_expansion(
                    solid_tag=solid_tag,
                    tag=tag,
                    dim=state.dim,
                    tref=tref,
                    temp_expr=temp_expr,
                    alpha=str(alpha) if alpha is not None else None,
                )
            else:
                try:
                    recipe_name, java_type, properties, mp_warnings = resolve_coupling(
                        state.physics, coupling, opts, state.geom_tag
                    )
                except ValueError as exc:
                    return err_response(str(exc))
                if recipe_name in {
                    "DeformingDomain",
                    "MovingMeshSymmetry",
                    "MovingMeshFixed",
                    "DeformingDomainDeformedGeometry",
                    "PrescribedNormalMeshVelocity",
                    "PrescribedNormalMeshDisplacement",
                }:
                    sel_ents = properties.get("entities")
                    sel_name = properties.get("selection_name")
                    sel_mode = "entities" if sel_ents else ("named" if sel_name else "all")
                    cf_props = {
                        k: v
                        for k, v in properties.items()
                        if k not in {"entities", "selection_name", "selection_mode"}
                    }
                    cf_entry: dict[str, Any] = {
                        "tag": tag,
                        "coupling": recipe_name,
                        "type": java_type,
                        "selection_mode": sel_mode,
                        "entities": sel_ents,
                        "selected_entities": len(sel_ents) if sel_ents else None,
                        "properties": cf_props,
                    }
                    state.common_features.append(cf_entry)
                    self._record_op(
                        state,
                        {
                            "op": "common_feature",
                            "tag": tag,
                            "java_type": java_type,
                            "selection_mode": sel_mode,
                            "selection_name": sel_name,
                            "entities": sel_ents,
                            "properties": cf_props,
                        },
                    )
                    state.recorder.record_common_feature(
                        tag,
                        java_type,
                        selection_mode=sel_mode,
                        selection_name=sel_name,
                        entities=sel_ents,
                        properties=cf_props,
                    )
                    state.solved = False
                    state.dirty_since_solve = True
                    state.dirty_since_save = True
                    return ok_response(
                        {"model_id": model_id, "common_feature": cf_entry},
                        warnings=mp_warnings,
                    )
                if recipe_name in {"AbsorbingLayer", "PML", "VectorBase"}:
                    if any(cs["tag"] == tag for cs in state.coord_systems):
                        return err_response(f"Duplicate coordinate system tag '{tag}'.")
                    sel_ents = properties.get("entities")
                    sel_name = properties.get("selection_name")
                    sel_mode = "entities" if sel_ents else ("named" if sel_name else "all")
                    cs_props = {
                        k: v
                        for k, v in properties.items()
                        if k not in {"entities", "selection_name", "selection_mode"}
                    }
                    cs_entry: dict[str, Any] = {
                        "tag": tag,
                        "coupling": recipe_name,
                        "type": java_type,
                        "selection_mode": sel_mode,
                        "entities": sel_ents,
                        "selected_entities": len(sel_ents) if sel_ents else None,
                        "properties": cs_props,
                    }
                    state.coord_systems.append(cs_entry)
                    self._record_op(
                        state,
                        {
                            "op": "coord_system",
                            "tag": tag,
                            "java_type": java_type,
                            "selection_mode": sel_mode,
                            "selection_name": sel_name,
                            "entities": sel_ents,
                            "properties": cs_props,
                        },
                    )
                    state.recorder.record_coord_system(
                        tag,
                        java_type,
                        selection_mode=sel_mode,
                        selection_name=sel_name,
                        entities=sel_ents,
                        properties=cs_props,
                    )
                    state.solved = False
                    state.dirty_since_solve = True
                    state.dirty_since_save = True
                    return ok_response(
                        {"model_id": model_id, "coord_system": cs_entry},
                        warnings=mp_warnings,
                    )
                if recipe_name == "ComponentCoupling":
                    kind = str(properties["kind"])
                    edim = int(properties["entity_dim"])
                    sel_ents = properties.get("entities")
                    sel_mode = "entities" if sel_ents else "all"
                    cp_entry: dict[str, Any] = {
                        "tag": tag,
                        "kind": kind,
                        "entity_dim": edim,
                        "selection_mode": sel_mode,
                        "entities": sel_ents,
                    }
                    state.component_couplings.append(cp_entry)
                    self._record_op(
                        state,
                        {
                            "op": "component_coupling",
                            "tag": tag,
                            "kind": kind,
                            "entity_dim": edim,
                            "selection_mode": sel_mode,
                            "entities": sel_ents,
                        },
                    )
                    state.recorder.record_component_coupling(
                        tag,
                        kind,
                        entity_dim=edim,
                        selection_mode=sel_mode,
                        entities=sel_ents,
                    )
                    state.solved = False
                    state.dirty_since_solve = True
                    state.dirty_since_save = True
                    return ok_response(
                        {"model_id": model_id, "component_coupling": cp_entry},
                        warnings=mp_warnings,
                    )
                helper_keys = {
                    "deforming_domains",
                    "mesh_symmetry_boundaries",
                    "mesh_fixed_boundaries",
                    "non_deforming_boundaries",
                    "smoothing_type",
                    "entities",
                }
                java_props = {k: v for k, v in properties.items() if k not in helper_keys}
                mp_entities = properties.get("entities")
                if recipe_name == "DeformingElectrodeSurface":
                    deforming_domains = properties.get("deforming_domains")
                    non_deform_bnds = properties.get("non_deforming_boundaries")
                    smoothing_type = properties.get("smoothing_type")
                    if deforming_domains:
                        cf_props = {"smoothingType": str(smoothing_type)} if smoothing_type else {}
                        state.common_features.append(
                            {
                                "tag": "free_dg1",
                                "coupling": "DeformingDomainDeformedGeometry",
                                "type": "DeformingDomainDeformedGeometry",
                                "entities": list(deforming_domains),
                                "selected_entities": len(deforming_domains),
                                "properties": cf_props,
                            }
                        )
                        self._record_op(
                            state,
                            {
                                "op": "common_feature",
                                "tag": "free_dg1",
                                "java_type": "DeformingDomainDeformedGeometry",
                                "selection_mode": "entities",
                                "entities": list(deforming_domains),
                                "properties": cf_props,
                            },
                        )
                        state.recorder.record_common_feature(
                            "free_dg1",
                            "DeformingDomainDeformedGeometry",
                            selection_mode="entities",
                            entities=list(deforming_domains),
                            properties=cf_props,
                        )
                    if non_deform_bnds:
                        state.multiphysics.append(
                            {
                                "tag": "ndbdg1",
                                "coupling": "NonDeformingBoundary",
                                "java_type": "NonDeformingBoundaryDeformedGeometry",
                                "options": {"Echem_physics": java_props.get("Echem_physics")},
                                "active": True,
                                "selected_entities": len(non_deform_bnds),
                            }
                        )
                        self._record_op(
                            state,
                            {
                                "op": "multiphysics_add",
                                "tag": "ndbdg1",
                                "coupling": "NonDeformingBoundary",
                                "java_type": "NonDeformingBoundaryDeformedGeometry",
                                "properties": {"Echem_physics": java_props.get("Echem_physics"), "BoundaryCondition": "ZeroNormalDisplacement"},
                                "entities": list(non_deform_bnds),
                            },
                        )
                        state.recorder.record_coupling(
                            "ndbdg1",
                            "NonDeformingBoundaryDeformedGeometry",
                            {"Echem_physics": java_props.get("Echem_physics"), "BoundaryCondition": "ZeroNormalDisplacement"},
                            entities=list(non_deform_bnds),
                        )
                if recipe_name == "ElectromechanicalForces":
                    deforming_domains = properties.get("deforming_domains")
                    mesh_sym_bnds = properties.get("mesh_symmetry_boundaries")
                    mesh_fix_bnds = properties.get("mesh_fixed_boundaries")
                    smoothing_type = properties.get("smoothing_type")
                    if deforming_domains:
                        cf_props = {"smoothingType": str(smoothing_type)} if smoothing_type else {}
                        state.common_features.append(
                            {
                                "tag": "free1",
                                "coupling": "DeformingDomain",
                                "type": "DeformingDomain",
                                "entities": list(deforming_domains),
                                "selected_entities": len(deforming_domains),
                                "properties": cf_props,
                            }
                        )
                        self._record_op(
                            state,
                            {
                                "op": "common_feature",
                                "tag": "free1",
                                "java_type": "DeformingDomain",
                                "selection_mode": "entities",
                                "entities": list(deforming_domains),
                                "properties": cf_props,
                            },
                        )
                        state.recorder.record_common_feature(
                            "free1",
                            "DeformingDomain",
                            selection_mode="entities",
                            entities=list(deforming_domains),
                            properties=cf_props,
                        )
                    if mesh_sym_bnds:
                        state.common_features.append(
                            {
                                "tag": "sym_mm1",
                                "coupling": "MovingMeshSymmetry",
                                "type": "Symmetry",
                                "entities": list(mesh_sym_bnds),
                                "selected_entities": len(mesh_sym_bnds),
                            }
                        )
                        self._record_op(
                            state,
                            {
                                "op": "common_feature",
                                "tag": "sym_mm1",
                                "java_type": "Symmetry",
                                "selection_mode": "entities",
                                "entities": list(mesh_sym_bnds),
                                "properties": {},
                            },
                        )
                        state.recorder.record_common_feature(
                            "sym_mm1",
                            "Symmetry",
                            selection_mode="entities",
                            entities=list(mesh_sym_bnds),
                        )
                    if mesh_fix_bnds:
                        state.common_features.append(
                            {
                                "tag": "fix_mm1",
                                "coupling": "MovingMeshFixed",
                                "type": "FixedBoundary",
                                "entities": list(mesh_fix_bnds),
                                "selected_entities": len(mesh_fix_bnds),
                            }
                        )
                        self._record_op(
                            state,
                            {
                                "op": "common_feature",
                                "tag": "fix_mm1",
                                "java_type": "FixedBoundary",
                                "selection_mode": "entities",
                                "entities": list(mesh_fix_bnds),
                                "properties": {},
                            },
                        )
                        state.recorder.record_common_feature(
                            "fix_mm1",
                            "FixedBoundary",
                            selection_mode="entities",
                            entities=list(mesh_fix_bnds),
                        )
                entry = {
                    "tag": tag,
                    "coupling": recipe_name,
                    "options": dict(properties),
                }
                state.multiphysics.append(entry)
                self._record_op(
                    state,
                    {
                        "op": "multiphysics_add",
                        "tag": tag,
                        "coupling": recipe_name,
                        "java_type": java_type,
                        "properties": java_props,
                        "entities": mp_entities,
                    },
                )
                state.recorder.record_coupling(
                    tag,
                    java_type,
                    java_props,
                    entities=mp_entities,
                    selection_all=(
                        not mp_entities
                        and recipe_name
                        in {
                            "AcousticStructureBoundaryTimeExplicit",
                            "AcousticStructureBoundary",
                        }
                    ),
                )

            state.solved = False
            state.dirty_since_solve = True
            state.dirty_since_save = True
        return ok_response(
            {"model_id": model_id, "multiphysics": entry},
            warnings=mp_warnings if coupling != "ThermalExpansion" else None,
        )

    def mesh_build(
        self,
        model_id: str,
        mesh_tag: str = "mesh1",
        preset: str | None = None,
        hmax: str | None = None,
        hmin: str | None = None,
        local_refinements: list[dict[str, Any]] | None = None,
        method: str = "free",
        source_faces: list[int] | None = None,
        sweep_layers: int | None = None,
    ) -> dict[str, Any]:
        try:
            mesh_tag = validate_tag(mesh_tag, "mesh_tag")
        except ValueError as exc:
            return err_response(str(exc))

        norm_method = method.strip().lower()
        if norm_method not in {"free", "swept", "mapped"}:
            return err_response(
                f"Unsupported mesh method '{method}'. Use 'free', 'swept', or 'mapped'."
            )
        if sweep_layers is not None and (type(sweep_layers) is not int or sweep_layers < 1):
            return err_response("sweep_layers must be a positive integer.")

        preset_map = {"coarse": 7, "normal": 5, "fine": 4, "finer": 3}
        preset_hauto = preset_map.get(preset.lower()) if preset else None

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            if not state.geom_built:
                return err_response("Geometry has not been built yet (call geom_build first).")
            if norm_method == "swept" and state.dim != 3:
                return err_response("method='swept' is only supported for 3D geometries.")
            if norm_method == "mapped" and state.dim != 2:
                return err_response("method='mapped' is only supported for 2D geometries.")

            resolved_sources = [int(x) for x in source_faces] if source_faces else None
            if norm_method == "swept" and not resolved_sources:
                auto_zmax = [
                    int(b["id"])
                    for b in state.boundary_catalog
                    if "z_max" in b.get("labels", [])
                ]
                if auto_zmax:
                    resolved_sources = auto_zmax

            if norm_method == "swept":
                el_type = "Sweep"
            elif norm_method == "mapped":
                el_type = "Map"
            else:
                el_type = {1: "Edge", 2: "FreeTri", 3: "FreeTet"}.get(state.dim, "FreeTet")
            mesh_info: dict[str, Any] = {
                "built": True,
                "mesh_tag": mesh_tag,
                "method": norm_method,
                "preset": preset,
                "hmax": hmax,
                "hmin": hmin,
                "element_type": el_type,
                "source_faces": resolved_sources,
                "sweep_layers": sweep_layers,
            }
            state.mesh = mesh_info
            self._record_op(
                state,
                {
                    "op": "mesh_build",
                    "mesh_tag": mesh_tag,
                    "method": norm_method,
                    "preset_hauto": preset_hauto,
                    "hmax": hmax,
                    "hmin": hmin,
                    "element_type": el_type,
                    "source_faces": resolved_sources,
                    "sweep_layers": sweep_layers,
                    "local_refinements": list(local_refinements or []),
                },
            )
            state.solved = False
            state.dirty_since_solve = True
            state.dirty_since_save = True
            state.recorder.record_mesh(
                mesh_tag,
                hmax=hmax,
                hmin=hmin,
                preset_hauto=preset_hauto,
                element_type=el_type,
                local_refinements=local_refinements,
                method=norm_method,
                source_faces=resolved_sources,
                sweep_layers=sweep_layers,
            )
        return ok_response(
            {"model_id": model_id, "mesh": mesh_info},
            next_steps=["Call model_preflight_check, then study_solve."],
        )

    def study_solve(
        self,
        model_id: str,
        study_tag: str = "std1",
        study_type: str = "Stationary",
        step_params: dict[str, Any] | None = None,
        steps: list[dict[str, Any]] | None = None,
        auxiliary_sweep: dict[str, Any] | None = None,
        geometric_nonlinearity: bool | None = None,
    ) -> dict[str, Any]:
        try:
            study_tag = validate_tag(study_tag, "study_tag")
        except ValueError as exc:
            return err_response(str(exc))

        effective_step_params = dict(step_params or {})
        if (
            geometric_nonlinearity is not None
            and study_type in {"Stationary", "Transient"}
            and "geometricNonlinearity" not in effective_step_params
        ):
            effective_step_params["geometricNonlinearity"] = bool(geometric_nonlinearity)

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            if not state.geom_built:
                return err_response("Cannot solve before geom_build.")
            if not state.mesh.get("built"):
                return err_response("Cannot solve before mesh_build.")

            norm_top_sweep: dict[str, Any] | None = None
            raw_steps: list[dict[str, Any]] | None = None
            try:
                if not steps:
                    if study_type not in STUDY_TYPES:
                        return err_response(f"Unsupported study_type '{study_type}'.")
                    if auxiliary_sweep is not None:
                        norm_top_sweep = normalize_auxiliary_sweep(
                            study_type, auxiliary_sweep, state.params.keys()
                        )
                else:
                    raw_steps = []
                    for idx, raw_step in enumerate(steps, start=1):
                        stype = str(raw_step.get("type", "Stationary"))
                        if stype not in STUDY_TYPES:
                            return err_response(f"Unsupported step study_type '{stype}'.")
                        stag = validate_tag(str(raw_step.get("tag") or f"step{idx}"), "step_tag")
                        sparams = dict(raw_step.get("params") or {})
                        if (
                            geometric_nonlinearity is not None
                            and stype in {"Stationary", "Transient"}
                            and "geometricNonlinearity" not in sparams
                        ):
                            sparams["geometricNonlinearity"] = bool(geometric_nonlinearity)
                        clean_step: dict[str, Any] = {
                            "tag": stag,
                            "type": stype,
                            "params": sparams,
                        }
                        if raw_step.get("auxiliary_sweep") is not None:
                            clean_step["auxiliary_sweep"] = normalize_auxiliary_sweep(
                                stype, raw_step["auxiliary_sweep"], state.params.keys()
                            )
                        raw_steps.append(clean_step)
                    if auxiliary_sweep is not None:
                        stat_indices = [
                            i for i, s in enumerate(raw_steps) if s["type"] == "Stationary"
                        ]
                        if not stat_indices:
                            return err_response(
                                "auxiliary_sweep requires at least one Stationary step in `steps`."
                            )
                        norm_top_sweep = normalize_auxiliary_sweep(
                            "Stationary", auxiliary_sweep, state.params.keys()
                        )
            except ValueError as exc:
                return err_response(str(exc))

            solve_op: dict[str, Any] = {
                "op": "study_solve",
                "study_tag": study_tag,
                "study_type": study_type,
                "step_params": dict(effective_step_params),
                "steps": raw_steps,
                "auxiliary_sweep": norm_top_sweep,
            }
            loaded_from, ops = self._active_input_mph(state)
            all_ops = [*ops, solve_op]

            local_dir, remote_dir = self._new_job_dir("solve")
            class_name = f"SolveJob_{uuid.uuid4().hex[:8]}"
            manifest_target = self._remote_or_local_mph(remote_dir, local_dir, "manifest.json")
            out_mph = self._remote_or_local_mph(remote_dir, local_dir, f"{model_id}_solved.mph")
            java_src = render_batch_job_java(
                class_name,
                mode="solve",
                model_name=state.name,
                dim=state.dim,
                component_tag=state.component_tag,
                geom_tag=state.geom_tag,
                loaded_from=loaded_from,
                ops=all_ops,
                manifest_path=manifest_target,
                output_mph=out_mph,
                verify_reload=True,
                connect_mode=self.config.java_exec_mode,
            )
            outcome = self.runner.execute_java_job(
                class_name=class_name,
                java_source=java_src,
                job_dir=local_dir,
                remote_job_dir=remote_dir if self.runner.is_remote else None,
            )
            if not outcome.ok:
                return self._fail_outcome(f"COMSOL batch study_solve failed for '{study_tag}'", outcome)

            man = outcome.manifest
            datasets = man.get("solution_datasets") or []
            if state.source_path and state.source_sha256:
                if self.runner.file_sha256(state.source_path) != state.source_sha256:
                    return err_response("Source MPH checksum changed during solve.")
            if not man.get("reload_verified") or not datasets:
                return err_response(
                    f"COMSOL batch study '{study_tag}' produced no non-empty solution datasets after reload.",
                    data=self._slurm_meta(outcome),
                )

            entry: dict[str, Any] = {
                "study_tag": study_tag,
                "study_type": raw_steps[-1]["type"] if raw_steps else study_type,
                "step_params": dict(raw_steps[-1]["params"] if raw_steps else effective_step_params),
            }
            if raw_steps:
                entry["steps"] = raw_steps
            if norm_top_sweep is not None:
                entry["auxiliary_sweep"] = norm_top_sweep
            state.studies.append(entry)
            state.java_ops = [
                op_item
                for op_item in state.java_ops
                if not (op_item.get("op") == "study_solve" and op_item.get("study_tag") == study_tag)
            ]
            state.java_ops.append(solve_op)
            prev_dirs = list(state.owned_job_dirs)
            state.owned_job_dirs = [(local_dir, remote_dir)]
            state.solved = True
            state.dirty_since_solve = False
            state.dirty_since_save = False
            state.checkpoint_mph = out_mph
            state.solved_mph = out_mph
            state.ops_since_checkpoint.clear()
            state.eval_cache.clear()
            state.integ_cache.clear()
            state.solution_datasets = datasets
            state.mesh["num_elements"] = int(man.get("mesh_elements") or 0)
            state.last_job = self._slurm_meta(outcome)
            state.recorder.record_study_solve(
                study_tag,
                study_type,
                effective_step_params,
                steps=raw_steps,
                auxiliary_sweep=norm_top_sweep,
            )
            for old_l, old_r in prev_dirs:
                self._cleanup_job_dir(old_l, old_r)

            resp: dict[str, Any] = {
                "model_id": model_id,
                "study_tag": study_tag,
                "study_type": entry["study_type"],
                "solved": True,
                "reload_verified": bool(man.get("reload_verified")),
                "solved_mph": out_mph,
                "solution_datasets": datasets,
                "backend": "batch",
                **state.last_job,
            }
            if raw_steps:
                resp["steps"] = raw_steps
            if norm_top_sweep is not None:
                resp["auxiliary_sweep"] = norm_top_sweep
                resp["num_solutions"] = len(norm_top_sweep["values"])
            return ok_response(
                resp,
                next_steps=["Inspect fields via field_evaluate or export via result_export."],
            )

    @staticmethod
    def _eval_cache_key(
        expr: str,
        unit: str | None,
        dataset_tag: str | None,
        solution_index: int | None,
    ) -> tuple[Any, ...]:
        return (expr, unit or "", dataset_tag or "", solution_index)

    @staticmethod
    def _integ_cache_key(
        expr: str,
        op: str,
        edim: int,
        unit: str | None,
        selection_mode: str,
        selection_name: str | None,
        entities: list[int] | None,
        dataset_tag: str | None,
        solution_index: int | None,
    ) -> tuple[Any, ...]:
        return (
            expr,
            op,
            edim,
            unit or "",
            selection_mode,
            selection_name or "",
            tuple(entities or ()),
            dataset_tag or "",
            solution_index,
        )

    @staticmethod
    def _resolve_num_type(op: str, edim: int) -> str:
        int_types = {1: "IntLine", 2: "IntSurface", 3: "IntVolume"}
        av_types = {1: "AvLine", 2: "AvSurface", 3: "AvVolume"}
        max_types = {1: "MaxLine", 2: "MaxSurface", 3: "MaxVolume"}
        min_types = {1: "MinLine", 2: "MinSurface", 3: "MinVolume"}
        if op == "global":
            return "EvalGlobal"
        if op == "point":
            return "EvalPoint"
        if op == "integral":
            if edim not in int_types:
                raise ValueError(f"Integral requires entity_dim 1, 2, or 3 (got {edim}).")
            return int_types[edim]
        if op == "average":
            if edim not in av_types:
                raise ValueError(f"Average requires entity_dim 1, 2, or 3 (got {edim}).")
            return av_types[edim]
        if op == "max":
            if edim not in max_types:
                raise ValueError(f"Max requires entity_dim 1, 2, or 3 (got {edim}).")
            return max_types[edim]
        if op == "min":
            if edim not in min_types:
                raise ValueError(f"Min requires entity_dim 1, 2, or 3 (got {edim}).")
            return min_types[edim]
        raise ValueError(f"Unsupported operation '{op}'.")

    def prefetch_postprocess(
        self,
        model_id: str,
        *,
        evaluations: list[dict[str, Any]] | None = None,
        integrations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Batch-evaluate multiple fields and integrals in one Java/Slurm execution."""
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            target_mph = state.solved_mph or state.source_path
            if not state.solved or not target_mph or state.dirty_since_solve:
                return err_response("Model has not been solved yet (call study_solve first).")

            local_dir, remote_dir = self._new_job_dir("post")
            pending_evals: list[tuple[tuple[Any, ...], dict[str, Any], Path, Path]] = []
            seen_eval_keys: set[tuple[Any, ...]] = set()
            extra_downloads: list[tuple[str, Path]] = []
            for idx, item in enumerate(evaluations or []):
                expr = str(item["expr"])
                unit = item.get("unit")
                dset = item.get("dataset_tag")
                sol_idx = item.get("solution_index")
                ckey = self._eval_cache_key(expr, unit, dset, sol_idx)
                if ckey in state.eval_cache or ckey in seen_eval_keys:
                    continue
                seen_eval_keys.add(ckey)
                c_name = f"coords_{idx}.f64"
                v_name = f"values_{idx}.f64"
                c_target = self._remote_or_local_mph(remote_dir, local_dir, c_name)
                v_target = self._remote_or_local_mph(remote_dir, local_dir, v_name)
                l_coords = local_dir / c_name
                l_vals = local_dir / v_name
                extra_downloads.extend([(c_name, l_coords), (v_name, l_vals)])
                pending_evals.append(
                    (
                        ckey,
                        {
                            "key": f"ev_{idx}",
                            "expr": expr,
                            "unit": unit,
                            "dataset_tag": dset or "",
                            "solution_index": sol_idx,
                            "coords_bin": c_target,
                            "values_bin": v_target,
                        },
                        l_coords,
                        l_vals,
                    )
                )

            pending_integs: list[tuple[tuple[Any, ...], dict[str, Any], int]] = []
            seen_integ_keys: set[tuple[Any, ...]] = set()
            for idx, item in enumerate(integrations or []):
                expr = str(item["expr"])
                op = str(item.get("operation", "integral")).strip().lower()
                raw_edim = item.get("entity_dim")
                edim = 0 if op == "point" else (int(raw_edim) if raw_edim is not None else max(state.dim - 1, 0))
                unit = item.get("unit")
                sel_mode = str(item.get("selection_mode", "all"))
                sel_name = item.get("selection_name")
                ents = item.get("entities")
                dset = item.get("dataset_tag")
                sol_idx = item.get("solution_index")
                ckey = self._integ_cache_key(
                    expr, op, edim, unit, sel_mode, sel_name, ents, dset, sol_idx
                )
                if ckey in state.integ_cache or ckey in seen_integ_keys:
                    continue
                try:
                    num_type = self._resolve_num_type(op, edim)
                    sel = SelectionRef.from_parts(sel_mode, sel_name, ents)
                except ValueError:
                    continue
                seen_integ_keys.add(ckey)
                pending_integs.append(
                    (
                        ckey,
                        {
                            "key": f"int_{idx}",
                            "expr": expr,
                            "operation": op,
                            "num_type": num_type,
                            "unit": unit,
                            "selection_mode": sel.mode,
                            "selection_name": sel.name,
                            "entities": sel.entities,
                            "dataset_tag": dset or "",
                            "solution_index": sol_idx,
                        },
                        edim,
                    )
                )

            if len(pending_evals) + len(pending_integs) <= 1:
                self._cleanup_job_dir(local_dir, remote_dir)
                return ok_response({"prefetched": 0})

            last = state.studies[-1] if state.studies else {}
            latest = last.get("study_tag") if last.get("study_type") != "loaded" else None
            class_name = f"BatchPost_{uuid.uuid4().hex[:8]}"
            manifest_target = self._remote_or_local_mph(remote_dir, local_dir, "manifest.json")
            java_src = render_batch_job_java(
                class_name,
                mode="batch_postprocess",
                model_name=state.name,
                dim=state.dim,
                component_tag=state.component_tag,
                geom_tag=state.geom_tag,
                loaded_from=target_mph,
                ops=[],
                manifest_path=manifest_target,
                connect_mode=self.config.java_exec_mode,
                batch_post_spec={
                    "latest_study": latest or "",
                    "evaluations": [spec for _, spec, _, _ in pending_evals],
                    "integrations": [spec for _, spec, _ in pending_integs],
                },
            )
            outcome = self.runner.execute_java_job(
                class_name=class_name,
                java_source=java_src,
                job_dir=local_dir,
                remote_job_dir=remote_dir if self.runner.is_remote else None,
                extra_downloads=extra_downloads,
            )
            if not outcome.ok:
                return self._fail_outcome("Batch post-processing failed", outcome)

            man = outcome.manifest
            eval_by_key = {str(e.get("key")): e for e in (man.get("evaluations") or [])}
            for ckey, spec, l_coords, l_vals in pending_evals:
                eman = eval_by_key.get(spec["key"])
                if not eman or not l_coords.is_file() or not l_vals.is_file():
                    continue
                n_frames = int(eman.get("frames") or 1)
                n_nodes = int(eman.get("nodes") or 0)
                dim = int(eman.get("dim") or state.dim)
                coords = np.fromfile(l_coords, dtype="<f8").reshape((n_nodes, dim))
                vals_flat = np.fromfile(l_vals, dtype="<f8")
                vals = (
                    vals_flat.reshape((n_nodes,))
                    if n_frames == 1
                    else vals_flat.reshape((n_frames, n_nodes))
                )
                source = {
                    "dataset_tag": eman.get("dataset_tag"),
                    "solution_tag": eman.get("solution_tag"),
                    "study_tag": eman.get("study_tag"),
                    "solution_index": int(eman.get("solution_index") or 1),
                }
                if len(state.eval_cache) >= 32:
                    del state.eval_cache[next(iter(state.eval_cache))]
                state.eval_cache[ckey] = (coords, vals, source)

            integ_by_key = {str(i.get("key")): i for i in (man.get("integrations") or [])}
            for ckey, spec, edim in pending_integs:
                iman = integ_by_key.get(spec["key"])
                if not iman:
                    continue
                flat_vals = [float(v) for v in (iman.get("values") or [])]
                if not flat_vals:
                    continue
                if len(state.integ_cache) >= 64:
                    del state.integ_cache[next(iter(state.integ_cache))]
                state.integ_cache[ckey] = {
                    "dataset_tag": iman.get("dataset_tag"),
                    "solution_tag": iman.get("solution_tag"),
                    "study_tag": iman.get("study_tag"),
                    "solution_index": int(iman.get("solution_index") or len(flat_vals)),
                    "expr": spec["expr"],
                    "operation": spec["operation"],
                    "entity_dim": edim,
                    "num_type": spec["num_type"],
                    "unit": spec["unit"],
                    "value": flat_vals[-1],
                    "values": flat_vals,
                    "backend": "batch",
                }
            self._cleanup_job_dir(local_dir, remote_dir)
        return ok_response(
            {
                "prefetched_evaluations": len(pending_evals),
                "prefetched_integrations": len(pending_integs),
            }
        )

    def _extract_coords_and_values(
        self,
        state: _BatchModelState,
        expr: str,
        unit: str | None,
        dataset_tag: str | None,
        solution_index: int | None,
    ) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
        target_mph = state.solved_mph or state.source_path
        if not target_mph or state.dirty_since_solve:
            raise RuntimeError("Model has pending edits since solve; call study_solve first.")

        ckey = self._eval_cache_key(expr, unit, dataset_tag, solution_index)
        cached = state.eval_cache.get(ckey)
        if cached is not None:
            return cached

        last = state.studies[-1] if state.studies else {}
        latest = last.get("study_tag") if last.get("study_type") != "loaded" else None
        local_dir, remote_dir = self._new_job_dir("eval")
        class_name = f"EvalField_{uuid.uuid4().hex[:8]}"
        manifest_target = self._remote_or_local_mph(remote_dir, local_dir, "manifest.json")
        coords_target = self._remote_or_local_mph(remote_dir, local_dir, "coords.f64")
        values_target = self._remote_or_local_mph(remote_dir, local_dir, "values.f64")
        local_coords = local_dir / "coords.f64"
        local_values = local_dir / "values.f64"

        java_src = render_batch_job_java(
            class_name,
            mode="evaluate_field",
            model_name=state.name,
            dim=state.dim,
            component_tag=state.component_tag,
            geom_tag=state.geom_tag,
            loaded_from=target_mph,
            ops=[],
            manifest_path=manifest_target,
            connect_mode=self.config.java_exec_mode,
            eval_spec={
                "expr": expr,
                "unit": unit,
                "dataset_tag": dataset_tag or "",
                "latest_study": latest or "",
                "solution_index": solution_index,
                "coords_bin": coords_target,
                "values_bin": values_target,
            },
        )
        outcome = self.runner.execute_java_job(
            class_name=class_name,
            java_source=java_src,
            job_dir=local_dir,
            remote_job_dir=remote_dir if self.runner.is_remote else None,
            extra_downloads=[("coords.f64", local_coords), ("values.f64", local_values)],
        )
        if not outcome.ok:
            raise RuntimeError(str(outcome.manifest.get("error") or "Field evaluation failed."))
        man = outcome.manifest
        n_frames = int(man.get("frames") or 1)
        n_nodes = int(man.get("nodes") or 0)
        dim = int(man.get("dim") or state.dim)
        coords = np.fromfile(local_coords, dtype="<f8").reshape((n_nodes, dim))
        vals_flat = np.fromfile(local_values, dtype="<f8")
        vals = vals_flat.reshape((n_nodes,)) if n_frames == 1 else vals_flat.reshape((n_frames, n_nodes))
        source = {
            "dataset_tag": man.get("dataset_tag"),
            "solution_tag": man.get("solution_tag"),
            "study_tag": man.get("study_tag"),
            "solution_index": int(man.get("solution_index") or 1),
        }
        self._cleanup_job_dir(local_dir, remote_dir)
        if len(state.eval_cache) >= 32:
            del state.eval_cache[next(iter(state.eval_cache))]
        state.eval_cache[ckey] = (coords, vals, source)
        return coords, vals, source

    def field_evaluate(
        self,
        model_id: str,
        expr: str,
        unit: str | None = None,
        points: list[list[float]] | None = None,
        stats_only: bool = False,
        dataset_tag: str | None = None,
        solution_index: int | None = None,
    ) -> dict[str, Any]:
        try:
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.solved:
                    return err_response("Model has not been solved yet (call study_solve first).")
                coords, vals, source = self._extract_coords_and_values(
                    state, expr, unit, dataset_tag, solution_index
                )
                fingerprint = model_tree_fingerprint(self.get_model_tree(model_id))
            result = compute_field_stats_and_probes(coords, vals, points=points, stats_only=stats_only)
        except Exception as exc:
            return err_response(f"Failed to evaluate expression '{expr}': {exc}")

        result.update(source)
        result.update(
            {
                "model_id": model_id,
                "expr": expr,
                "unit": unit,
                "backend": "batch",
                "model_fingerprint": fingerprint,
            }
        )
        return ok_response(result)

    def field_integrate(
        self,
        model_id: str,
        expr: str,
        operation: str = "integral",
        entity_dim: int | None = None,
        unit: str | None = None,
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        dataset_tag: str | None = None,
        solution_index: int | None = None,
    ) -> dict[str, Any]:
        op = operation.strip().lower()
        if op not in {"integral", "average", "max", "min", "point", "global"}:
            return err_response(
                f"Unsupported operation '{operation}'. Use 'integral', 'average', 'max', 'min', 'point', or 'global'."
            )
        try:
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            if not state.solved or not (state.solved_mph or state.source_path) or state.dirty_since_solve:
                return err_response("Model has not been solved yet (call study_solve first).")

            edim = 0 if op == "point" else (entity_dim if entity_dim is not None else max(state.dim - 1, 0))
            try:
                num_type = self._resolve_num_type(op, edim)
            except ValueError as exc:
                return err_response(str(exc))

            ckey = self._integ_cache_key(
                expr,
                op,
                edim,
                unit,
                selection.mode,
                selection.name,
                selection.entities,
                dataset_tag,
                solution_index,
            )
            cached = state.integ_cache.get(ckey)
            if cached is not None:
                fingerprint = model_tree_fingerprint(self.get_model_tree(model_id))
                return ok_response({**cached, "model_id": model_id, "model_fingerprint": fingerprint})

            last = state.studies[-1] if state.studies else {}
            latest = last.get("study_tag") if last.get("study_type") != "loaded" else None
            local_dir, remote_dir = self._new_job_dir("integ")
            class_name = f"IntegField_{uuid.uuid4().hex[:8]}"
            manifest_target = self._remote_or_local_mph(remote_dir, local_dir, "manifest.json")
            target_mph = state.solved_mph or state.source_path
            java_src = render_batch_job_java(
                class_name,
                mode="integrate_field",
                model_name=state.name,
                dim=state.dim,
                component_tag=state.component_tag,
                geom_tag=state.geom_tag,
                loaded_from=target_mph,
                ops=[],
                manifest_path=manifest_target,
                connect_mode=self.config.java_exec_mode,
                integrate_spec={
                    "expr": expr,
                    "operation": op,
                    "num_type": num_type,
                    "unit": unit,
                    "selection_mode": selection.mode,
                    "selection_name": selection.name,
                    "entities": selection.entities,
                    "dataset_tag": dataset_tag or "",
                    "latest_study": latest or "",
                    "solution_index": solution_index,
                },
            )
            outcome = self.runner.execute_java_job(
                class_name=class_name,
                java_source=java_src,
                job_dir=local_dir,
                remote_job_dir=remote_dir if self.runner.is_remote else None,
            )
            if not outcome.ok:
                return self._fail_outcome(f"Failed to {op} expression '{expr}'", outcome)
            self._cleanup_job_dir(local_dir, remote_dir)
            man = outcome.manifest
            flat_vals = [float(v) for v in (man.get("values") or [])]
            payload = {
                "dataset_tag": man.get("dataset_tag"),
                "solution_tag": man.get("solution_tag"),
                "study_tag": man.get("study_tag"),
                "solution_index": int(man.get("solution_index") or len(flat_vals)),
                "expr": expr,
                "operation": op,
                "entity_dim": edim,
                "num_type": num_type,
                "unit": unit,
                "value": flat_vals[-1],
                "values": flat_vals,
                "backend": "batch",
            }
            if len(state.integ_cache) >= 64:
                del state.integ_cache[next(iter(state.integ_cache))]
            state.integ_cache[ckey] = dict(payload)
            fingerprint = model_tree_fingerprint(self.get_model_tree(model_id))

        return ok_response({**payload, "model_id": model_id, "model_fingerprint": fingerprint})

    def result_export(
        self,
        model_id: str,
        expr: str,
        output_path: str,
        fmt: str = "png",
        unit: str | None = None,
        slice_axis: str | None = None,
        slice_value: float | None = None,
        dataset_tag: str | None = None,
        solution_index: int | None = None,
        plot_group: str | None = None,
        colormap: str | None = None,
        title: str | None = None,
        revolve_2d: bool = False,
        contour_expr: str | None = None,
        streamline_expr: list[str] | None = None,
        deform_expr: list[str] | None = None,
        mesh_overlay: bool = False,
        domain_selection: list[int] | None = None,
        width: int = 1800,
        height: int = 1350,
    ) -> dict[str, Any]:
        fmt_lower = fmt.strip().lower()
        if fmt_lower == "native_png":
            return err_response(
                "Native COMSOL raw PNG export ('native_png') requires the live COMSOL backend.",
                next_steps=["Use format='png' in batch mode, or connect --backend live for native renders."],
            )
        if fmt_lower not in {"png", "csv"}:
            return err_response(f"Unsupported export format '{fmt}'. Use 'png', 'csv', or 'native_png'.")

        try:
            validated_out = validate_file_path(
                output_path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={f".{fmt_lower}"},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        try:
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.solved:
                    return err_response("Model has not been solved yet (call study_solve first).")
                coords, vals, source = self._extract_coords_and_values(
                    state, expr, unit, dataset_tag, solution_index
                )
        except Exception as exc:
            return err_response(f"Failed to evaluate expression '{expr}': {exc}")

        if fmt_lower == "csv":
            info = export_field_csv(coords, vals, str(validated_out), expr)
        else:
            info = export_field_png(
                coords,
                vals,
                str(validated_out),
                expr,
                unit=unit,
                slice_axis=slice_axis,
                slice_value=slice_value,
            )

        info.update({"model_id": model_id, "expr": expr, "backend": "batch", **source})
        return ok_response(info)

    def shutdown(self) -> None:
        with self._lock:
            dirs = [d for st in self._models.values() for d in st.owned_job_dirs]
            self._models.clear()
        for ldir, rdir in dirs:
            self._cleanup_job_dir(ldir, rdir)
        for td in self._temp_dirs:
            with suppress(Exception):
                shutil.rmtree(td, ignore_errors=True)
