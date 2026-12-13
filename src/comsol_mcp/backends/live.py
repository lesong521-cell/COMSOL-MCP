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

from comsol_mcp.backends.base_state import BaseModelState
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
    STUDY_TYPES,
    boundary_property_target,
    get_material_preset,
    material_property_groups,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.models import SelectionRef, err_response, ok_response
from comsol_mcp.security import CAD_IMPORT_SUFFIXES, validate_file_path, validate_tag
from comsol_mcp.spatial import classify_boundaries
from comsol_mcp.versions import release_line, verify_runtime


@dataclass
class _LiveModelState(BaseModelState):
    pymodel: Any = None


def _measure_faces(
    geom: Any, state: BaseModelState, bounds: list[float], jpype: Any, start: int, stop: int,
) -> list[dict[str, Any]]:
    measure = geom.measureFinal()
    measure.selection().geom(state.geom_tag, state.dim - 1)
    raw = []
    for bid in range(start + 1, stop + 1):
        measure.selection().set(jpype.JArray(jpype.JInt, 1)([bid]))
        raw.append({
            "id": bid, "bbox": [float(v) for v in measure.getBoundingBox()],
            "measure": float(measure.getVolume()),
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
        if self.config.comsol_port is not None:
            self.config = replace(self.config, session="client-server")
        self._lock = threading.RLock()
        self._client: Any | None = None
        self._comsol_version = self.config.comsol_version
        self._runtime_version: str | None = None
        self._models: dict[str, _LiveModelState] = {}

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
            if self.config.comsol_port is not None:
                client = mph.Client(
                    port=self.config.comsol_port,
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
                if self.config.comsol_port is not None:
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
            if value and all(isinstance(v, bool) for v in value):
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
    ) -> dict[str, Any]:
        try:
            component_tag = validate_tag(component_tag, "component_tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        try:
            with self._lock:
                client = self._ensure_client()
                pymodel = client.create(name)
                j = pymodel.java
                comp = j.component().create(component_tag, True)
                comp.geom().create(geom_tag, dim)

                model_id = f"live_{uuid.uuid4().hex[:8]}"
                recorder = ScriptRecorder(
                    model_name=name,
                    dim=dim,
                    component_tag=component_tag,
                    geom_tag=geom_tag,
                    session_mode=self.config.session,
                    cores=self.config.cores,
                    comsol_version=str(client.version),
                )
                self._models[model_id] = _LiveModelState(
                    model_id=model_id,
                    name=name,
                    dim=dim,
                    component_tag=component_tag,
                    geom_tag=geom_tag,
                    pymodel=pymodel,
                    recorder=recorder,
                )
        except Exception as exc:
            return err_response(f"Failed to create model '{name}': {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "name": name,
                "dim": dim,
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
                    geom_built=bool(geom_tags),
                    bounds=bounds,
                    materials=materials,
                    physics=physics_map,
                    multiphysics=couplings,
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
                boundary_catalog: list[dict[str, Any]] = []
                truncated = counts["boundaries"] > 64
                if state.dim in (2, 3) and 0 < counts["boundaries"] <= 64:
                    try:
                        boundary_catalog = _measure_faces(
                            geom, state, bounds, jpype, 0, counts["boundaries"]
                        )
                    except Exception:
                        boundary_catalog = []

                state.geom_built = True
                state.bounds = bounds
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
        properties: dict[str, str],
        preset: str | None = None,
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        merged: dict[str, str] = {}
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
                    self._apply_selection(
                        mat, selection.mode, selection.name, selection.entities, jpype
                    )
                    for group, values in material_property_groups(merged).items():
                        if group != "def":
                            mat.propertyGroup().create(group, "Refractive index")
                        grp = mat.propertyGroup(group)
                        for key, val in values.items():
                            grp.set(key, str(val))
                except Exception:
                    if created:
                        self._safe_remove(comp.material(), tag)
                    raise

                entry = {
                    "tag": tag,
                    "label": label,
                    "properties": merged,
                    "selection": selection.model_dump(),
                }
                state.materials.append(entry)
                state.solved = False
                state.recorder.record_material(
                    tag, label, merged, selection.mode, selection.name, selection.entities
                )
        except Exception as exc:
            return err_response(f"Failed to define material '{tag}': {exc}")

        return ok_response({"model_id": model_id, "material": entry})

    def physics_add(
        self,
        model_id: str,
        tag: str,
        interface: str,
        geom_tag: str = "geom1",
    ) -> dict[str, Any]:
        try:
            tag = validate_tag(tag, "tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))

        resolved, warnings, errors = validate_physics_tag(
            interface, session_mode=self.config.session, comsol_version=self._comsol_version
        )
        if errors:
            return err_response(errors, warnings=warnings)
        try:
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                comp = state.pymodel.java.component(state.component_tag)
                comp.physics().create(tag, resolved, geom_tag)
                entry = {
                    "tag": tag,
                    "interface": resolved,
                    "geom_tag": geom_tag,
                    "boundaries": [],
                }
                state.physics[tag] = entry
                state.solved = False
                state.recorder.record_physics(tag, resolved, geom_tag)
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
        self, model_id: str, offset: int = 0, limit: int = 64,
        position: str | None = None, expected_count: int | None = None,
        expected_measure: float | None = None,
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
                    state, int(geom.getNBoundaries()),
                    lambda a, b: _measure_faces(geom, state, bounds, jpype, a, b),
                    offset, limit, position, expected_count, expected_measure,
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
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        inspection_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            physics_tag = validate_tag(physics_tag, "physics_tag")
            feature_tag = validate_tag(feature_tag, "feature_tag")
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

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

                check_faces(state, phys_entry["geom_tag"], dim, selection, inspection_id)
                resolved_type, warnings = validate_boundary_tag(
                    phys_entry["interface"], feature_type
                )
                for val in properties.values():
                    warnings.extend(lint_expression(str(val)))

                phys = state.pymodel.java.component(state.component_tag).physics(physics_tag)
                existing = {str(t) for t in phys.feature().tags()}
                created = False
                try:
                    feat = phys.create(feature_tag, resolved_type, dim)
                    created = feature_tag not in existing
                    self._apply_selection(
                        feat, selection.mode, selection.name, selection.entities, jpype
                    )
                    for key, val in properties.items():
                        child, prop = boundary_property_target(resolved_type, key)
                        target = feat.feature(child) if child else feat
                        self._set_java_prop(target, prop, val, jpype)
                    observed = None
                    if dim == state.dim - 1 and selection.mode != "all":
                        observed = [int(x) for x in feat.selection().entities(dim)]
                        expected = selection.entities or [
                            int(x) for x in state.pymodel.java.component(state.component_tag)
                            .selection(selection.name).entities(dim)
                        ]
                        verify_readback(observed, expected)
                except Exception:
                    if created:
                        self._safe_remove(phys.feature(), feature_tag)
                    raise

                bc = {
                    "tag": feature_tag,
                    "type": resolved_type,
                    "dim": dim,
                    "properties": dict(properties),
                    "selection": selection.model_dump(),
                }
                bc["readback_entities"] = observed
                phys_entry["boundaries"].append(bc)
                state.solved = False
                state.recorder.record_boundary(
                    physics_tag,
                    feature_tag,
                    resolved_type,
                    dim,
                    properties,
                    selection.mode,
                    selection.name,
                    selection.entities,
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
                entry: dict[str, Any] = {"tag": tag, "coupling": coupling, "options": opts}
                comp = state.pymodel.java.component(state.component_tag)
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
                    existing = {str(t) for t in comp.multiphysics().tags()}
                    created = False
                    try:
                        mp = comp.multiphysics().create(tag, java_type, state.geom_tag)
                        created = tag not in existing
                        for key, val in opts.items():
                            self._set_java_prop(mp, key, val, jpype)
                        keys = tuple(k for k in opts if k.endswith("_physics"))
                        observed = read_coupling(mp, keys)
                        for key in keys:
                            actual = observed["options"].get(key)
                            if actual is not None and actual != opts[key]:
                                raise ValueError(f"COMSOL did not bind {key} to '{opts[key]}'.")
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
                        raise

                    state.recorder.record_coupling(tag, java_type, opts)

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
    ) -> dict[str, Any]:
        try:
            mesh_tag = validate_tag(mesh_tag, "mesh_tag")
            for spec in local_refinements or []:
                validate_tag(str(spec["tag"]), "local_refinement.tag")
        except ValueError as exc:
            return err_response(str(exc))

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

                element_type = "FreeTet" if state.dim == 3 else "FreeTri"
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
                            loc.selection().set(
                                jpype.JArray(jpype.JInt, 1)([int(x) for x in spec["entities"]])
                            )
                    except Exception:
                        if created_loc:
                            self._safe_remove(mesh.feature(), ltag)
                        raise

                existing_feats = {str(t) for t in mesh.feature().tags()}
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
                    "preset": preset,
                    "hmax": hmax,
                    "hmin": hmin,
                    "element_type": element_type,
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
                )
                mesh_snapshot = dict(state.mesh)
        except Exception as exc:
            return err_response(f"Failed to build mesh '{mesh_tag}': {exc}")

        return ok_response(
            {"model_id": model_id, "mesh": mesh_snapshot},
            next_steps=["Call model_preflight_check and then study_solve."],
        )

    def study_solve(
        self,
        model_id: str,
        study_tag: str = "std1",
        study_type: str = "Stationary",
        step_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            study_tag = validate_tag(study_tag, "study_tag")
        except ValueError as exc:
            return err_response(str(exc))

        if study_type not in STUDY_TYPES:
            return err_response(
                f"Unsupported study_type '{study_type}'.",
                data={"supported_studies": sorted(STUDY_TYPES.keys())},
            )

        try:
            _, jpype = self._import_comsol()
            with self._lock:
                state = self._models.get(model_id)
                if state is None:
                    return self._missing_model(model_id)
                if not state.mesh.get("built"):
                    return err_response("Mesh must be built before solving (call mesh_build).")

                j = state.pymodel.java
                # COMSOL can remap selections when the geometry is rebuilt.
                for physics in state.physics.values():
                    for bc in physics["boundaries"]:
                        if bc.get("readback_entities"):
                            node = j.component(state.component_tag).physics(physics["tag"])
                            current = node.feature(bc["tag"]).selection().entities(bc["dim"])
                            verify_readback([int(x) for x in current], bc["readback_entities"])
                java_type = ScriptRecorder.study_step_type(study_type)
                if study_tag in map(str, j.study().tags()):
                    std = j.study(study_tag)
                else:
                    std = j.study().create(study_tag)
                    std.label(study_tag)
                # A study runs its entire sequence. Never append a second step
                # to an imported study or silently solve a different problem.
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

                # MPh resolves string arguments by label. Match the actual node
                # by tag so existing labels (including slashes) remain intact.
                study_node = next(
                    (node for node in state.pymodel / "studies" if node.tag() == study_tag), None
                )
                if study_node is None:
                    return err_response(f"Cannot resolve study '{study_tag}' in MPh.")
                state.solved = False
                if not step_tags:
                    step = std.create("step1", java_type)
                for key, val in (step_params or {}).items():
                    self._set_java_prop(step, key, val, jpype)
                state.pymodel.solve(study_node)

                entry = {
                    "study_tag": study_tag,
                    "study_type": study_type,
                    "step_params": dict(step_params or {}),
                }
                state.studies.append(entry)
                state.solved = True
                state.recorder.record_study_solve(study_tag, study_type, step_params)
        except Exception as exc:
            return err_response(f"COMSOL study_solve failed for '{study_tag}': {exc}")

        return ok_response(
            {
                "model_id": model_id,
                "study_tag": study_tag,
                "study_type": study_type,
                "solved": True,
                "backend": "live",
            },
            next_steps=["Inspect fields via field_evaluate or export via result_export."],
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
    ) -> dict[str, Any]:
        fmt_lower = fmt.strip().lower()
        if fmt_lower not in {"png", "csv"}:
            return err_response(f"Unsupported export format '{fmt}'. Use 'png' or 'csv'.")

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
