"""Deterministic in-memory MockBackend for offline testing and Dry-Run modeling."""

from __future__ import annotations

import ast
import operator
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
    normalize_feature_properties,
    normalize_material_properties,
    normalize_physics_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.models import SelectionRef, err_response, ok_response
from comsol_mcp.security import CAD_IMPORT_SUFFIXES, validate_file_path, validate_tag
from comsol_mcp.spatial import synthesize_mock_boundaries, synthesize_mock_domains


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
            bounds=(
                [0.0, 0.1]
                if dim == 1
                else ([0.0, 0.1, 0.0, 0.1] if dim == 2 else [0.0, 0.1, 0.0, 0.1, 0.0, 0.1])
            ),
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

    @classmethod
    def _eval_expr_scalar(cls, raw: Any, params: dict[str, str]) -> float | None:
        text = str(raw).strip()
        if not text:
            return None
        cleaned = re.sub(r"\s*\[[^\]]+\]\s*$", "", text).strip()
        if cleaned in params:
            return cls._eval_expr_scalar(params[cleaned], params)

        ops: dict[type[ast.operator], Any] = {
            ast.Add: operator.add,
            ast.Sub: operator.sub,
            ast.Mult: operator.mul,
            ast.Div: operator.truediv,
        }
        uops: dict[type[ast.unaryop], Any] = {
            ast.UAdd: operator.pos,
            ast.USub: operator.neg,
        }

        def _eval_node(node: ast.AST) -> float:
            if isinstance(node, ast.Expression):
                return _eval_node(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return float(node.value)
            if isinstance(node, ast.Name):
                val = cls._parse_scalar(node.id, params)
                if val is None:
                    raise ValueError(f"Unknown param {node.id}")
                return val
            if isinstance(node, ast.UnaryOp) and type(node.op) in uops:
                return float(uops[type(node.op)](_eval_node(node.operand)))
            if isinstance(node, ast.BinOp) and type(node.op) in ops:
                rhs = _eval_node(node.right)
                if isinstance(node.op, ast.Div) and rhs == 0.0:
                    raise ValueError("Division by zero")
                return float(ops[type(node.op)](_eval_node(node.left), rhs))
            raise ValueError("Unsupported AST node")

        try:
            tree = ast.parse(cleaned, mode="eval")
            return _eval_node(tree)
        except Exception:
            return cls._parse_scalar(text, params)

    @classmethod
    def _extract_mock_geometry_layout(
        cls, state: _MockModelState
    ) -> tuple[list[float], list[float] | None, list[list[float]] | None]:
        if state.dim == 1:
            coords_1d: list[float] | None = None
            for prim in state.primitives:
                if prim.get("shape") == "Interval":
                    raw_coords = prim.get("properties", {}).get("coord")
                    if isinstance(raw_coords, list) and len(raw_coords) >= 2:
                        parsed_c = [cls._eval_expr_scalar(v, state.params) for v in raw_coords]
                        if all(v is not None for v in parsed_c):
                            coords_1d = sorted(float(v) for v in parsed_c if v is not None)
            if coords_1d:
                return [coords_1d[0], coords_1d[-1]], coords_1d, None
            b0 = float(state.bounds[0]) if state.bounds else 0.0
            b1 = float(state.bounds[1]) if len(state.bounds) > 1 else 0.1
            return [b0, b1], [b0, b1], None

        layer_boxes: list[list[float]] = []
        for prim in state.primitives:
            shape = prim.get("shape")
            props = prim.get("properties", {})
            if shape in {"Block", "Rectangle"} and isinstance(props.get("size"), list):
                sz = [cls._eval_expr_scalar(v, state.params) for v in props["size"][: state.dim]]
                pos_raw = (
                    props.get("pos") if isinstance(props.get("pos"), list) else ["0"] * state.dim
                )
                pos = [cls._eval_expr_scalar(v, state.params) or 0.0 for v in pos_raw[: state.dim]]
                if len(sz) == state.dim and all(v is not None and v > 0 for v in sz):
                    box: list[float] = []
                    for d_idx in range(state.dim):
                        p_val = float(pos[d_idx]) if d_idx < len(pos) else 0.0
                        s_val = float(sz[d_idx])  # type: ignore[arg-type]
                        box.extend([p_val, p_val + s_val])
                    layer_boxes.append(box)

        if layer_boxes:
            global_bounds: list[float] = []
            for d_idx in range(state.dim):
                global_bounds.append(min(b[2 * d_idx] for b in layer_boxes))
                global_bounds.append(max(b[2 * d_idx + 1] for b in layer_boxes))
            return global_bounds, None, layer_boxes

        return list(state.bounds), None, None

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
        new_bounds, _, _ = self._extract_mock_geometry_layout(state)
        state.bounds = new_bounds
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
        bounds, coords_1d, layer_boxes = self._extract_mock_geometry_layout(state)
        state.bounds = bounds
        state.domain_catalog = synthesize_mock_domains(
            bounds, state.dim, coords_1d=coords_1d, layer_boxes=layer_boxes
        )
        state.boundary_catalog = synthesize_mock_boundaries(
            bounds, state.dim, coords_1d=coords_1d, layer_boxes=layer_boxes
        )
        state.recorder.record_geom_build()
        n_dom = len(state.domain_catalog)
        n_bnd = len(state.boundary_catalog)
        if state.dim == 1:
            counts = {"domains": n_dom, "boundaries": n_bnd, "edges": n_dom, "vertices": n_bnd}
        elif state.dim == 2:
            counts = {"domains": n_dom, "boundaries": n_bnd, "vertices": max(n_bnd, 4)}
        else:
            counts = {
                "domains": n_dom,
                "boundaries": n_bnd,
                "edges": 12 if n_dom == 1 else 4 + 8 * n_dom,
                "vertices": 8 if n_dom == 1 else 4 + 4 * n_dom,
            }
        return ok_response(
            {
                "model_id": model_id,
                "geom_tag": geom_tag,
                "built": True,
                "entities": counts,
                "bounding_box": list(state.bounds),
                "domains": list(state.domain_catalog),
                "domain_catalog_truncated": False,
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

        _, _, mat_warnings = normalize_material_properties(merged)
        warnings.extend(mat_warnings)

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

    @staticmethod
    def _mock_default_features(interface: str) -> list[str]:
        defaults = {
            "WaterElectrolyzer": ["icph1", "ecph1", "h2gasph1", "o2gasph1", "dcont1"],
            "SecondaryCurrentDistribution": ["ice1", "ins1", "init1", "dcont1"],
            "PrimaryCurrentDistribution": ["ice1", "ins1", "init1", "dcont1"],
            "HeatTransfer": ["solid1", "init1", "ins1"],
            "SolidMechanics": ["lemm1", "free1", "init1"],
            "Electrostatics": ["ccn1", "zc1", "init1"],
            "LaminarFlow": ["fp1", "init1", "wallbc1"],
        }
        return list(defaults.get(interface, ["init1"]))

    @staticmethod
    def _mock_sub_features(feature_type: str) -> list[dict[str, str]]:
        mapping = {
            "ElectrodeSurface": [
                {"tag": "lc1", "type": "LoadCycle"},
                {"tag": "er1", "type": "ElectrodeReaction"},
            ],
            "H2ElectrodeSurface": [{"tag": "h2er1", "type": "H2ElectrodeReaction"}],
            "O2ElectrodeSurface": [{"tag": "o2er1", "type": "O2ElectrodeReaction"}],
            "ThinH2GasDiffusionElectrode": [
                {"tag": "th2gder1", "type": "ThinH2GasDiffusionElectrodeReaction"}
            ],
            "ThinO2GasDiffusionElectrode": [
                {"tag": "to2gder1", "type": "ThinO2GasDiffusionElectrodeReaction"}
            ],
        }
        return list(mapping.get(feature_type, []))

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
        props, phys_warnings = normalize_physics_properties(resolved, properties)
        warnings.extend(phys_warnings)
        entry: dict[str, Any] = {
            "tag": tag,
            "interface": resolved,
            "geom_tag": geom_tag,
            "default_features": self._mock_default_features(resolved),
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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        phys = state.physics.get(physics_tag)
        if phys is None:
            return err_response(f"Unknown physics_tag '{physics_tag}'.")

        default_feats = set(phys.get("default_features") or [])
        existing_top = {
            b["tag"]: b for b in phys["boundaries"] if b.get("parent_feature") is None
        }
        if parent_segs:
            root_seg = parent_segs[0]
            if root_seg not in default_feats and root_seg not in existing_top:
                return err_response(
                    f"Unknown parent feature segment '{root_seg}' in '{parent_feature}' "
                    f"under physics '{physics_tag}'."
                )

        existing_at_level = {
            b["tag"]: b
            for b in phys["boundaries"]
            if b.get("parent_feature") == parent_feature
        }
        auto_subs_at_parent: set[str] = set()
        if len(parent_segs) == 1 and parent_segs[0] in existing_top:
            auto_subs_at_parent = {
                s["tag"] for s in existing_top[parent_segs[0]].get("sub_features", [])
            }
        elif not parent_segs:
            auto_subs_at_parent = default_feats

        exists_already = feature_tag in existing_at_level or feature_tag in auto_subs_at_parent
        if exists_already and mode == "create":
            return err_response(
                f"Feature '{feature_tag}' already exists under '{parent_feature or physics_tag}'."
            )
        if not exists_already and mode == "update":
            return err_response(
                f"Feature '{feature_tag}' does not exist under '{parent_feature or physics_tag}'."
            )

        if selection is not None and not parent_segs:
            try:
                check_faces(state, phys["geom_tag"], dim, selection, inspection_id)
            except ValueError as exc:
                return err_response(str(exc))

        if feature_type.strip():
            resolved_type, warnings = validate_boundary_tag(phys["interface"], feature_type)
        elif feature_tag in existing_at_level:
            resolved_type = str(existing_at_level[feature_tag]["type"])
            warnings = []
        else:
            resolved_type = feature_tag
            warnings = []

        norm_props, w_props = normalize_feature_properties(
            phys["interface"], resolved_type, properties
        )
        warnings.extend(w_props)
        for prop_val in norm_props.values():
            warnings.extend(lint_expression(str(prop_val)))

        sub_features = (
            existing_at_level[feature_tag].get("sub_features", [])
            if feature_tag in existing_at_level
            else self._mock_sub_features(resolved_type)
        )
        sel_dump = selection.model_dump() if selection is not None else None
        bc: dict[str, Any] = {
            "tag": feature_tag,
            "type": resolved_type,
            "dim": dim,
            "parent_feature": parent_feature,
            "mode": mode,
            "updated": exists_already,
            "properties": dict(norm_props),
            "sub_features": sub_features,
            "selection": sel_dump,
        }
        replaced = False
        for idx, old in enumerate(phys["boundaries"]):
            if old.get("tag") == feature_tag and old.get("parent_feature") == parent_feature:
                bc["properties"] = {**old.get("properties", {}), **norm_props}
                if bc["selection"] is None:
                    bc["selection"] = old.get("selection")
                phys["boundaries"][idx] = bc
                replaced = True
                break
        if not replaced:
            phys["boundaries"].append(bc)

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
        element_type = "FreeTet" if state.dim == 3 else ("FreeTri" if state.dim == 2 else "Edge")
        state.solved = False
        state.mesh = {
            "built": True,
            "mesh_tag": mesh_tag,
            "preset": preset,
            "hmax": hmax,
            "hmin": hmin,
            "element_type": element_type,
            "num_elements": 1240 if state.dim == 3 else (360 if state.dim == 2 else 100),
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
        steps: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        try:
            study_tag = validate_tag(study_tag, "study_tag")
        except ValueError as exc:
            return err_response(str(exc))

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)

        if steps is None:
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
            step_specs.append(
                {"tag": stag, "type": stype, "params": dict(item.get("params") or {})}
            )
        if not step_specs:
            return err_response("'steps' cannot be empty when provided.")
        if not state.mesh.get("built"):
            return err_response("Mesh must be built before solving (call mesh_build).")

        multi_study_entry: dict[str, Any] = {
            "study_tag": study_tag,
            "study_type": step_specs[-1]["type"],
            "step_params": dict(step_specs[-1]["params"]),
            "steps": step_specs,
        }
        state.studies.append(multi_study_entry)
        state.solved = True
        state.recorder.record_study_solve(study_tag, study_type, step_params, steps=step_specs)
        return ok_response(
            {
                "model_id": model_id,
                "study_tag": study_tag,
                "study_type": step_specs[-1]["type"],
                "steps": step_specs,
                "solved": True,
                "backend": "mock",
            },
            next_steps=[
                "Inspect fields via field_evaluate, integrate via field_integrate, or export via result_export."
            ],
        )

    @staticmethod
    def _detect_primary_axis(state: _MockModelState) -> int:
        if state.dim != 3:
            return 0
        entity_ids: set[int] = set()
        for phys in state.physics.values():
            for bc in phys.get("boundaries", []):
                sel = bc.get("selection") or {}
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

    @classmethod
    def _resolve_electrolyzer_metrics(
        cls, state: _MockModelState, span: float
    ) -> tuple[float, float, float, float]:
        voltages: list[float] = []
        eeq_vals: list[float] = []
        sigmal: float | None = None
        for phys in state.physics.values():
            for bc in phys.get("boundaries", []):
                props = bc.get("properties", {})
                for key in ("phisext0", "phisbnd"):
                    if key in props:
                        v = cls._eval_expr_scalar(props[key], state.params)
                        if v is not None:
                            voltages.append(v)
                if "Eeq" in props:
                    eq = cls._eval_expr_scalar(props["Eeq"], state.params)
                    if eq is not None:
                        eeq_vals.append(eq)
                if "sigmal" in props and sigmal is None:
                    s = cls._eval_expr_scalar(props["sigmal"], state.params)
                    if s is not None and s > 0:
                        sigmal = s
        if sigmal is None:
            for mat in state.materials:
                for key in ("sigmal", "electrolyteconductivity"):
                    if key in mat.get("properties", {}):
                        s = cls._eval_expr_scalar(mat["properties"][key], state.params)
                        if s is not None and s > 0:
                            sigmal = s
                            break
        if sigmal is None:
            sigmal = 10.0

        if len(voltages) >= 2:
            e_cell = abs(max(voltages) - min(voltages))
        elif len(voltages) == 1:
            e_cell = abs(voltages[0])
        else:
            parsed_ecell: float | None = None
            for pname in ("E_cell", "V_cell", "E_app"):
                if pname in state.params:
                    parsed_ecell = cls._eval_expr_scalar(state.params[pname], state.params)
                    break
            e_cell = parsed_ecell if parsed_ecell is not None else 1.8

        e_rev = abs(max(eeq_vals) - min(eeq_vals)) if len(eeq_vals) >= 2 else 1.23
        eta = max(e_cell - e_rev, 0.0)
        r_ohm = max(span / max(sigmal, 1e-6), 1e-5)
        j_cell = (eta / r_ohm) * (eta / (eta + 0.15)) if eta > 0 else 0.0
        return e_cell, e_rev, sigmal, j_cell

    def _synthesize_field(
        self, state: _MockModelState, expr: str
    ) -> tuple[np.ndarray, np.ndarray]:
        if state.dim == 1:
            x0, x1 = float(state.bounds[0]), float(state.bounds[1])
            xs = np.linspace(x0, x1, 41)
            coords = xs[:, None]
            axis = 0
            span = max(x1 - x0, 1e-9)
            origin = x0
        elif state.dim == 2:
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
        e_cell, _e_rev, sigmal, j_cell = self._resolve_electrolyzer_metrics(state, span)
        has_ech = any(mp.get("coupling") == "ElectrochemicalHeating" for mp in state.multiphysics)

        if key in {"t", "temperature"}:
            t_min, t_max = self._resolve_temperature_bounds(state)
            if has_ech and t_min == 300.0 and t_max == 400.0:
                t_bcs = [
                    self._eval_expr_scalar(bc.get("properties", {}).get("T0"), state.params)
                    for phys in state.physics.values()
                    for bc in phys.get("boundaries", [])
                    if bc.get("type") == "TemperatureBoundary"
                ]
                t_base = next((v for v in t_bcs if v is not None), 333.15)
                dt_peak = max(0.05, (j_cell * max(e_cell - 1.481, 0.05)) * span * 0.05)
                vals = t_base + dt_peak * (1.0 - (2.0 * t_norm - 1.0) ** 2)
            else:
                vals = t_min + (t_max - t_min) * t_norm
                if has_ech:
                    dt_peak = max(0.05, (j_cell * max(e_cell - 1.481, 0.05)) * span * 0.05)
                    vals = vals + dt_peak * np.sin(np.pi * t_norm)
        elif key in {"phil", "we.phil", "cd.phil"}:
            ohm_drop = j_cell * span / max(sigmal, 1e-6)
            vals = 0.08 + ohm_drop * t_norm
        elif key in {"phis", "we.phis"}:
            vals = e_cell * t_norm
        elif key in {"cd.ilx", "we.ilx", "we.isx", "cd.itot", "we.itot", "cd.iloc"}:
            sign = -1.0 if key.endswith("lx") or key.endswith("sx") else 1.0
            vals = np.full(coords.shape[0], sign * j_cell, dtype=float)
        elif key in {"cd.ily", "we.ily", "cd.ilz", "we.ilz"}:
            vals = -j_cell * (0.4 + 0.6 * np.sin(np.pi * t_norm))
        elif "sqrt" in key or "normil" in key:
            vals = j_cell * (0.65 + 0.55 * (1.0 - (2.0 * t_norm - 1.0) ** 2))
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
        if op not in {"integral", "average", "point", "global"}:
            return err_response(
                f"Unsupported operation '{operation}'. Use 'integral', 'average', 'point', or 'global'."
            )
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if not state.solved:
            return err_response("Model has not been solved yet (call study_solve first).")

        int_types = {1: "IntLine", 2: "IntSurface", 3: "IntVolume"}
        av_types = {1: "AvLine", 2: "AvSurface", 3: "AvVolume"}
        edim = entity_dim if entity_dim is not None else max(state.dim - 1, 0)
        if op == "global":
            num_type = "EvalGlobal"
        elif op == "point":
            num_type = "EvalPoint"
            edim = 0
        elif op == "integral":
            if edim not in int_types:
                return err_response(f"Integral requires entity_dim 1, 2, or 3 (got {edim}).")
            num_type = int_types[edim]
        else:
            if edim not in av_types:
                return err_response(f"Average requires entity_dim 1, 2, or 3 (got {edim}).")
            num_type = av_types[edim]

        try:
            self._check_source(dataset_tag, solution_index)
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        _, vals = self._synthesize_field(state, expr)
        finite = vals[np.isfinite(vals)]
        mean_val = float(np.mean(finite)) if finite.size > 0 else 0.0
        if op in {"average", "point", "global"}:
            out_val = mean_val
        else:
            measure = 1.0
            catalog = state.domain_catalog if edim == state.dim else state.boundary_catalog
            if catalog:
                if selection.mode == "entities" and selection.entities:
                    selected = [item for item in catalog if int(item["id"]) in set(selection.entities)]
                else:
                    selected = catalog
                if selected:
                    measure = sum(max(float(item.get("measure", 0.0)), 0.0) for item in selected)
                    if measure <= 0.0:
                        measure = 1.0
            out_val = mean_val * measure

        return ok_response(
            {
                **self._dataset(state),
                "solution_index": 1,
                "model_id": model_id,
                "expr": expr,
                "operation": op,
                "entity_dim": edim,
                "num_type": num_type,
                "unit": unit,
                "value": float(out_val),
                "values": [float(out_val)],
                "backend": "mock",
                "model_fingerprint": model_tree_fingerprint(state.to_tree()),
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
