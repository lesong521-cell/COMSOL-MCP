"""COMSOL Multiphysics LiveBackend powered by MPh and JPype."""

from __future__ import annotations

import re
import threading
import uuid
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from comsol_mcp.backends.base_state import BaseModelState, normalize_auxiliary_sweep
from comsol_mcp.backends.boundaries import (
    check_explicit,
    check_faces,
    inspect_faces,
    verify_readback,
)
from comsol_mcp.backends.fields import evaluate_nodes, select_dataset, solution_datasets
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
from comsol_mcp.guardrails.couplings import read_coupling, read_expansion_features, resolve_coupling
from comsol_mcp.guardrails.expressions import check_unit_hint, lint_expression
from comsol_mcp.guardrails.registry import (
    MATERIAL_PRESETS,
    MATERIAL_PROPERTY_GROUP_LABELS,
    STUDY_TYPES,
    boundary_property_target,
    get_material_preset,
    material_property_groups,
    normalize_feature_properties,
    normalize_material_properties,
    normalize_physics_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.models import SelectionRef, err_response, ok_response
from comsol_mcp.native_plot import export_native_comsol_png
from comsol_mcp.security import CAD_IMPORT_SUFFIXES, validate_file_path, validate_tag
from comsol_mcp.spatial import classify_boundaries, classify_domains
from comsol_mcp.versions import release_line, verify_runtime


@dataclass
class _LiveModelState(BaseModelState):
    pymodel: Any = None


def _measure_faces(
    geom: Any, state: BaseModelState, bounds: list[float], jpype: Any, start: int, stop: int,
) -> list[dict[str, Any]]:
    measure = geom.measureFinal()
    bdim = state.dim - 1
    measure.selection().geom(state.geom_tag, bdim)
    raw = []
    for bid in range(start + 1, stop + 1):
        measure.selection().set(jpype.JArray(jpype.JInt, 1)([bid]))
        raw.append({
            "id": bid,
            "bbox": [float(v) for v in measure.getBoundingBox()],
            "measure": 0.0 if bdim == 0 else float(measure.getVolume()),
        })
    return classify_boundaries(bounds, raw, state.dim)


def _serialize_discovered(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in raw.items():
        if isinstance(val, (list, tuple)):
            out[key] = [str(item) for item in val]
        elif isinstance(val, (int, float, bool)) or val is None:
            out[key] = val
        else:
            out[key] = str(val)
    return out


class LiveBackend:
    """Thread-safe COMSOL backend defaulting to client-server mode."""

    def __init__(self, config: ComsolMcpConfig | None = None) -> None:
        self.config = config or ComsolMcpConfig.from_env()
        if self.config.comsol_port is not None or self.config.comsol_portfile is not None:
            self.config = replace(self.config, session="client-server")
        self._lock = threading.RLock()
        self._client: Any | None = None
        self._comsol_version = self.config.comsol_version
        self._runtime_version: str | None = None
        self._models: dict[str, _LiveModelState] = {}

    def _resolve_target_port(self) -> int | None:
        if self.config.comsol_port is not None:
            return self.config.comsol_port
        if self.config.comsol_portfile is not None:
            pf = self.config.comsol_portfile
            if not pf.is_file():
                raise FileNotFoundError(f"COMSOL portfile does not exist: {pf}")
            raw = pf.read_text(encoding="utf-8", errors="replace").strip()
            if not raw:
                raise ValueError(f"COMSOL portfile is empty: {pf}")
            return int(raw)
        return None

    @staticmethod
    def _import_comsol() -> tuple[Any, Any]:
        import jpype
        import mph

        return mph, jpype

    def _ensure_client(self) -> Any:
        with self._lock:
            requested = self.config.comsol_version
            if self._client is not None:
                if requested and self._comsol_version != requested:
                    raise RuntimeError("Switching COMSOL versions requires a fresh process.")
                return self._client
            mph, _ = self._import_comsol()
            selected = requested or str(mph.discovery.backend()["name"])
            kwargs: dict[str, Any] = {}
            if self.config.cores is not None:
                kwargs["cores"] = self.config.cores
            if requested is not None:
                kwargs["version"] = requested
            mph.option("session", self.config.session)
            target_port = self._resolve_target_port()
            if target_port is not None:
                if self.config.comsol_user and self.config.comsol_password:
                    client = mph.Client(host=None, **kwargs)
                    client.java.connect(
                        self.config.comsol_host,
                        target_port,
                        self.config.comsol_user,
                        self.config.comsol_password,
                    )
                    client.host = self.config.comsol_host
                    client.port = target_port
                else:
                    client = mph.Client(
                        port=target_port,
                        host=self.config.comsol_host,
                        **kwargs,
                    )
            else:
                client = mph.start(**kwargs)
            try:
                self._runtime_version = verify_runtime(client, selected)
            except Exception:
                # Only detach our own explicit connection. mph.start may have
                # returned a pre-existing client that belongs to another caller.
                if target_port is not None:
                    with suppress(Exception):
                        client.disconnect()
                raise
            self._comsol_version = release_line(self._runtime_version)
            self._client = client
            return self._client

    def _missing_model(self, model_id: str) -> dict[str, Any]:
        return err_response(
            f"Unknown model_id '{model_id}'.",
            next_steps=["Call model_create or model_manage(action='list') to inspect models."],
        )

    @staticmethod
    def _apply_selection(
        target_obj: Any,
        mode: str,
        name: str | None,
        entities: list[int] | None,
        jpype: Any,
    ) -> None:
        if mode == "all":
            target_obj.selection().all()
        elif mode == "named" and name:
            target_obj.selection().named(name)
        elif mode == "entities" and entities:
            target_obj.selection().set(jpype.JArray(jpype.JInt, 1)([int(x) for x in entities]))

    @staticmethod
    def _set_java_prop(target_obj: Any, key: str, value: Any, jpype: Any) -> None:
        if isinstance(value, list):
            if value and all(isinstance(v, list) for v in value):
                rows = [[str(item) for item in row] for row in value]
                target_obj.set(key, jpype.JArray(jpype.JString, 2)(rows))
            elif value and all(isinstance(v, bool) for v in value):
                target_obj.set(key, jpype.JArray(jpype.JBoolean, 1)(value))
            elif value and all(isinstance(v, int) for v in value):
                target_obj.set(key, jpype.JArray(jpype.JInt, 1)(value))
            elif value and all(isinstance(v, float) for v in value):
                target_obj.set(key, jpype.JArray(jpype.JDouble, 1)(value))
            else:
                target_obj.set(key, jpype.JArray(jpype.JString, 1)([str(v) for v in value]))
        elif isinstance(value, bool):
            target_obj.set(key, jpype.JBoolean(value))
        elif isinstance(value, int):
            target_obj.set(key, jpype.JInt(value))
        elif isinstance(value, float):
            target_obj.set(key, jpype.JDouble(value))
        else:
            target_obj.set(key, value)

    @staticmethod
    def _safe_remove(container: Any, tag: str) -> None:
        try:
            container.remove(tag)
        except Exception:
            pass

    def doctor(self, check_live: bool = False) -> dict[str, Any]:
        warnings: list[str] = []
        info: dict[str, Any] = {
            "backend": "live",
            "session": self.config.session,
            "requested_version": self.config.comsol_version or "auto",
        }
        try:
            mph, jpype = self._import_comsol()
        except ImportError as exc:
            return err_response(
                f"COMSOL live dependencies missing ({exc}).",
                data=info,
                next_steps=['Install live dependencies via: pip install "comsol-mcp[comsol]"'],
            )

        with self._lock:
            info.update(
                comsol_host=self.config.comsol_host,
                comsol_port=self.config.comsol_port,
                comsol_portfile=str(self.config.comsol_portfile) if self.config.comsol_portfile else None,
                comsol_user_configured=bool(self.config.comsol_user),
                comsol_password_configured=bool(self.config.comsol_password),
                workspace_dir=str(self.config.workspace_dir) if self.config.workspace_dir else None,
                mph_version=getattr(mph, "__version__", "unknown"),
                jpype_version=getattr(jpype, "__version__", "unknown"),
                open_models=len(self._models),
                live_connected=self._client is not None,
            )
            if self._client is not None:
                info["comsol_version"] = str(self._client.version)
                info["runtime_version"] = self._runtime_version

        try:
            info["installed_versions"] = [str(b["name"]) for b in mph.discovery.find_backends()]
        except Exception:
            # find_backends is an internal MPh convenience. Older releases may lack it.
            info["installed_versions"] = None
            warnings.append("Installation list unavailable. Checking the selected release directly.")
        try:
            discovered = mph.discovery.backend(self.config.comsol_version)
            info["discovered"] = _serialize_discovered(discovered)
            selected = str(discovered["name"])
            info["selected_version"] = selected
        except Exception as exc:
            return err_response(
                f"Could not locate COMSOL installation: {exc}",
                data=info,
                next_steps=["Check installed_versions, use --comsol-version auto or --backend mock."],
            )

        if release_line(selected) != "6.4":
            warnings.append(
                "This project's published live benchmarks cover COMSOL 6.4. "
                "Validate this installation with representative models before relying on results."
            )
        elif self.config.session == "stand-alone":
            warnings.append(
                "COMSOL 6.4 detected in 'stand-alone' mode: HeatTransfer fails due to ASHRAE "
                "SQLite/SLF4J initialization in embedded JVM. Use '--session client-server'."
            )

        if check_live:
            try:
                with self._lock:
                    client = self._ensure_client()
                    modules = list(client.modules())
                    info["live_connected"] = True
                    info["comsol_version"] = str(client.version)
                    info["runtime_version"] = self._runtime_version
                    info["comsol_server_host"] = getattr(client, "host", None)
                    info["comsol_server_port"] = getattr(client, "port", None)
                    info["licensed_modules_count"] = len(modules)
                    info["licensed_modules"] = modules
            except Exception as exc:
                return err_response(
                    f"Failed to start COMSOL client: {exc}",
                    data=info,
                    warnings=warnings,
                )

        return ok_response(info, warnings=warnings)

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

        try:
            with self._lock:
                client = self._ensure_client()
                pymodel = client.create(name)
                j = pymodel.java
                comp = j.component().create(component_tag, True)
                geom = comp.geom().create(geom_tag, dim)
                if axisymmetric:
                    geom.axisymmetric(True)

                model_id = f"live_{uuid.uuid4().hex[:8]}"
                recorder = ScriptRecorder(
                    model_name=name,
                    dim=dim,
                    component_tag=component_tag,
                    geom_tag=geom_tag,
                    session_mode=self.config.session,
                    cores=self.config.cores,
                    comsol_version=str(client.version),
                    axisymmetric=axisymmetric,
                )
                self._models[model_id] = _LiveModelState(
                    model_id=model_id,
                    name=name,
                    dim=dim,
                    component_tag=component_tag,
                    geom_tag=geom_tag,
                    pymodel=pymodel,
                    recorder=recorder,
                    axisymmetric=axisymmetric,
                )
        except Exception as exc:
            return err_response(f"Failed to create model '{name}': {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "name": name,
                "dim": dim,
                "axisymmetric": axisymmetric,
                "component_tag": component_tag,
                "geom_tag": geom_tag,
                "backend": "live",
                "session": self.config.session,
            },
            next_steps=["Set parameters with param_set or add geometry via geom_add_primitive."],
        )

    def model_open(self, path: str, name: str | None = None) -> dict[str, Any]:
        try:
            target = validate_file_path(
                path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={".mph"},
                must_exist=True,
            )
        except (ValueError, PermissionError, FileNotFoundError) as exc:
            return err_response(str(exc))

        try:
            with self._lock:
                client = self._ensure_client()
                pymodel = client.load(str(target))
                j = pymodel.java
                comp_tags = [str(t) for t in j.component().tags()]
                comp_tag = comp_tags[0] if comp_tags else "comp1"
                geom_tags = [str(t) for t in j.component(comp_tag).geom().tags()] if comp_tags else []
                geom_tag = geom_tags[0] if geom_tags else "geom1"
                dim = int(j.component(comp_tag).geom(geom_tag).getSDim()) if geom_tags else 3
                axisymmetric = False
                if geom_tags:
                    with suppress(Exception):
                        axisymmetric = bool(j.component(comp_tag).geom(geom_tag).isAxisymmetric())
                bounds: list[float] = []
                if geom_tags:
                    try:
                        bounds = [float(v) for v in j.component(comp_tag).geom(geom_tag).getBoundingBox()]
                    except Exception:
                        bounds = []

                materials: list[dict[str, Any]] = []
                physics_map: dict[str, dict[str, Any]] = {}
                couplings: list[dict[str, Any]] = []
                warnings: list[str] = []
                if len(comp_tags) > 1:
                    warnings.append("Model tree and preflight cover only the first component.")
                mesh_info: dict[str, Any] = {"built": False}
                if comp_tags:
                    comp = j.component(comp_tag)
                    for mt in comp.material().tags():
                        mtag = str(mt)
                        materials.append({"tag": mtag, "label": mtag, "properties": {}})
                    for pt in comp.physics().tags():
                        ptag = str(pt)
                        try:
                            iface = str(comp.physics(ptag).getType())
                        except Exception:
                            iface = "loaded"
                        if iface == "SolidMechanics":
                            try:
                                couplings.extend(read_expansion_features(comp.physics(ptag), ptag))
                            except Exception:
                                warnings.append(f"Could not inspect thermal strain terms in {ptag}.")
                        physics_map[ptag] = {
                            "tag": ptag,
                            "interface": iface,
                            "geom_tag": geom_tag,
                            "boundaries": [],
                        }
                    try:
                        for ct in comp.multiphysics().tags():
                            couplings.append(read_coupling(comp.multiphysics(str(ct))))
                    except Exception:
                        warnings.append("Could not fully enumerate native multiphysics nodes.")
                    common_features: list[dict[str, Any]] = []
                    try:
                        for cft in comp.common().tags():
                            cfnode = comp.common(str(cft))
                            cftype = str(cfnode.getType())
                            if cftype in {
                                "DeformingDomain",
                                "Symmetry",
                                "FixedBoundary",
                                "PrescribedMeshDisplacement",
                                "DeformingDomainDeformedGeometry",
                                "PrescribedNormalMeshVelocityDeformedGeometry",
                                "PrescribedNormalMeshDisplacementDeformedGeometry",
                            }:
                                cf_ents = None
                                with suppress(Exception):
                                    cf_ents = len(cfnode.selection().entities())
                                common_features.append(
                                    {
                                        "tag": str(cft),
                                        "type": cftype,
                                        "selected_entities": cf_ents,
                                    }
                                )
                    except Exception:
                        warnings.append("Could not fully enumerate native common (moving mesh) nodes.")
                    coord_systems: list[dict[str, Any]] = []
                    try:
                        for cst in comp.coordSystem().tags():
                            csnode = comp.coordSystem(str(cst))
                            cstype = str(csnode.getType())
                            if cstype in {"AbsorbingLayer", "PML", "VectorBase"}:
                                cs_ents = None
                                with suppress(Exception):
                                    cs_ents = len(csnode.selection().entities())
                                coord_systems.append(
                                    {
                                        "tag": str(cst),
                                        "type": cstype,
                                        "selected_entities": cs_ents,
                                    }
                                )
                    except Exception:
                        pass
                    mesh_tags = [str(t) for t in comp.mesh().tags()]
                    if mesh_tags:
                        m0 = comp.mesh(mesh_tags[0])
                        try:
                            num_elem = int(m0.getNumElem())
                        except Exception:
                            num_elem = 0
                        mesh_info = {
                            "built": num_elem > 0,
                            "mesh_tag": mesh_tags[0],
                            "num_elements": num_elem,
                        }

                study_tags = [str(t) for t in j.study().tags()]
                studies = [{"study_tag": st, "study_type": "loaded"} for st in study_tags]
                sol_tags = [str(t) for t in j.sol().tags()]
                solved = any(not j.sol(tag).isEmpty() for tag in sol_tags)

                model_name = name or target.stem
                model_id = f"live_{uuid.uuid4().hex[:8]}"
                recorder = ScriptRecorder(
                    model_name=model_name,
                    dim=dim,
                    component_tag=comp_tag,
                    geom_tag=geom_tag,
                    session_mode=self.config.session,
                    cores=self.config.cores,
                    comsol_version=str(client.version),
                    loaded_from=str(target),
                )
                self._models[model_id] = _LiveModelState(
                    model_id=model_id,
                    name=model_name,
                    dim=dim,
                    component_tag=comp_tag,
                    geom_tag=geom_tag,
                    pymodel=pymodel,
                    recorder=recorder,
                    axisymmetric=axisymmetric,
                    geom_built=bool(geom_tags),
                    bounds=bounds,
                    materials=materials,
                    physics=physics_map,
                    multiphysics=couplings,
                    common_features=common_features,
                    coord_systems=coord_systems,
                    mesh=mesh_info,
                    studies=studies,
                    solved=solved,
                )
        except Exception as exc:
            return err_response(f"Failed to open model '{path}': {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "name": model_name,
                "component_tag": comp_tag,
                "geom_tag": geom_tag,
                "dim": dim,
                "mesh_built": bool(mesh_info.get("built")),
                "solved": solved,
                "opened_from": str(target),
                "multiphysics": couplings,
            },
            warnings=warnings,
        )

    def model_save(self, model_id: str, path: str) -> dict[str, Any]:
        try:
            target = validate_file_path(
                path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={".mph"},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        warnings: list[str] = []
        backup_path: Path | None = None
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            target.parent.mkdir(parents=True, exist_ok=True)
            backup_path = backup_existing_file(target)
            try:
                state.pymodel.save(str(target))
                saved_path = target
            except Exception as exc:
                fallback = target.with_name(
                    f"{target.stem}_{uuid.uuid4().hex[:8]}{target.suffix or '.mph'}"
                )
                try:
                    state.pymodel.save(str(fallback))
                    saved_path = fallback
                    warnings.append(
                        f"Direct save to '{target.name}' failed ({exc}); saved to '{fallback.name}' "
                        "to avoid COMSOL same-session file lock."
                    )
                except Exception as exc2:
                    return err_response(f"Failed to save model: {exc2}")
        save_data: dict[str, Any] = {
            "model_id": model_id,
            "saved_path": str(saved_path),
            "sha256": file_sha256(saved_path),
        }
        if backup_path is not None:
            save_data["backup_path"] = str(backup_path)
        return ok_response(save_data, warnings=warnings)

    # Java keywords, restricted type names and classes used by COMSOL's generated code.
    _JAVA_RESERVED = frozenset(
        """
        abstract assert boolean break byte case catch char class const continue default do
        double else enum extends final finally float for goto if implements import instanceof
        int interface long native new package private protected public return short static
        strictfp super switch synchronized this throw throws transient try void volatile while
        _ true false null var yield record sealed permits Model ModelUtil String
        """.split()
    )

    def model_export_java(self, model_id: str, path: str) -> dict[str, Any]:
        """Export COMSOL's native model history to a new Java source file."""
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
                # MPh overwrites files and derives the class name from the basename.
                # Stage under the same name and publish atomically without replacing
                # a file or symlink created during the export.
                with TemporaryDirectory(dir=target.parent) as directory:
                    staged = Path(directory) / target.name
                    state.pymodel.save(str(staged), format="Java")
                    if staged.is_symlink() or not staged.is_file() or not staged.stat().st_size:
                        return err_response("COMSOL did not produce a Java source file.")
                    digest = file_sha256(staged)
                    target.hardlink_to(staged)
            except Exception as exc:
                return err_response(f"Failed to export Java source: {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "saved_path": str(target),
                "sha256": digest,
                "class_name": name,
                "format": "Java",
            },
            warnings=[
                "COMSOL exports may contain local paths and model history. "
                "Review the source before sharing, compiling or running it."
            ],
        )

    def model_close(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._models.get(model_id)
            if state is None:
                return self._missing_model(model_id)
            if self._client is not None:
                try:
                    self._client.remove(state.pymodel)
                except Exception:
                    pass
            del self._models[model_id]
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
            # Domains may change after a geometry rebuild. Do not reuse an old selection count.
            for entry in state.multiphysics:
                if "selected_entities" not in entry:
                    continue
                keys = tuple(
                    k for k in entry["options"] if k.endswith("_physics") or k == "CouplingType"
                )
                for key in keys:
                    del entry["options"][key]
                try:
                    comp = state.pymodel.java.component(state.component_tag)
                    observed = read_coupling(comp.multiphysics(entry["tag"]), keys)
                    entry.update(
                        active=observed.get("active"),
                        selected_entities=observed["selected_entities"],
                    )
                    entry["options"].update(observed["options"])
                    if observed.get("partial"):
                        entry["partial"] = True
                    else:
                        entry.pop("partial", None)
                except Exception:
                    entry.update(active=None, selected_entities=None, partial=True)
            return state.to_tree()

    def model_inspect(self, model_id: str) -> dict[str, Any]:
        try:
            with self._lock:
                tree = self.get_model_tree(model_id)
                state = self._models[model_id]
                tree["solution_datasets"] = (
                    [ds.describe() for ds in solution_datasets(state.pymodel)]
                    if state.solved else []
                )
        except KeyError:
            return self._missing_model(model_id)
        except Exception as exc:
            return err_response(f"Failed to inspect model: {exc}")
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
        try:
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                j_param = state.pymodel.java.param()
                for k, v in params.items():
                    j_param.set(k, v)
                    if state.params.get(k) != v:
                        state.invalidate_geometry()
                    state.params[k] = v
                    state.recorder.record_params({k: v})
                    hint = check_unit_hint(k, v)
                    if hint:
                        warnings.append(hint)
                snapshot = dict(state.params)
        except Exception as exc:
            return err_response(f"Failed to set parameters: {exc}")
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

        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                geom = state.pymodel.java.component(state.component_tag).geom(geom_tag)
                existing = {str(t) for t in geom.feature().tags()}
                created = False
                try:
                    feat = geom.create(tag, shape)
                    created = tag not in existing
                    for key, val in properties.items():
                        self._set_java_prop(feat, key, val, jpype)
                except Exception:
                    if created:
                        self._safe_remove(geom.feature(), tag)
                    raise

                entry = {
                    "shape": shape,
                    "tag": tag,
                    "geom_tag": geom_tag,
                    "properties": dict(properties),
                }
                state.primitives.append(entry)
                state.invalidate_geometry()
                state.recorder.record_primitive(shape, tag, properties)
        except Exception as exc:
            return err_response(f"Failed to add geometry primitive '{tag}' ({shape}): {exc}")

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
        if op == "Import" and "filename" in props:
            try:
                resolved_import = validate_file_path(
                    str(props["filename"]),
                    workspace_dir=self.config.workspace_dir,
                    allowed_suffixes=CAD_IMPORT_SUFFIXES,
                    must_exist=True,
                )
                props["filename"] = str(resolved_import)
            except (ValueError, PermissionError, FileNotFoundError) as exc:
                return err_response(str(exc))

        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                geom = state.pymodel.java.component(state.component_tag).geom(geom_tag)
                existing = {str(t) for t in geom.feature().tags()}
                created = False
                try:
                    feat = geom.create(tag, op)
                    created = tag not in existing
                    if inputs:
                        feat.selection("input").set(
                            jpype.JArray(jpype.JString, 1)([str(x) for x in inputs])
                        )
                    for key, val in props.items():
                        self._set_java_prop(feat, key, val, jpype)
                except Exception:
                    if created:
                        self._safe_remove(geom.feature(), tag)
                    raise

                entry = {
                    "op": op,
                    "tag": tag,
                    "inputs": list(inputs),
                    "geom_tag": geom_tag,
                    "properties": props,
                }
                state.operations.append(entry)
                state.invalidate_geometry()
                state.recorder.record_geom_op(op, tag, inputs, props)
        except Exception as exc:
            return err_response(f"Failed geometry operation '{tag}' ({op}): {exc}")

        return ok_response(
            {"model_id": model_id, "operation": entry},
            next_steps=["Call geom_build to finalize geometry."],
        )

    def geom_build(self, model_id: str, geom_tag: str = "geom1") -> dict[str, Any]:
        try:
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                geom = state.pymodel.java.component(state.component_tag).geom(geom_tag)
                state.invalidate_geometry()
                state.geom_tag = geom_tag
                geom.run("fin")
                counts = {
                    "domains": int(geom.getNDomains()),
                    "boundaries": int(geom.getNBoundaries()),
                    "edges": int(geom.getNEdges()),
                    "vertices": int(geom.getNVertices()),
                }
                bounds = [float(v) for v in geom.getBoundingBox()]
                domain_catalog: list[dict[str, Any]] = []
                dom_truncated = counts["domains"] > 64
                if state.dim in (1, 2, 3) and 0 < counts["domains"] <= 64:
                    try:
                        mf_dom = geom.measureFinal()
                        mf_dom.selection().geom(geom_tag, state.dim)
                        raw_doms: list[dict[str, Any]] = []
                        for did in range(1, counts["domains"] + 1):
                            mf_dom.selection().set(jpype.JArray(jpype.JInt, 1)([did]))
                            raw_doms.append(
                                {
                                    "id": did,
                                    "bbox": [float(v) for v in mf_dom.getBoundingBox()],
                                    "measure": float(mf_dom.getVolume()),
                                }
                            )
                        domain_catalog = classify_domains(bounds, raw_doms, state.dim)
                    except Exception:
                        domain_catalog = []

                boundary_catalog: list[dict[str, Any]] = []
                truncated = counts["boundaries"] > 64
                if state.dim in (1, 2, 3) and 0 < counts["boundaries"] <= 64:
                    try:
                        boundary_catalog = _measure_faces(
                            geom, state, bounds, jpype, 0, counts["boundaries"]
                        )
                    except Exception:
                        boundary_catalog = []

                state.geom_built = True
                state.bounds = bounds
                state.domain_catalog = domain_catalog
                state.boundary_catalog = boundary_catalog
                state.recorder.record_geom_build()
        except Exception as exc:
            return err_response(f"Failed to build geometry '{geom_tag}': {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "geom_tag": geom_tag,
                "built": True,
                "entities": counts,
                "bounding_box": bounds,
                "domains": domain_catalog,
                "domain_catalog_truncated": dom_truncated,
                "boundaries": boundary_catalog,
                "boundary_catalog_truncated": truncated,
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
        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                comp = state.pymodel.java.component(state.component_tag)
                check_explicit(state, entity_dim, norm_params, inspection_id)
                existing = {str(t) for t in comp.selection().tags()}
                created = False
                try:
                    sel = comp.selection().create(tag, norm_kind)
                    created = tag not in existing
                    apply_params = dict(norm_params)
                    entities = apply_params.pop("entities", None)
                    if "entitydim" in apply_params:
                        sel.set("entitydim", str(apply_params.pop("entitydim")))
                    for key, val in apply_params.items():
                        self._set_java_prop(sel, key, val, jpype)
                    if entities is not None:
                        sel.set(jpype.JArray(jpype.JInt, 1)([int(x) for x in entities]))
                except Exception:
                    if created:
                        self._safe_remove(comp.selection(), tag)
                    raise

                if state.geom_built:
                    try:
                        matched_entities = [int(x) for x in sel.entities(entity_dim)]
                    except Exception:
                        matched_entities = None

                entry = {
                    "tag": tag,
                    "kind": norm_kind,
                    "entity_dim": entity_dim,
                    "params": norm_params,
                    "matched_entities": matched_entities,
                }
                state.selections[tag] = entry
                state.solved = False
                state.recorder.record_selection(tag, norm_kind, norm_params)
        except Exception as exc:
            return err_response(
                f"Failed to create selection '{tag}' ({norm_kind}): {exc}",
                warnings=[*w1, *w2],
            )

        extra_warnings: list[str] = []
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
        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                comp = state.pymodel.java.component(state.component_tag)
                existing = {str(t) for t in comp.material().tags()}
                created = False
                try:
                    mat = comp.material().create(tag, "Common")
                    created = tag not in existing
                    mat.label(label)
                    if entity_dim is not None:
                        mat.selection().geom(state.geom_tag, int(entity_dim))
                    self._apply_selection(
                        mat, selection.mode, selection.name, selection.entities, jpype
                    )
                    for group, values in material_property_groups(merged).items():
                        if group != "def":
                            grp_tags = {str(t) for t in mat.propertyGroup().tags()}
                            if group not in grp_tags:
                                mat.propertyGroup().create(
                                    group, MATERIAL_PROPERTY_GROUP_LABELS.get(group, group)
                                )
                        grp = mat.propertyGroup(group)
                        for key, val in values.items():
                            self._set_java_prop(grp, key, val, jpype)
                except Exception:
                    if created:
                        self._safe_remove(comp.material(), tag)
                    raise

                entry: dict[str, Any] = {
                    "tag": tag,
                    "label": label,
                    "properties": merged,
                    "selection": selection.model_dump(),
                }
                if entity_dim is not None:
                    entry["entity_dim"] = int(entity_dim)
                state.materials.append(entry)
                state.solved = False
                state.recorder.record_material(
                    tag,
                    label,
                    merged,
                    selection.mode,
                    selection.name,
                    selection.entities,
                    entity_dim=entity_dim,
                )
        except Exception as exc:
            return err_response(f"Failed to define material '{tag}': {exc}", warnings=mat_warnings)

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
            interface, session_mode=self.config.session, comsol_version=self._comsol_version
        )
        if errors:
            return err_response(errors, warnings=warnings)
        props, phys_warnings = normalize_physics_properties(resolved, properties)
        warnings.extend(phys_warnings)
        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                comp = state.pymodel.java.component(state.component_tag)
                existing = {str(t) for t in comp.physics().tags()}
                created = False
                try:
                    phys = comp.physics().create(tag, resolved, geom_tag)
                    created = tag not in existing
                    if selection_mode != "all" or selection_name is not None or entities is not None:
                        self._apply_selection(
                            phys, selection.mode, selection.name, selection.entities, jpype
                        )
                    for prop_group, group_vals in props.items():
                        pg = phys.prop(str(prop_group))
                        for key, val in group_vals.items():
                            self._set_java_prop(pg, str(key), val, jpype)
                except Exception:
                    if created:
                        self._safe_remove(comp.physics(), tag)
                    raise

                default_features = [str(t) for t in phys.feature().tags()]
                entry: dict[str, Any] = {
                    "tag": tag,
                    "interface": resolved,
                    "geom_tag": geom_tag,
                    "default_features": default_features,
                    "properties": props,
                    "boundaries": [],
                }
                if selection_mode != "all" or selection_name is not None or entities is not None:
                    entry["selection"] = selection.model_dump()
                state.physics[tag] = entry
                state.solved = False
                state.recorder.record_physics(
                    tag,
                    resolved,
                    geom_tag,
                    selection_mode=selection.mode,
                    selection_name=selection.name,
                    entities=selection.entities,
                    properties=props,
                )
        except Exception as exc:
            hint_steps = []
            if resolved == "HeatTransfer" and self.config.session == "stand-alone":
                hint_steps.append(
                    "Restart comsol-mcp with '--session client-server' to avoid the COMSOL 6.4 "
                    "HeatTransfer stand-alone JVM crash."
                )
            return err_response(
                f"Failed to create physics '{tag}' ({resolved}): {exc}",
                warnings=warnings,
                next_steps=hint_steps,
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
                _, jpype = self._import_comsol()
                geom = state.pymodel.java.component(state.component_tag).geom(state.geom_tag)
                bounds = [float(v) for v in geom.getBoundingBox()]
                return inspect_faces(
                    state,
                    int(geom.getNBoundaries()),
                    lambda a, b: _measure_faces(geom, state, bounds, jpype, a, b),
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
            parent_segs = (
                [validate_tag(seg, "parent_feature") for seg in parent_feature.split("/")]
                if parent_feature
                else []
            )
            no_sel_given = (
                selection_mode is None and selection_name is None and entities is None
            )
            if no_sel_given and (parent_feature is not None or mode == "update"):
                selection: SelectionRef | None = None
            else:
                selection = SelectionRef.from_parts(
                    selection_mode or "all", selection_name, entities
                )
        except ValueError as exc:
            return err_response(str(exc))

        if mode not in {"upsert", "create", "update"}:
            return err_response(f"Unsupported mode '{mode}'. Use 'upsert', 'create', or 'update'.")

        warnings: list[str] = []
        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                phys_entry = state.physics.get(physics_tag)
                if phys_entry is None:
                    return err_response(f"Unknown physics_tag '{physics_tag}'.")

                if selection is not None and not parent_segs:
                    check_faces(state, phys_entry["geom_tag"], dim, selection, inspection_id)

                container: Any = state.pymodel.java.component(state.component_tag).physics(
                    physics_tag
                )
                for seg in parent_segs:
                    existing_sub = {str(t) for t in container.feature().tags()}
                    if seg not in existing_sub:
                        return err_response(
                            f"Unknown parent feature segment '{seg}' in '{parent_feature}' "
                            f"under physics '{physics_tag}'."
                        )
                    container = container.feature(seg)

                existing = {str(t) for t in container.feature().tags()}
                exists_already = feature_tag in existing
                if exists_already and mode == "create":
                    return err_response(
                        f"Feature '{feature_tag}' already exists under '{parent_feature or physics_tag}'."
                    )
                if not exists_already and mode == "update":
                    return err_response(
                        f"Feature '{feature_tag}' does not exist under '{parent_feature or physics_tag}'."
                    )

                if exists_already:
                    feat = container.feature(feature_tag)
                    created = False
                    if feature_type.strip():
                        resolved_type, w_tag = validate_boundary_tag(
                            phys_entry["interface"], feature_type, dim=dim
                        )
                        warnings.extend(w_tag)
                    else:
                        try:
                            resolved_type = str(feat.getType())
                        except Exception:
                            resolved_type = feature_tag
                else:
                    resolved_type, w_tag = validate_boundary_tag(
                        phys_entry["interface"], feature_type, dim=dim
                    )
                    warnings.extend(w_tag)
                    create_dim = -1 if resolved_type == "GlobalEquations" else dim
                    if resolved_type == "GlobalEquations" and dim != -1:
                        warnings.append(
                            "Routed GlobalEquations creation to entity dimension -1 (global) "
                            "for COMSOL 6.4 Java API compatibility."
                        )
                    feat = container.create(feature_tag, resolved_type, create_dim)
                    created = True

                norm_props, w_props = normalize_feature_properties(
                    phys_entry["interface"], resolved_type, properties
                )
                warnings.extend(w_props)
                for val in norm_props.values():
                    warnings.extend(lint_expression(str(val)))

                try:
                    if selection is not None and resolved_type != "GlobalEquations":
                        self._apply_selection(
                            feat, selection.mode, selection.name, selection.entities, jpype
                        )
                    for key, val in norm_props.items():
                        child, prop = boundary_property_target(resolved_type, key)
                        target = feat.feature(child) if child else feat
                        self._set_java_prop(target, prop, val, jpype)
                    observed = None
                    if (
                        not parent_segs
                        and dim == state.dim - 1
                        and selection is not None
                        and selection.mode != "all"
                    ):
                        observed = [int(x) for x in feat.selection().entities(dim)]
                        expected = selection.entities or [
                            int(x)
                            for x in state.pymodel.java.component(state.component_tag)
                            .selection(selection.name)
                            .entities(dim)
                        ]
                        verify_readback(observed, expected)
                except Exception:
                    if created:
                        self._safe_remove(container.feature(), feature_tag)
                    raise

                sub_features: list[dict[str, str]] = []
                try:
                    for st in feat.feature().tags():
                        stag = str(st)
                        try:
                            stype = str(feat.feature(stag).getType())
                        except Exception:
                            stype = "feature"
                        sub_features.append({"tag": stag, "type": stype})
                except Exception:
                    sub_features = []

                sel_dump = selection.model_dump() if selection is not None else None
                bc: dict[str, Any] = {
                    "tag": feature_tag,
                    "type": resolved_type,
                    "dim": dim,
                    "parent_feature": parent_feature,
                    "mode": mode,
                    "updated": not created,
                    "properties": dict(norm_props),
                    "sub_features": sub_features,
                    "selection": sel_dump,
                    "readback_entities": observed,
                }
                replaced = False
                for idx, old in enumerate(phys_entry["boundaries"]):
                    if (
                        old.get("tag") == feature_tag
                        and old.get("parent_feature") == parent_feature
                    ):
                        bc["properties"] = {**old.get("properties", {}), **norm_props}
                        if bc["selection"] is None:
                            bc["selection"] = old.get("selection")
                        if bc["readback_entities"] is None:
                            bc["readback_entities"] = old.get("readback_entities")
                        phys_entry["boundaries"][idx] = bc
                        replaced = True
                        break
                if not replaced:
                    phys_entry["boundaries"].append(bc)

                state.solved = False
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
        except Exception as exc:
            return err_response(
                f"Failed to add boundary '{feature_tag}' ({feature_type}) to '{physics_tag}': {exc}",
                warnings=warnings,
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

        warnings: list[str] = []
        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if any(mp["tag"] == tag for mp in state.multiphysics):
                    return err_response(f"Duplicate coupling tag '{tag}'.")
                coupling, java_type, opts, warnings = resolve_coupling(
                    state.physics, coupling, options, state.geom_tag
                )
                comp = state.pymodel.java.component(state.component_tag)
                if coupling in {
                    "DeformingDomain",
                    "MovingMeshSymmetry",
                    "MovingMeshFixed",
                    "DeformingDomainDeformedGeometry",
                    "PrescribedNormalMeshVelocity",
                    "PrescribedNormalMeshDisplacement",
                }:
                    if any(cf["tag"] == tag for cf in state.common_features):
                        return err_response(f"Duplicate common feature tag '{tag}'.")
                    sel_mode = "entities" if opts.get("entities") else (
                        "named" if opts.get("selection_name") else "all"
                    )
                    sel_name = opts.get("selection_name")
                    sel_ents = opts.get("entities")
                    cf_props = {
                        k: v
                        for k, v in opts.items()
                        if k not in {"entities", "selection_name", "selection_mode"}
                    }
                    with suppress(Exception):
                        comp.defineAllFrames(True)
                    existing_cf = {str(t) for t in comp.common().tags()}
                    created_cf = False
                    try:
                        # COMSOL 6.4 Moving Mesh requires 2-arg comp.common().create(tag, javaType)
                        cf_node = comp.common().create(tag, java_type)
                        created_cf = tag not in existing_cf
                        self._apply_selection(cf_node, sel_mode, sel_name, sel_ents, jpype)
                        for key, val in cf_props.items():
                            self._set_java_prop(cf_node, key, val, jpype)
                        obs_ents = None
                        with suppress(Exception):
                            obs_ents = len(cf_node.selection().entities())
                    except Exception:
                        if created_cf:
                            self._safe_remove(comp.common(), tag)
                        raise
                    cf_entry: dict[str, Any] = {
                        "tag": tag,
                        "coupling": coupling,
                        "type": java_type,
                        "selection_mode": sel_mode,
                        "entities": sel_ents,
                        "selected_entities": obs_ents,
                        "properties": cf_props,
                    }
                    state.common_features.append(cf_entry)
                    state.recorder.record_common_feature(
                        tag,
                        java_type,
                        selection_mode=sel_mode,
                        selection_name=sel_name,
                        entities=sel_ents,
                        properties=cf_props,
                    )
                    state.solved = False
                    return ok_response(
                        {"model_id": model_id, "common_feature": cf_entry},
                        warnings=warnings,
                    )

                if coupling in {"AbsorbingLayer", "PML", "VectorBase"}:
                    if any(cs["tag"] == tag for cs in state.coord_systems):
                        return err_response(f"Duplicate coordinate system tag '{tag}'.")
                    sel_mode = (
                        "entities"
                        if opts.get("entities")
                        else ("named" if opts.get("selection_name") else "all")
                    )
                    sel_name = opts.get("selection_name")
                    sel_ents = opts.get("entities")
                    cs_props = {
                        k: v
                        for k, v in opts.items()
                        if k not in {"entities", "selection_name", "selection_mode"}
                    }
                    existing_cs = {str(t) for t in comp.coordSystem().tags()}
                    created_cs = False
                    try:
                        cs_node = comp.coordSystem().create(tag, state.geom_tag, java_type)
                        created_cs = tag not in existing_cs
                        if sel_mode != "all" or sel_name is not None or sel_ents is not None:
                            self._apply_selection(cs_node, sel_mode, sel_name, sel_ents, jpype)
                        for key, val in cs_props.items():
                            self._set_java_prop(cs_node, key, val, jpype)
                        obs_ents = None
                        with suppress(Exception):
                            obs_ents = len(cs_node.selection().entities())
                    except Exception:
                        if created_cs:
                            self._safe_remove(comp.coordSystem(), tag)
                        raise
                    cs_entry: dict[str, Any] = {
                        "tag": tag,
                        "coupling": coupling,
                        "type": java_type,
                        "selection_mode": sel_mode,
                        "entities": sel_ents,
                        "selected_entities": obs_ents,
                        "properties": cs_props,
                    }
                    state.coord_systems.append(cs_entry)
                    state.recorder.record_coord_system(
                        tag,
                        java_type,
                        selection_mode=sel_mode,
                        selection_name=sel_name,
                        entities=sel_ents,
                        properties=cs_props,
                    )
                    state.solved = False
                    return ok_response(
                        {"model_id": model_id, "coord_system": cs_entry},
                        warnings=warnings,
                    )

                if coupling == "ComponentCoupling":
                    if any(cp["tag"] == tag for cp in state.component_couplings):
                        return err_response(f"Duplicate component coupling tag '{tag}'.")
                    kind = str(opts["kind"])
                    edim = int(opts["entity_dim"])
                    sel_ents = opts.get("entities")
                    sel_mode = "entities" if sel_ents else "all"
                    existing_cp = {str(t) for t in comp.cpl().tags()}
                    created_cp = False
                    try:
                        cp_node = comp.cpl().create(tag, kind, state.geom_tag)
                        created_cp = tag not in existing_cp
                        cp_node.selection().geom(state.geom_tag, edim)
                        self._apply_selection(cp_node, sel_mode, None, sel_ents, jpype)
                    except Exception:
                        if created_cp:
                            self._safe_remove(comp.cpl(), tag)
                        raise
                    cp_entry: dict[str, Any] = {
                        "tag": tag,
                        "kind": kind,
                        "entity_dim": edim,
                        "selection_mode": sel_mode,
                        "entities": sel_ents,
                    }
                    state.component_couplings.append(cp_entry)
                    state.recorder.record_component_coupling(
                        tag,
                        kind,
                        entity_dim=edim,
                        selection_mode=sel_mode,
                        entities=sel_ents,
                    )
                    state.solved = False
                    return ok_response(
                        {"model_id": model_id, "component_coupling": cp_entry},
                        warnings=warnings,
                    )

                entry: dict[str, Any] = {"tag": tag, "coupling": coupling, "options": opts}
                if coupling == "ThermalExpansion":
                    solid_tag = opts["solid_tag"]
                    tref = str(opts.get("Tref", "293.15 [K]"))
                    temp_expr = str(opts.get("temp_expr", "T"))
                    alpha = str(opts["alpha"]) if opts.get("alpha") is not None else None
                    lemm = comp.physics(solid_tag).feature("lemm1")
                    existing = {str(t) for t in lemm.feature().tags()}
                    created = False
                    try:
                        tef = lemm.create(tag, "ThermalExpansion", state.dim)
                        created = tag not in existing
                        tef.set("editModelInputs", jpype.JBoolean(True))
                        tef.set("minput_temperature_src", "userdef")
                        tef.set("minput_temperature", temp_expr)
                        tef.set("minput_strainreferencetemperature_src", "userdef")
                        tef.set("minput_strainreferencetemperature", tref)
                        if alpha is not None:
                            tef.set("alpha_mat", "userdef")
                            tef.set("alpha", alpha)
                    except Exception:
                        if created:
                            self._safe_remove(lemm.feature(), tag)
                        raise

                    state.recorder.record_thermal_expansion(
                        solid_tag=solid_tag,
                        tag=tag,
                        dim=state.dim,
                        tref=tref,
                        temp_expr=temp_expr,
                        alpha=alpha,
                    )
                    warnings.append(
                        "Routed ThermalExpansion via SolidMechanics lemm1 sub-feature "
                        "(COMSOL 6.4 verified)."
                    )
                else:
                    helper_keys = {
                        "deforming_domains",
                        "mesh_symmetry_boundaries",
                        "mesh_fixed_boundaries",
                        "non_deforming_boundaries",
                        "smoothing_type",
                        "entities",
                    }
                    java_opts = {k: v for k, v in opts.items() if k not in helper_keys}
                    mp_entities = opts.get("entities")
                    deforming_domains = opts.get("deforming_domains")
                    mesh_sym_bnds = opts.get("mesh_symmetry_boundaries")
                    mesh_fix_bnds = opts.get("mesh_fixed_boundaries")
                    non_deform_bnds = opts.get("non_deforming_boundaries")
                    smoothing_type = opts.get("smoothing_type")

                    created_helpers: list[str] = []
                    created_mp_helpers: list[str] = []
                    if coupling == "DeformingElectrodeSurface" and (
                        deforming_domains or non_deform_bnds
                    ):
                        with suppress(Exception):
                            comp.defineAllFrames(True)
                        if deforming_domains:
                            ftag = "free_dg1"
                            if ftag not in {str(t) for t in comp.common().tags()}:
                                cf = comp.common().create(ftag, "DeformingDomainDeformedGeometry")
                                created_helpers.append(ftag)
                            else:
                                cf = comp.common(ftag)
                            cf.selection().set(jpype.JArray(jpype.JInt, 1)([int(x) for x in deforming_domains]))
                            dd_props: dict[str, Any] = {}
                            if smoothing_type:
                                cf.set("smoothingType", str(smoothing_type))
                                dd_props["smoothingType"] = str(smoothing_type)
                            state.common_features.append(
                                {
                                    "tag": ftag,
                                    "coupling": "DeformingDomainDeformedGeometry",
                                    "type": "DeformingDomainDeformedGeometry",
                                    "entities": list(deforming_domains),
                                    "selected_entities": len(deforming_domains),
                                    "properties": dd_props,
                                }
                            )
                            state.recorder.record_common_feature(
                                ftag,
                                "DeformingDomainDeformedGeometry",
                                selection_mode="entities",
                                entities=list(deforming_domains),
                                properties=dd_props,
                            )
                        if non_deform_bnds:
                            ntag = "ndbdg1"
                            if ntag not in {str(t) for t in comp.multiphysics().tags()}:
                                nmp = comp.multiphysics().create(
                                    ntag, "NonDeformingBoundaryDeformedGeometry", state.geom_tag
                                )
                                created_mp_helpers.append(ntag)
                            else:
                                nmp = comp.multiphysics(ntag)
                            if "Echem_physics" in java_opts:
                                nmp.set("Echem_physics", str(java_opts["Echem_physics"]))
                            with suppress(Exception):
                                nmp.set("BoundaryCondition", "ZeroNormalDisplacement")
                            nmp.selection().set(jpype.JArray(jpype.JInt, 1)([int(x) for x in non_deform_bnds]))
                            n_entry = {
                                "tag": ntag,
                                "coupling": "NonDeformingBoundary",
                                "java_type": "NonDeformingBoundaryDeformedGeometry",
                                "options": {"Echem_physics": java_opts.get("Echem_physics")},
                                "active": True,
                                "selected_entities": len(non_deform_bnds),
                            }
                            state.multiphysics.append(n_entry)
                            state.recorder.record_coupling(
                                ntag,
                                "NonDeformingBoundaryDeformedGeometry",
                                {"Echem_physics": java_opts.get("Echem_physics"), "BoundaryCondition": "ZeroNormalDisplacement"},
                                entities=list(non_deform_bnds),
                            )
                    if coupling == "ElectromechanicalForces" and (
                        deforming_domains or mesh_sym_bnds or mesh_fix_bnds
                    ):
                        with suppress(Exception):
                            comp.defineAllFrames(True)
                        if deforming_domains:
                            ftag = "free1"
                            if ftag not in {str(t) for t in comp.common().tags()}:
                                cf = comp.common().create(ftag, "DeformingDomain")
                                created_helpers.append(ftag)
                            else:
                                cf = comp.common(ftag)
                            cf.selection().set(jpype.JArray(jpype.JInt, 1)([int(x) for x in deforming_domains]))
                            eme_dd_props: dict[str, Any] = {}
                            if smoothing_type:
                                cf.set("smoothingType", str(smoothing_type))
                                eme_dd_props["smoothingType"] = str(smoothing_type)
                            state.common_features.append(
                                {
                                    "tag": ftag,
                                    "coupling": "DeformingDomain",
                                    "type": "DeformingDomain",
                                    "entities": list(deforming_domains),
                                    "selected_entities": len(deforming_domains),
                                    "properties": eme_dd_props,
                                }
                            )
                            state.recorder.record_common_feature(
                                ftag,
                                "DeformingDomain",
                                selection_mode="entities",
                                entities=list(deforming_domains),
                                properties=eme_dd_props,
                            )
                        if mesh_sym_bnds:
                            stag = "sym_mm1"
                            if stag not in {str(t) for t in comp.common().tags()}:
                                cfs = comp.common().create(stag, "Symmetry")
                                created_helpers.append(stag)
                            else:
                                cfs = comp.common(stag)
                            cfs.selection().set(jpype.JArray(jpype.JInt, 1)([int(x) for x in mesh_sym_bnds]))
                            state.common_features.append(
                                {
                                    "tag": stag,
                                    "coupling": "MovingMeshSymmetry",
                                    "type": "Symmetry",
                                    "entities": list(mesh_sym_bnds),
                                    "selected_entities": len(mesh_sym_bnds),
                                }
                            )
                            state.recorder.record_common_feature(
                                stag,
                                "Symmetry",
                                selection_mode="entities",
                                entities=list(mesh_sym_bnds),
                            )
                        if mesh_fix_bnds:
                            xtag = "fix_mm1"
                            if xtag not in {str(t) for t in comp.common().tags()}:
                                cfx = comp.common().create(xtag, "FixedBoundary")
                                created_helpers.append(xtag)
                            else:
                                cfx = comp.common(xtag)
                            cfx.selection().set(jpype.JArray(jpype.JInt, 1)([int(x) for x in mesh_fix_bnds]))
                            state.common_features.append(
                                {
                                    "tag": xtag,
                                    "coupling": "MovingMeshFixed",
                                    "type": "FixedBoundary",
                                    "entities": list(mesh_fix_bnds),
                                    "selected_entities": len(mesh_fix_bnds),
                                }
                            )
                            state.recorder.record_common_feature(
                                xtag,
                                "FixedBoundary",
                                selection_mode="entities",
                                entities=list(mesh_fix_bnds),
                            )

                    existing = {str(t) for t in comp.multiphysics().tags()}
                    created = False
                    try:
                        mp = comp.multiphysics().create(tag, java_type, state.geom_tag)
                        created = tag not in existing
                        for key, val in java_opts.items():
                            self._set_java_prop(mp, key, val, jpype)
                        if mp_entities and coupling not in {
                            "ElectromechanicalForces",
                            "PiezoelectricEffect",
                            "PiezoelectricEffectTimeExplicit",
                        }:
                            mp.selection().set(
                                jpype.JArray(jpype.JInt, 1)([int(x) for x in mp_entities])
                            )
                        elif not mp_entities and coupling in {
                            "AcousticStructureBoundaryTimeExplicit",
                            "AcousticStructureBoundary",
                        }:
                            # COMSOL 6.4 initializes AcousticStructureBoundaryTimeExplicit with []
                            mp.selection().all()
                        elif mp_entities and coupling in {
                            "ElectromechanicalForces",
                            "PiezoelectricEffect",
                            "PiezoelectricEffectTimeExplicit",
                        }:
                            warnings.append(
                                f"{coupling} automatically derives its domain selection "
                                "from the intersection of its bound physics interfaces; "
                                "skipping manual mp.selection().set()."
                            )
                        keys = tuple(k for k in java_opts if k.endswith("_physics"))
                        observed = read_coupling(mp, keys)
                        for key in keys:
                            actual = observed["options"].get(key)
                            if actual is not None and actual != java_opts[key]:
                                raise ValueError(f"COMSOL did not bind {key} to '{java_opts[key]}'.")
                        entry["options"] = {
                            **{k: v for k, v in opts.items() if k not in keys},
                            **observed["options"],
                        }
                        entry.update(
                            java_type=java_type,
                            active=observed.get("active"),
                            selected_entities=observed["selected_entities"],
                        )
                        if observed.get("partial"):
                            entry["partial"] = True
                            warnings.append("Could not fully read back coupling properties.")
                        if entry["selected_entities"] == 0:
                            warnings.append("Empty coupling selection. Check the domain assignments.")
                    except Exception:
                        if created:
                            self._safe_remove(comp.multiphysics(), tag)
                        for htag in created_helpers:
                            self._safe_remove(comp.common(), htag)
                        for mhtag in created_mp_helpers:
                            self._safe_remove(comp.multiphysics(), mhtag)
                        raise

                    state.recorder.record_coupling(
                        tag,
                        java_type,
                        java_opts,
                        entities=mp_entities,
                        selection_all=(
                            not mp_entities
                            and coupling
                            in {
                                "AcousticStructureBoundaryTimeExplicit",
                                "AcousticStructureBoundary",
                            }
                        ),
                    )

                state.multiphysics.append(entry)
                state.solved = False
        except Exception as exc:
            return err_response(f"Failed to add multiphysics '{tag}' ({coupling}): {exc}")

        return ok_response({"model_id": model_id, "multiphysics": entry}, warnings=warnings)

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
            for spec in local_refinements or []:
                validate_tag(str(spec["tag"]), "local_refinement.tag")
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
        hauto = preset_map.get(preset.lower()) if preset else None
        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.geom_built:
                    return err_response("Geometry must be built before meshing (call geom_build).")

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
                    element_type = "Sweep"
                elif norm_method == "mapped":
                    element_type = "Map"
                else:
                    element_type = (
                        "FreeTet"
                        if state.dim == 3
                        else ("FreeTri" if state.dim == 2 else "Edge")
                    )

                comp = state.pymodel.java.component(state.component_tag)
                existing_meshes = {str(t) for t in comp.mesh().tags()}
                state.invalidate_mesh()
                mesh = (
                    comp.mesh(mesh_tag)
                    if mesh_tag in existing_meshes
                    else comp.mesh().create(mesh_tag)
                )
                size_node = mesh.feature("size")
                if hauto is not None:
                    self._set_java_prop(size_node, "hauto", hauto, jpype)
                if hmax is not None:
                    size_node.set("hmax", hmax)
                if hmin is not None:
                    size_node.set("hmin", hmin)

                for spec in local_refinements or []:
                    ltag = str(spec["tag"])
                    existing_mfeats = {str(t) for t in mesh.feature().tags()}
                    created_loc = False
                    try:
                        loc = mesh.create(ltag, "Size")
                        created_loc = ltag not in existing_mfeats
                        loc.set("hmax", spec["hmax"])
                        if spec.get("selection_name"):
                            loc.selection().named(spec["selection_name"])
                        elif spec.get("entities"):
                            loc.selection().geom(
                                state.geom_tag, int(spec.get("entity_dim", state.dim))
                            )
                            loc.selection().set(
                                jpype.JArray(jpype.JInt, 1)([int(x) for x in spec["entities"]])
                            )
                    except Exception:
                        if created_loc:
                            self._safe_remove(mesh.feature(), ltag)
                        raise

                existing_feats = {str(t) for t in mesh.feature().tags()}
                if norm_method == "swept":
                    if "el1" in existing_feats:
                        self._safe_remove(mesh.feature(), "el1")
                    if resolved_sources:
                        fq = (
                            mesh.feature("fq1")
                            if "fq1" in existing_feats
                            else mesh.create("fq1", "FreeQuad")
                        )
                        fq.selection().geom(state.geom_tag, 2)
                        fq.selection().set(jpype.JArray(jpype.JInt, 1)(resolved_sources))
                    swe = (
                        mesh.feature("swe1")
                        if "swe1" in existing_feats
                        else mesh.create("swe1", "Sweep")
                    )
                    if sweep_layers is not None:
                        swe_subs = {str(t) for t in swe.feature().tags()}
                        dis = (
                            swe.feature("dis1")
                            if "dis1" in swe_subs
                            else swe.create("dis1", "Distribution")
                        )
                        self._set_java_prop(dis, "numelem", int(sweep_layers), jpype)
                elif norm_method == "mapped":
                    if "el1" in existing_feats:
                        self._safe_remove(mesh.feature(), "el1")
                    if "map1" not in existing_feats:
                        mesh.create("map1", "Map")
                else:
                    has_free_mesh = any(
                        str(mesh.feature(t).getType()) == element_type for t in existing_feats
                    )
                    if "el1" not in existing_feats and not has_free_mesh:
                        mesh.create("el1", element_type)
                mesh.run()
                num_elem = int(mesh.getNumElem()) if hasattr(mesh, "getNumElem") else None
                min_qual = float(mesh.getMinQuality()) if hasattr(mesh, "getMinQuality") else None
                mean_qual = (
                    float(mesh.getMeanQuality()) if hasattr(mesh, "getMeanQuality") else None
                )

                state.mesh = {
                    "built": True,
                    "mesh_tag": mesh_tag,
                    "method": norm_method,
                    "preset": preset,
                    "hmax": hmax,
                    "hmin": hmin,
                    "element_type": element_type,
                    "source_faces": resolved_sources,
                    "sweep_layers": sweep_layers,
                    "num_elements": num_elem,
                    "min_quality": min_qual,
                    "mean_quality": mean_qual,
                    "local_refinements": list(local_refinements or []),
                }
                state.recorder.record_mesh(
                    mesh_tag,
                    hmax,
                    hmin,
                    hauto,
                    element_type,
                    local_refinements=local_refinements,
                    method=norm_method,
                    source_faces=resolved_sources,
                    sweep_layers=sweep_layers,
                )
                mesh_snapshot = dict(state.mesh)
        except Exception as exc:
            return err_response(f"Failed to build mesh '{mesh_tag}': {exc}")

        return ok_response(
            {"model_id": model_id, "mesh": mesh_snapshot},
            next_steps=["Call model_preflight_check and then study_solve."],
        )

    @staticmethod
    def _ensure_fully_coupled_solver(j: Any, study_tag: str, jpype: Any) -> None:
        """Switch a study's Stationary solver to FullyCoupled (required for GlobalEquations pull-in)."""
        std = j.study(study_tag)
        try:
            std.createAutoSequences("all")
        except Exception:
            with suppress(Exception):
                std.showAutoSequences("all")
        for sol_tag in list(map(str, j.sol().tags())):
            sol = j.sol(sol_tag)
            try:
                if str(sol.study()) != study_tag:
                    continue
            except Exception:
                continue
            for sf_tag in list(map(str, sol.feature().tags())):
                sf = sol.feature(sf_tag)
                if str(sf.getType()) != "Stationary":
                    continue
                sub_tags = {str(t) for t in sf.feature().tags()}
                if "fc1" not in sub_tags:
                    fc = sf.create("fc1", "FullyCoupled")
                else:
                    fc = sf.feature("fc1")
                fc.active(True)
                with suppress(Exception):
                    fc.set("dtech", "hnlin")
                with suppress(Exception):
                    fc.set("maxiter", jpype.JInt(60))
                if "se1" in sub_tags:
                    with suppress(Exception):
                        sf.feature("se1").active(False)

    @staticmethod
    def _apply_live_auxiliary_sweep(step: Any, sweep: dict[str, Any], jpype: Any) -> None:
        values_str = " ".join(f"{float(v):g}" for v in sweep["values"])
        step.set("useparam", "on")
        step.set("pname", jpype.JArray(jpype.JString, 1)([str(sweep["param"])]))
        step.set("plistarr", jpype.JArray(jpype.JString, 1)([values_str]))
        if sweep.get("unit"):
            step.set("punit", jpype.JArray(jpype.JString, 1)([str(sweep["unit"])]))
        step.set("pcontinuationmode", str(sweep.get("continuation", "last")))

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

        if steps is None:
            if study_type not in STUDY_TYPES:
                return err_response(
                    f"Unsupported study_type '{study_type}'.",
                    data={"supported_studies": sorted(STUDY_TYPES.keys())},
                )
            raw_steps: list[dict[str, Any]] | None = None
        else:
            step_specs: list[dict[str, Any]] = []
            for idx, item in enumerate(steps, start=1):
                try:
                    stag = validate_tag(str(item.get("tag") or f"step{idx}"), "study_step.tag")
                except ValueError as exc:
                    return err_response(str(exc))
                stype = str(item.get("type", study_type))
                if stype not in STUDY_TYPES:
                    return err_response(
                        f"Unsupported study_type '{stype}'.",
                        data={"supported_studies": sorted(STUDY_TYPES.keys())},
                    )
                sparams = dict(item.get("params") or {})
                if (
                    geometric_nonlinearity is not None
                    and stype in {"Stationary", "Transient"}
                    and "geometricNonlinearity" not in sparams
                ):
                    sparams["geometricNonlinearity"] = bool(geometric_nonlinearity)
                step_entry: dict[str, Any] = {
                    "tag": stag,
                    "type": stype,
                    "params": sparams,
                }
                if item.get("auxiliary_sweep") is not None:
                    step_entry["auxiliary_sweep"] = dict(item["auxiliary_sweep"])
                step_specs.append(step_entry)
            if not step_specs:
                return err_response("'steps' cannot be empty when provided.")
            raw_steps = step_specs

        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.mesh.get("built"):
                    return err_response("Mesh must be built before solving (call mesh_build).")

                j = state.pymodel.java
                defined_params = set(state.params.keys())
                with suppress(Exception):
                    defined_params.update(str(p) for p in j.param().varnames())

                norm_top_sweep: dict[str, Any] | None = None
                if raw_steps is None:
                    if auxiliary_sweep is not None:
                        norm_top_sweep = normalize_auxiliary_sweep(
                            study_type, auxiliary_sweep, defined_params
                        )
                else:
                    last_stat_idx = max(
                        (i for i, s in enumerate(raw_steps) if s["type"] == "Stationary"),
                        default=-1,
                    )
                    if auxiliary_sweep is not None and not any(
                        "auxiliary_sweep" in s for s in raw_steps
                    ):
                        if last_stat_idx < 0:
                            return err_response(
                                "auxiliary_sweep requires at least one Stationary step in 'steps'."
                            )
                        raw_steps[last_stat_idx]["auxiliary_sweep"] = dict(auxiliary_sweep)
                    elif auxiliary_sweep is not None:
                        norm_top_sweep = normalize_auxiliary_sweep(
                            "Stationary", auxiliary_sweep, defined_params
                        )
                    for spec in raw_steps:
                        if "auxiliary_sweep" in spec:
                            spec["auxiliary_sweep"] = normalize_auxiliary_sweep(
                                spec["type"], spec["auxiliary_sweep"], defined_params
                            )
                            norm_top_sweep = spec["auxiliary_sweep"]

                # COMSOL can remap selections when the geometry is rebuilt.
                for physics in state.physics.values():
                    for bc in physics["boundaries"]:
                        if bc.get("readback_entities") and not bc.get("parent_feature"):
                            node = j.component(state.component_tag).physics(physics["tag"])
                            current = node.feature(bc["tag"]).selection().entities(bc["dim"])
                            verify_readback([int(x) for x in current], bc["readback_entities"])

                prev_had_sweep = any(
                    s.get("study_tag") == study_tag and s.get("auxiliary_sweep") is not None
                    for s in state.studies
                )

                if raw_steps is None:
                    java_type = ScriptRecorder.study_step_type(study_type)
                    if study_tag in map(str, j.study().tags()):
                        std = j.study(study_tag)
                    else:
                        std = j.study().create(study_tag)
                        std.label(study_tag)
                    step_tags = list(map(str, std.feature().tags()))
                    if len(step_tags) > 1:
                        return err_response(
                            f"Study '{study_tag}' has multiple steps {step_tags}. Use a new study_tag."
                        )
                    if step_tags:
                        step = std.feature(step_tags[0])
                        current_type = str(step.getType())
                        if current_type != java_type or not step.isActive():
                            return err_response(
                                f"Study '{study_tag}' step '{step_tags[0]}' ({current_type}) "
                                f"must be an active {java_type} step. Use a new study_tag."
                            )

                    study_node = next(
                        (node for node in state.pymodel / "studies" if node.tag() == study_tag), None
                    )
                    if study_node is None:
                        return err_response(f"Cannot resolve study '{study_tag}' in MPh.")
                    state.solved = False
                    if not step_tags:
                        step = std.create("step1", java_type)
                    for key, val in effective_step_params.items():
                        if key == "fully_coupled":
                            continue
                        self._set_java_prop(step, key, val, jpype)
                    if norm_top_sweep is not None:
                        self._apply_live_auxiliary_sweep(step, norm_top_sweep, jpype)
                    elif prev_had_sweep and "useparam" not in effective_step_params:
                        step.set("useparam", "off")
                    if effective_step_params.get("fully_coupled"):
                        self._ensure_fully_coupled_solver(j, study_tag, jpype)
                        std.run()
                    else:
                        state.pymodel.solve(study_node)

                    entry: dict[str, Any] = {
                        "study_tag": study_tag,
                        "study_type": study_type,
                        "step_params": dict(effective_step_params),
                    }
                    if norm_top_sweep is not None:
                        entry["auxiliary_sweep"] = norm_top_sweep
                    state.studies.append(entry)
                    state.solved = True
                    state.recorder.record_study_solve(
                        study_tag, study_type, effective_step_params, auxiliary_sweep=norm_top_sweep
                    )
                    resp: dict[str, Any] = {
                        "model_id": model_id,
                        "study_tag": study_tag,
                        "study_type": study_type,
                        "solved": True,
                        "backend": "live",
                    }
                    if norm_top_sweep is not None:
                        resp["auxiliary_sweep"] = norm_top_sweep
                        resp["num_solutions"] = len(norm_top_sweep["values"])
                    return ok_response(
                        resp,
                        next_steps=["Inspect fields via field_evaluate or export via result_export."],
                    )

                if study_tag in map(str, j.study().tags()):
                    std = j.study(study_tag)
                else:
                    std = j.study().create(study_tag)
                    std.label(study_tag)

                desired_sig = [
                    (s["tag"], ScriptRecorder.study_step_type(s["type"])) for s in raw_steps
                ]
                existing_step_tags = [str(t) for t in std.feature().tags()]
                existing_sig: list[tuple[str, str]] = []
                for estag in existing_step_tags:
                    try:
                        estype = str(std.feature(estag).getType())
                    except Exception:
                        estype = ""
                    existing_sig.append((estag, estype))

                if existing_sig and existing_sig != desired_sig:
                    for estag in existing_step_tags:
                        self._safe_remove(std.feature(), estag)

                study_node = next(
                    (node for node in state.pymodel / "studies" if node.tag() == study_tag), None
                )
                if study_node is None:
                    return err_response(f"Cannot resolve study '{study_tag}' in MPh.")

                state.solved = False
                current_tags = {str(t) for t in std.feature().tags()}
                for spec in raw_steps:
                    stag = spec["tag"]
                    jtype = ScriptRecorder.study_step_type(spec["type"])
                    step = std.feature(stag) if stag in current_tags else std.create(stag, jtype)
                    current_tags.add(stag)
                    for key, val in spec["params"].items():
                        self._set_java_prop(step, key, val, jpype)
                    if "auxiliary_sweep" in spec:
                        self._apply_live_auxiliary_sweep(step, spec["auxiliary_sweep"], jpype)
                    elif prev_had_sweep and spec["type"] == "Stationary" and "useparam" not in spec["params"]:
                        step.set("useparam", "off")

                state.pymodel.solve(study_node)

                multi_entry: dict[str, Any] = {
                    "study_tag": study_tag,
                    "study_type": raw_steps[-1]["type"],
                    "step_params": dict(raw_steps[-1]["params"]),
                    "steps": raw_steps,
                }
                if norm_top_sweep is not None:
                    multi_entry["auxiliary_sweep"] = norm_top_sweep
                state.studies.append(multi_entry)
                state.solved = True
                state.recorder.record_study_solve(
                    study_tag,
                    study_type,
                    step_params,
                    steps=raw_steps,
                    auxiliary_sweep=norm_top_sweep,
                )
        except Exception as exc:
            return err_response(f"COMSOL study_solve failed for '{study_tag}': {exc}")

        multi_resp: dict[str, Any] = {
            "model_id": model_id,
            "study_tag": study_tag,
            "study_type": raw_steps[-1]["type"],
            "steps": raw_steps,
            "solved": True,
            "backend": "live",
        }
        if norm_top_sweep is not None:
            multi_resp["auxiliary_sweep"] = norm_top_sweep
            multi_resp["num_solutions"] = len(norm_top_sweep["values"])
        return ok_response(
            multi_resp,
            next_steps=[
                "Inspect fields via field_evaluate, integrate via field_integrate, or export via result_export."
            ],
        )

    def _extract_coords_and_values_locked(
        self,
        state: _LiveModelState,
        expr: str,
        unit: str | None,
        dataset_tag: str | None,
        solution_index: int | None,
    ) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
        last = state.studies[-1] if state.studies else {}
        # Study order in a reopened file does not tell us which study ran last.
        latest = last.get("study_tag") if last.get("study_type") != "loaded" else None
        dataset = select_dataset(state.pymodel, dataset_tag, latest)
        coords, vals = evaluate_nodes(
            state.pymodel, state.dim, dataset, expr, unit, solution_index
        )
        index = solution_index or (vals.shape[0] if vals.ndim == 2 else 1)
        return coords, vals, {**dataset.describe(), "solution_index": index}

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
                coords, vals, source = self._extract_coords_and_values_locked(
                    state, expr, unit, dataset_tag, solution_index
                )
                fingerprint = model_tree_fingerprint(state.to_tree())
            result = compute_field_stats_and_probes(coords, vals, points=points, stats_only=stats_only)
        except Exception as exc:
            return err_response(f"Failed to evaluate expression '{expr}': {exc}")

        result.update(source)
        result.update(
            {
                "model_id": model_id,
                "expr": expr,
                "unit": unit,
                "backend": "live",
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

        int_types = {1: "IntLine", 2: "IntSurface", 3: "IntVolume"}
        av_types = {1: "AvLine", 2: "AvSurface", 3: "AvVolume"}
        max_types = {1: "MaxLine", 2: "MaxSurface", 3: "MaxVolume"}
        min_types = {1: "MinLine", 2: "MinSurface", 3: "MinVolume"}

        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.solved:
                    return err_response("Model has not been solved yet (call study_solve first).")

                edim = entity_dim if entity_dim is not None else max(state.dim - 1, 0)
                if op == "global":
                    num_type = "EvalGlobal"
                elif op == "point":
                    num_type = "EvalPoint"
                    edim = 0
                elif op == "integral":
                    if edim not in int_types:
                        return err_response(
                            f"Integral requires entity_dim 1, 2, or 3 (got {edim})."
                        )
                    num_type = int_types[edim]
                elif op == "average":
                    if edim not in av_types:
                        return err_response(
                            f"Average requires entity_dim 1, 2, or 3 (got {edim})."
                        )
                    num_type = av_types[edim]
                elif op == "max":
                    if edim not in max_types:
                        return err_response(
                            f"Max requires entity_dim 1, 2, or 3 (got {edim})."
                        )
                    num_type = max_types[edim]
                else:
                    if edim not in min_types:
                        return err_response(
                            f"Min requires entity_dim 1, 2, or 3 (got {edim})."
                        )
                    num_type = min_types[edim]

                last = state.studies[-1] if state.studies else {}
                latest = last.get("study_tag") if last.get("study_type") != "loaded" else None
                dataset = select_dataset(state.pymodel, dataset_tag, latest)

                j = state.pymodel.java
                if solution_index is not None:
                    if type(solution_index) is not int or solution_index < 1:
                        return err_response("solution_index must be a positive integer (1-based).")
                    sol_count: int | None = None
                    with suppress(Exception):
                        sol_count = len(
                            j.sol(dataset.solution_tag).getSolutioninfo().getSolnum(1, True)
                        )
                    if sol_count is not None and solution_index > sol_count:
                        return err_response(
                            f"solution_index {solution_index} is out of range (1..{sol_count})."
                        )

                num_container = j.result().numerical()
                tmp_tag = f"_mcp_num_{uuid.uuid4().hex[:8]}"
                num_node = num_container.create(tmp_tag, num_type)
                try:
                    with suppress(Exception):
                        num_node.set("data", dataset.dataset_tag)
                    if solution_index is not None:
                        with suppress(Exception):
                            num_node.set("innerinput", "manual")
                            num_node.set("solnum", jpype.JArray(jpype.JInt, 1)([solution_index]))
                    if op != "global":
                        self._apply_selection(
                            num_node, selection.mode, selection.name, selection.entities, jpype
                        )
                    num_node.set("expr", jpype.JArray(jpype.JString, 1)([expr]))
                    if unit:
                        num_node.set("unit", jpype.JArray(jpype.JString, 1)([unit]))
                    raw_real = num_node.getReal()
                    flat_vals = [float(v) for row in raw_real for v in row]
                finally:
                    self._safe_remove(num_container, tmp_tag)

                fingerprint = model_tree_fingerprint(state.to_tree())
        except Exception as exc:
            return err_response(f"Failed to {op} expression '{expr}': {exc}")

        if not flat_vals:
            return err_response(
                f"Numerical {op} ({num_type}) for '{expr}' returned no values; check selection and entity_dim."
            )

        return ok_response(
            {
                **dataset.describe(),
                "solution_index": solution_index or len(flat_vals),
                "model_id": model_id,
                "expr": expr,
                "operation": op,
                "entity_dim": edim,
                "num_type": num_type,
                "unit": unit,
                "value": flat_vals[-1],
                "values": flat_vals,
                "backend": "live",
                "model_fingerprint": fingerprint,
            }
        )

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
        if fmt_lower not in {"png", "csv", "native_png"}:
            return err_response(
                f"Unsupported export format '{fmt}'. Use 'png', 'csv', or 'native_png'."
            )

        suffix = ".png" if fmt_lower == "native_png" else f".{fmt_lower}"
        try:
            validated_out = validate_file_path(
                output_path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={suffix},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        if fmt_lower == "native_png":
            try:
                _, jpype = self._import_comsol()
                with self._lock:
                    state = self._models.get(model_id)
                    if state is None:
                        return self._missing_model(model_id)
                    if not state.solved:
                        return err_response(
                            "Model has not been solved yet (call study_solve first)."
                        )
                    last = state.studies[-1] if state.studies else {}
                    latest = last.get("study_tag") if last.get("study_type") != "loaded" else None
                    dataset = select_dataset(state.pymodel, dataset_tag, latest)
                    info = export_native_comsol_png(
                        state.pymodel,
                        validated_out,
                        expr=expr,
                        unit=unit,
                        dataset_tag=dataset.dataset_tag,
                        dim=state.dim,
                        axisymmetric=state.axisymmetric,
                        solution_index=solution_index,
                        plot_group=plot_group,
                        colormap=colormap,
                        title=title,
                        revolve_2d=revolve_2d,
                        contour_expr=contour_expr,
                        streamline_expr=streamline_expr,
                        deform_expr=deform_expr,
                        mesh_overlay=mesh_overlay,
                        domain_selection=domain_selection,
                        geom_tag=state.geom_tag,
                        width=width,
                        height=height,
                        jpype=jpype,
                    )
                    source = {**dataset.describe(), "solution_index": solution_index}
            except Exception as exc:
                return err_response(f"Failed native COMSOL PNG export for '{expr}': {exc}")
            info.update({"model_id": model_id, "expr": expr, "backend": "live", **source})
            return ok_response(info)

        try:
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.solved:
                    return err_response("Model has not been solved yet (call study_solve first).")
                coords, vals, source = self._extract_coords_and_values_locked(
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

        info.update({"model_id": model_id, "expr": expr, "backend": "live", **source})
        return ok_response(info)

    def shutdown(self) -> None:
        with self._lock:
            if self._client is not None:
                for state in list(self._models.values()):
                    try:
                        self._client.remove(state.pymodel)
                    except Exception:
                        pass
                self._models.clear()
                try:
                    if hasattr(self._client, "disconnect"):
                        self._client.disconnect()
                    elif hasattr(self._client, "clear"):
                        self._client.clear()
                except Exception:
                    pass
                finally:
                    self._client = None
