"""Deterministic in-memory MockBackend for offline testing and Dry-Run modeling."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

import numpy as np

from comsol_mcp.backends.base_state import BaseModelState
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
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.models import SelectionRef, err_response, ok_response
from comsol_mcp.security import CAD_IMPORT_SUFFIXES, validate_file_path, validate_tag
from comsol_mcp.spatial import synthesize_mock_boundaries


@dataclass
class _MockModelState(BaseModelState):
    pass


class MockBackend:
    """Offline COMSOL simulator generating deterministic fields, PNGs, CSVs, and Python code."""

    def __init__(self, config: ComsolMcpConfig | None = None) -> None:
        self.config = config or ComsolMcpConfig(backend="mock")
        self._models: dict[str, _MockModelState] = {}

    def _get(self, model_id: str) -> _MockModelState | None:
        return self._models.get(model_id)

    def _missing_model(self, model_id: str) -> dict[str, Any]:
        return err_response(
            f"Unknown model_id '{model_id}'.",
            next_steps=["Call model_create or model_manage(action='list') to see open models."],
        )

    def doctor(self, check_live: bool = False) -> dict[str, Any]:
        warnings = []
        selected = self.config.comsol_version or "6.4"
        if self.config.session == "stand-alone" and selected == "6.4":
            warnings.append(
                "Session is set to 'stand-alone'; COMSOL 6.4 HeatTransfer crashes in stand-alone "
                "mode. Prefer 'client-server'."
            )
        return ok_response(
            {
                "backend": "mock",
                "session": self.config.session,
                "comsol_host": self.config.comsol_host,
                "comsol_port": self.config.comsol_port,
                "workspace_dir": (
                    str(self.config.workspace_dir) if self.config.workspace_dir else None
                ),
                "requested_version": self.config.comsol_version or "auto",
                "selected_version": selected,
                "comsol_version": f"{selected} (mocked)",
                "live_connected": False,
                "check_live_requested": check_live,
                "licensed_modules_count": None,
                "open_models": len(self._models),
            },
            warnings=warnings,
            next_steps=["Call model_create to start a Dry-Run simulation model."],
        )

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

        model_id = f"mock_{uuid.uuid4().hex[:8]}"
        recorder = ScriptRecorder(
            model_name=name,
            dim=dim,
            component_tag=component_tag,
            geom_tag=geom_tag,
            session_mode=self.config.session,
            cores=self.config.cores,
            comsol_version=self.config.comsol_version,
        )
        self._models[model_id] = _MockModelState(
            model_id=model_id,
            name=name,
            dim=dim,
            component_tag=component_tag,
            geom_tag=geom_tag,
            recorder=recorder,
            bounds=[0.0, 0.1, 0.0, 0.1] if dim == 2 else [0.0, 0.1, 0.0, 0.1, 0.0, 0.1],
        )
        return ok_response(
            {
                "model_id": model_id,
                "name": name,
                "dim": dim,
                "component_tag": component_tag,
                "geom_tag": geom_tag,
                "backend": "mock",
            },
            next_steps=["Set parameters with param_set or add geometry via geom_add_primitive."],
        )

    def model_open(self, path: str, name: str | None = None) -> dict[str, Any]:
        try:
            target = validate_file_path(
                path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={".mph", ".py"},
                must_exist=True,
            )
        except (ValueError, PermissionError, FileNotFoundError) as exc:
            return err_response(str(exc))

        model_name = name or target.stem
        model_id = f"mock_{uuid.uuid4().hex[:8]}"
        recorder = ScriptRecorder(
            model_name=model_name,
            dim=3,
            component_tag="comp1",
            geom_tag="geom1",
            session_mode=self.config.session,
            cores=self.config.cores,
            comsol_version=self.config.comsol_version,
            loaded_from=str(target),
        )
        self._models[model_id] = _MockModelState(
            model_id=model_id,
            name=model_name,
            dim=3,
            component_tag="comp1",
            geom_tag="geom1",
            recorder=recorder,
            geom_built=True,
            bounds=[0.0, 0.1, 0.0, 0.1, 0.0, 0.1],
            mesh={"built": True, "mesh_tag": "mesh1", "num_elements": 1240},
            solved=True,
        )
        return ok_response(
            {
                "model_id": model_id,
                "name": model_name,
                "opened_from": str(target),
                "mesh_built": True,
                "solved": True,
                "backend": "mock",
            },
            warnings=["MockBackend simulates a loaded solved model without reading binary .mph."],
        )

    def model_save(self, model_id: str, path: str) -> dict[str, Any]:
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        try:
            out = validate_file_path(
                path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={".mph", ".py"},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        out.parent.mkdir(parents=True, exist_ok=True)
        backup_path = backup_existing_file(out)
        out.write_text(
            f"# Mock COMSOL model placeholder for {state.name}\n" + state.recorder.render(),
            encoding="utf-8",
        )
        save_data: dict[str, Any] = {
            "model_id": model_id,
            "saved_path": str(out),
            "sha256": file_sha256(out),
            "backend": "mock",
        }
        if backup_path is not None:
            save_data["backup_path"] = str(backup_path)
        return ok_response(
            save_data,
            warnings=["MockBackend wrote a dry-run placeholder file instead of binary .mph."],
        )

    def model_export_java(self, model_id: str, path: str) -> dict[str, Any]:
        if model_id not in self._models:
            return self._missing_model(model_id)
        return err_response(
            "Native Java export requires the live COMSOL backend.",
            next_steps=["Use model_manage(action='export_script') for a Python script in Mock mode."],
        )

    def model_close(self, model_id: str) -> dict[str, Any]:
        if model_id not in self._models:
            return self._missing_model(model_id)
        del self._models[model_id]
        return ok_response({"model_id": model_id, "closed": True})

    def model_list(self) -> dict[str, Any]:
        items = [m.to_summary() for m in self._models.values()]
        return ok_response({"models": items, "count": len(items)})

    def get_model_tree(self, model_id: str) -> dict[str, Any]:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return state.to_tree()

    def model_inspect(self, model_id: str) -> dict[str, Any]:
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        tree = state.to_tree()
        tree["solution_datasets"] = [self._dataset(state)] if state.solved else []
        return ok_response({"tree": tree})

    @staticmethod
    def _dataset(state: _MockModelState) -> dict[str, str]:
        study = state.studies[-1]["study_tag"] if state.studies else "std1"
        return {"dataset_tag": "dset1", "solution_tag": "sol1", "study_tag": study}

    @staticmethod
    def _check_source(dataset_tag: str | None, solution_index: int | None) -> None:
        if dataset_tag not in (None, "dset1") or (
            solution_index is not None and (type(solution_index) is not int or solution_index != 1)
        ):
            raise ValueError("Mock supplies only dataset_tag='dset1' and solution_index=1.")

    def get_model_script(self, model_id: str) -> str:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return state.recorder.render()

    def model_export_script(self, model_id: str) -> dict[str, Any]:
        if model_id not in self._models:
            return self._missing_model(model_id)
        return ok_response(
            {"model_id": model_id, "script": self.get_model_script(model_id)}
        )

    def param_set(self, model_id: str, params: dict[str, str]) -> dict[str, Any]:
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        warnings: list[str] = []
        for k, v in params.items():
            if state.params.get(k) != v:
                state.invalidate_geometry()
            state.params[k] = v
            hint = check_unit_hint(k, v)
            if hint:
                warnings.append(hint)
        state.recorder.record_params(params)
        return ok_response({"model_id": model_id, "params": dict(state.params)}, warnings=warnings)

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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        entry = {"shape": shape, "tag": tag, "geom_tag": geom_tag, "properties": dict(properties)}
        state.primitives.append(entry)
        state.invalidate_geometry()
        if shape == "Block" and isinstance(properties.get("size"), list):
            try:
                dims = [float(x) for x in properties["size"][:3]]
                if len(dims) == 3 and all(d > 0 for d in dims):
                    state.bounds = [0.0, dims[0], 0.0, dims[1], 0.0, dims[2]]
            except (ValueError, TypeError):
                pass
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
        if op == "Import" and "filename" in props:
            try:
                resolved_import = validate_file_path(
                    str(props["filename"]),
                    workspace_dir=self.config.workspace_dir,
                    allowed_suffixes=CAD_IMPORT_SUFFIXES,
                    must_exist=False,
                )
                props["filename"] = str(resolved_import)
            except (ValueError, PermissionError) as exc:
                return err_response(str(exc))

        state = self._get(model_id)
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
        state.invalidate_geometry()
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        state.invalidate_geometry()
        state.geom_tag = geom_tag
        state.geom_built = True
        state.boundary_catalog = synthesize_mock_boundaries(state.bounds, state.dim)
        state.recorder.record_geom_build()
        counts = (
            {"domains": 1, "boundaries": 6, "edges": 12, "vertices": 8}
            if state.dim == 3
            else {"domains": 1, "boundaries": 4, "vertices": 4}
        )
        return ok_response(
            {
                "model_id": model_id,
                "geom_tag": geom_tag,
                "built": True,
                "entities": counts,
                "bounding_box": list(state.bounds),
                "boundaries": list(state.boundary_catalog),
                "boundary_catalog_truncated": False,
            },
            next_steps=["Define selections/materials and add physics interfaces."],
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        norm_kind, w1 = normalize_selection_kind(kind)
        norm_params, w2 = normalize_selection_params(norm_kind, entity_dim, params)
        try:
            check_explicit(state, entity_dim, norm_params, inspection_id)
        except ValueError as exc:
            return err_response(str(exc))
        if norm_kind == "Explicit" and isinstance(norm_params.get("entities"), list):
            matched_entities = [int(x) for x in norm_params["entities"]]
        elif norm_params.get("empty_match"):
            matched_entities = []
        else:
            matched_entities = [1]

        extra_warnings: list[str] = []
        if len(matched_entities) == 0:
            extra_warnings.append(
                f"Selection '{tag}' matched 0 entities; verify coordinates and units."
            )

        state.selections[tag] = {
            "tag": tag,
            "kind": norm_kind,
            "entity_dim": entity_dim,
            "params": norm_params,
            "matched_entities": matched_entities,
        }
        state.solved = False
        state.recorder.record_selection(tag, norm_kind, norm_params)
        return ok_response(
            {"model_id": model_id, "selection": state.selections[tag]},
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        merged: dict[str, str] = {}
        warnings: list[str] = []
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
        return ok_response({"model_id": model_id, "material": entry}, warnings=warnings)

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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        resolved, warnings, errors = validate_physics_tag(
            interface,
            session_mode=self.config.session,
            comsol_version=self.config.comsol_version or "6.4",
        )
        if errors:
            return err_response(errors, warnings=warnings)
        state.physics[tag] = {
            "tag": tag,
            "interface": resolved,
            "geom_tag": geom_tag,
            "boundaries": [],
        }
        state.solved = False
        state.recorder.record_physics(tag, resolved, geom_tag)
        return ok_response(
            {"model_id": model_id, "physics": state.physics[tag]},
            warnings=warnings,
            next_steps=[f"Add boundary conditions to '{tag}' with boundary_add."],
        )

    def boundary_inspect(
        self, model_id: str, offset: int = 0, limit: int = 64,
        position: str | None = None, expected_count: int | None = None,
        expected_measure: float | None = None,
    ) -> dict[str, Any]:
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        try:
            return inspect_faces(
                state, len(state.boundary_catalog), lambda a, b: state.boundary_catalog[a:b],
                offset, limit, position, expected_count, expected_measure,
            )
        except ValueError as exc:
            return err_response(str(exc))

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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        phys = state.physics.get(physics_tag)
        if phys is None:
            return err_response(f"Unknown physics_tag '{physics_tag}'.")

        try:
            check_faces(state, phys["geom_tag"], dim, selection, inspection_id)
        except ValueError as exc:
            return err_response(str(exc))
        resolved_type, warnings = validate_boundary_tag(phys["interface"], feature_type)
        for prop_val in properties.values():
            warnings.extend(lint_expression(str(prop_val)))

        bc = {
            "tag": feature_tag,
            "type": resolved_type,
            "dim": dim,
            "properties": dict(properties),
            "selection": selection.model_dump(),
        }
        phys["boundaries"].append(bc)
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if any(mp["tag"] == tag for mp in state.multiphysics):
            return err_response(f"Duplicate coupling tag '{tag}'.")
        try:
            coupling, java_type, opts, warnings = resolve_coupling(
                state.physics, coupling, options, state.geom_tag
            )
        except ValueError as exc:
            return err_response(str(exc))
        if coupling == "ThermalExpansion":
            solid_tag = opts["solid_tag"]
            tref = str(opts.get("Tref", "293.15 [K]"))
            temp_expr = str(opts.get("temp_expr", "T"))
            alpha = str(opts["alpha"]) if opts.get("alpha") is not None else None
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
            state.recorder.record_coupling(tag, java_type, opts)
        entry = {"tag": tag, "coupling": coupling, "options": opts}
        if coupling != "ThermalExpansion":
            entry["java_type"] = java_type
        state.multiphysics.append(entry)
        state.solved = False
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if not state.geom_built:
            return err_response("Geometry must be built before meshing (call geom_build).")

        preset_map = {"coarse": 7, "normal": 5, "fine": 4, "finer": 3}
        hauto = preset_map.get(preset.lower()) if preset else None
        element_type = "FreeTet" if state.dim == 3 else "FreeTri"
        state.solved = False
        state.mesh = {
            "built": True,
            "mesh_tag": mesh_tag,
            "preset": preset,
            "hmax": hmax,
            "hmin": hmin,
            "element_type": element_type,
            "num_elements": 1240 if state.dim == 3 else 360,
            "min_quality": 0.64,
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
        return ok_response(
            {"model_id": model_id, "mesh": state.mesh},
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if study_type not in STUDY_TYPES:
            return err_response(
                f"Unsupported study_type '{study_type}'.",
                data={"supported_studies": sorted(STUDY_TYPES.keys())},
            )
        if not state.mesh.get("built"):
            return err_response("Mesh must be built before solving (call mesh_build).")

        for previous in state.studies:
            if previous["study_tag"] == study_tag and previous["study_type"] != study_type:
                return err_response(
                    f"Study '{study_tag}' already uses {previous['study_type']}. "
                    f"Use a new study_tag for {study_type}."
                )

        study_entry = {
            "study_tag": study_tag,
            "study_type": study_type,
            "step_params": dict(step_params or {}),
        }
        state.studies.append(study_entry)
        state.solved = True
        state.recorder.record_study_solve(study_tag, study_type, step_params)
        return ok_response(
            {
                "model_id": model_id,
                "study_tag": study_tag,
                "study_type": study_type,
                "solved": True,
                "backend": "mock",
            },
            next_steps=["Inspect fields via field_evaluate or export via result_export."],
        )

    @staticmethod
    def _detect_primary_axis(state: _MockModelState) -> int:
        if state.dim != 3:
            return 0
        entity_ids: set[int] = set()
        for phys in state.physics.values():
            for bc in phys.get("boundaries", []):
                sel = bc.get("selection", {})
                if sel.get("mode") == "entities" and sel.get("entities"):
                    entity_ids.update(int(x) for x in sel["entities"])
        if entity_ids and entity_ids.issubset({3, 4}):
            return 2
        if entity_ids and entity_ids.issubset({2, 5}):
            return 1
        return 0

    @staticmethod
    def _parse_scalar(raw: Any, params: dict[str, str]) -> float | None:
        text = str(raw).strip()
        if text in params:
            text = str(params[text]).strip()
        match = re.match(r"^\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", text)
        if not match:
            return None
        try:
            return float(match.group(1))
        except ValueError:
            return None

    @classmethod
    def _resolve_temperature_bounds(cls, state: _MockModelState) -> tuple[float, float]:
        parsed: list[float] = []
        for phys in state.physics.values():
            for bc in phys.get("boundaries", []):
                if bc.get("type") == "TemperatureBoundary":
                    t0 = bc.get("properties", {}).get("T0")
                    if t0 is not None:
                        val = cls._parse_scalar(t0, state.params)
                        if val is not None:
                            parsed.append(val)
        if len(parsed) >= 2:
            return min(parsed), max(parsed)

        hot_raw = state.params.get("T_hot") if "T_hot" in state.params else state.params.get("t_hot")
        if hot_raw is not None:
            hi = cls._parse_scalar(hot_raw, state.params)
            if hi is not None:
                cold_raw = (
                    state.params.get("T_cold")
                    if "T_cold" in state.params
                    else state.params.get("t_cold", "300 [K]")
                )
                lo = cls._parse_scalar(cold_raw, state.params)
                if lo is None:
                    lo = 300.0
                return min(lo, hi), max(lo, hi)

        return 300.0, 400.0

    def _synthesize_field(
        self, state: _MockModelState, expr: str
    ) -> tuple[np.ndarray, np.ndarray]:
        if state.dim == 2:
            x0, x1, y0, y1 = state.bounds[:4]
            xs = np.linspace(x0, x1, 15)
            ys = np.linspace(y0, y1, 15)
            gx2, gy2 = np.meshgrid(xs, ys, indexing="ij")
            coords = np.column_stack([gx2.ravel(), gy2.ravel()])
            axis = 0
            span = max(x1 - x0, 1e-9)
            origin = x0
        else:
            x0, x1, y0, y1, z0, z1 = state.bounds[:6]
            xs = np.linspace(x0, x1, 9)
            ys = np.linspace(y0, y1, 9)
            zs = np.linspace(z0, z1, 9)
            gx3, gy3, gz3 = np.meshgrid(xs, ys, zs, indexing="ij")
            coords = np.column_stack([gx3.ravel(), gy3.ravel(), gz3.ravel()])
            axis = self._detect_primary_axis(state)
            origin = [x0, y0, z0][axis]
            span = max([x1 - x0, y1 - y0, z1 - z0][axis], 1e-9)

        t_norm = (coords[:, axis] - origin) / span
        key = expr.strip().lower()
        if key in {"t", "temperature"}:
            t_min, t_max = self._resolve_temperature_bounds(state)
            vals = t_min + (t_max - t_min) * t_norm
        elif key in {"v", "es.v"}:
            vals = 10.0 * t_norm
        elif "disp" in key or key in {"u", "v_disp", "w"}:
            has_tef = any(mp.get("coupling") == "ThermalExpansion" for mp in state.multiphysics)
            if has_tef:
                vals = 23e-6 * 50.0 * 0.1 * t_norm
            else:
                vals = 1.5e-4 * (t_norm**2)
        else:
            vals = 1.0 + 5.0 * t_norm
        return coords, vals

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
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if not state.solved:
            return err_response("Model has not been solved yet (call study_solve first).")
        try:
            self._check_source(dataset_tag, solution_index)
            coords, vals = self._synthesize_field(state, expr)
            result = compute_field_stats_and_probes(coords, vals, points=points, stats_only=stats_only)
        except ValueError as exc:
            return err_response(str(exc))
        result.update(
            {
                **self._dataset(state),
                "solution_index": 1,
                "model_id": model_id,
                "expr": expr,
                "unit": unit,
                "backend": "mock",
                "model_fingerprint": model_tree_fingerprint(state.to_tree()),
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
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if not state.solved:
            return err_response("Model has not been solved yet (call study_solve first).")
        fmt_lower = fmt.strip().lower()
        if fmt_lower not in {"png", "csv"}:
            return err_response(f"Unsupported export format '{fmt}'. Use 'png' or 'csv'.")

        try:
            self._check_source(dataset_tag, solution_index)
            validated_out = validate_file_path(
                output_path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={f".{fmt_lower}"},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        coords, vals = self._synthesize_field(state, expr)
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
        info.update(self._dataset(state))
        info.update({"model_id": model_id, "expr": expr, "backend": "mock", "solution_index": 1})
        return ok_response(info)

    def shutdown(self) -> None:
        self._models.clear()
