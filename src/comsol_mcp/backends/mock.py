"""Deterministic in-memory MockBackend for offline testing and Dry-Run modeling."""

from __future__ import annotations

import ast
import operator
import re
import uuid
from dataclasses import dataclass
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
        axisymmetric: bool = False,
    ) -> dict[str, Any]:
        try:
            component_tag = validate_tag(component_tag, "component_tag")
            geom_tag = validate_tag(geom_tag, "geom_tag")
        except ValueError as exc:
            return err_response(str(exc))
        if axisymmetric and dim not in (1, 2):
            return err_response("axisymmetric=True is only supported for 1D or 2D geometries.")

        model_id = f"mock_{uuid.uuid4().hex[:8]}"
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
        self._models[model_id] = _MockModelState(
            model_id=model_id,
            name=name,
            dim=dim,
            component_tag=component_tag,
            geom_tag=geom_tag,
            recorder=recorder,
            axisymmetric=axisymmetric,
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
                "axisymmetric": axisymmetric,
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
    def _latest_sweep(state: _MockModelState) -> dict[str, Any] | None:
        if not state.studies:
            return None
        last = state.studies[-1]
        sweep = last.get("auxiliary_sweep")
        return dict(sweep) if isinstance(sweep, dict) else None

    @classmethod
    def _check_source(
        cls,
        state: _MockModelState,
        dataset_tag: str | None,
        solution_index: int | None,
    ) -> None:
        sweep = cls._latest_sweep(state)
        n_frames = len(sweep["values"]) if sweep and sweep.get("values") else 1
        if dataset_tag not in (None, "dset1") or (
            solution_index is not None
            and (type(solution_index) is not int or not (1 <= solution_index <= n_frames))
        ):
            raise ValueError(
                f"Mock supplies dataset_tag='dset1' and solution_index in 1..{n_frames}."
            )

    def get_model_script(self, model_id: str) -> str:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return state.recorder.render()

    def get_electrolyzer_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return dict(state.electrolyzer_meta) if state.electrolyzer_meta is not None else None

    def set_electrolyzer_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.electrolyzer_meta = dict(meta)

    def get_air_cathode_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return dict(state.air_cathode_meta) if state.air_cathode_meta is not None else None

    def set_air_cathode_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.air_cathode_meta = dict(meta)

    def get_pv_module_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return dict(state.pv_module_meta) if state.pv_module_meta is not None else None

    def set_pv_module_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.pv_module_meta = dict(meta)

    def get_electrostatic_force_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return (
            dict(state.electrostatic_force_meta)
            if state.electrostatic_force_meta is not None
            else None
        )

    def set_electrostatic_force_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.electrostatic_force_meta = dict(meta)

    def get_electromagnetics_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return (
            dict(state.electromagnetics_meta)
            if state.electromagnetics_meta is not None
            else None
        )

    def set_electromagnetics_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.electromagnetics_meta = dict(meta)

    def get_lithium_plating_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return (
            dict(state.lithium_plating_meta)
            if state.lithium_plating_meta is not None
            else None
        )

    def set_lithium_plating_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.lithium_plating_meta = dict(meta)

    def get_ultrasonic_ndt_meta(self, model_id: str) -> dict[str, Any] | None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        return (
            dict(state.ultrasonic_ndt_meta)
            if state.ultrasonic_ndt_meta is not None
            else None
        )

    def set_ultrasonic_ndt_meta(self, model_id: str, meta: dict[str, Any]) -> None:
        state = self._get(model_id)
        if state is None:
            raise KeyError(f"Unknown model_id '{model_id}'")
        state.ultrasonic_ndt_meta = dict(meta)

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
            elif shape == "Circle" and state.dim == 2:
                r_val = cls._eval_expr_scalar(props.get("r"), state.params)
                pos_raw = props.get("pos") if isinstance(props.get("pos"), list) else ["0", "0"]
                cx = cls._eval_expr_scalar(pos_raw[0], state.params) or 0.0
                cy = cls._eval_expr_scalar(pos_raw[1], state.params) or 0.0 if len(pos_raw) > 1 else 0.0
                if r_val is not None and r_val > 0:
                    layer_boxes.append([cx - r_val, cx + r_val, cy - r_val, cy + r_val])
            elif shape == "Polygon" and state.dim == 2:
                raw_x = props.get("x")
                raw_y = props.get("y")
                xs_toks = (
                    raw_x
                    if isinstance(raw_x, list)
                    else (str(raw_x).split() if raw_x is not None else [])
                )
                ys_toks = (
                    raw_y
                    if isinstance(raw_y, list)
                    else (str(raw_y).split() if raw_y is not None else [])
                )
                xs_vals = [cls._eval_expr_scalar(v, state.params) for v in xs_toks]
                ys_vals = [cls._eval_expr_scalar(v, state.params) for v in ys_toks]
                valid_x = [float(v) for v in xs_vals if v is not None]
                valid_y = [float(v) for v in ys_vals if v is not None]
                if valid_x and valid_y:
                    layer_boxes.append([min(valid_x), max(valid_x), min(valid_y), max(valid_y)])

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

        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        merged: dict[str, Any] = {}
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
        return ok_response({"model_id": model_id, "material": entry}, warnings=warnings)

    @staticmethod
    def _mock_default_features(interface: str) -> list[str]:
        defaults = {
            "WaterElectrolyzer": ["icph1", "ecph1", "h2gasph1", "o2gasph1", "dcont1"],
            "SecondaryCurrentDistribution": ["ice1", "ins1", "init1", "dcont1"],
            "PrimaryCurrentDistribution": ["ice1", "ins1", "init1", "dcont1"],
            "TertiaryCurrentDistributionNernstPlanck": ["sp1", "ice1", "nflx1", "ein1", "init1", "dcont1"],
            "DilutedSpecies": ["sp1", "cdm1", "nflx1", "init1", "dcont1"],
            "ConcentratedSpecies": ["sp1", "cdm1", "init1", "nflx1", "dcont1"],
            "Brinkman": ["fp1", "init1", "wallbc1"],
            "DarcysLaw": ["dlm1", "nf1", "init1", "dcont1"],
            "HeatTransfer": ["solid1", "init1", "ins1"],
            "SolidMechanics": ["lemm1", "free1", "init1"],
            "Shell": ["emm1", "to1", "free1", "init1"],
            "LayeredShell": ["lemm1", "free1", "init1"],
            "Electrostatics": ["ccn1", "zc1", "init1"],
            "LaminarFlow": ["fp1", "init1", "wallbc1"],
            "ElasticWavesTimeExplicit": ["eltem1", "free1", "init1", "dcont1"],
            "PressureAcousticsTimeExplicit": ["patem1", "shb1", "tfc1", "init1", "dcont1"],
            "TransientPressureAcoustics": ["tpam1", "shb1", "init1", "dcont1"],
            "ConvectedWaveEquation": ["cwem1", "shw1", "init1"],
            "ElasticWaves": ["lemm1", "shb1", "free1", "cont1", "init1", "dcont1"],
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
        self,
        model_id: str,
        offset: int = 0,
        limit: int = 64,
        position: str | None = None,
        expected_count: int | None = None,
        expected_measure: float | None = None,
        allow_subset: bool = False,
    ) -> dict[str, Any]:
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        try:
            return inspect_faces(
                state,
                len(state.boundary_catalog),
                lambda a, b: state.boundary_catalog[a:b],
                offset,
                limit,
                position,
                expected_count,
                expected_measure,
                allow_subset=allow_subset,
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
            resolved_type, warnings = validate_boundary_tag(phys["interface"], feature_type, dim=dim)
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
        if coupling in {"AbsorbingLayer", "PML", "VectorBase"}:
            if any(cs["tag"] == tag for cs in state.coord_systems):
                return err_response(f"Duplicate coordinate system tag '{tag}'.")
            sel_ents = opts.get("entities")
            sel_name = opts.get("selection_name")
            sel_mode = "entities" if sel_ents else ("named" if sel_name else "all")
            cs_props = {
                k: v
                for k, v in opts.items()
                if k not in {"entities", "selection_name", "selection_mode"}
            }
            cs_entry: dict[str, Any] = {
                "tag": tag,
                "coupling": coupling,
                "type": java_type,
                "selection_mode": sel_mode,
                "entities": sel_ents,
                "selected_entities": len(sel_ents) if sel_ents else None,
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
        if coupling in {"DeformingDomain", "MovingMeshSymmetry", "MovingMeshFixed"}:
            if any(cf["tag"] == tag for cf in state.common_features):
                return err_response(f"Duplicate common feature tag '{tag}'.")
            sel_ents = opts.get("entities")
            sel_name = opts.get("selection_name")
            sel_mode = "entities" if sel_ents else ("named" if sel_name else "all")
            cf_props = {
                k: v
                for k, v in opts.items()
                if k not in {"entities", "selection_name", "selection_mode"}
            }
            cf_entry: dict[str, Any] = {
                "tag": tag,
                "coupling": coupling,
                "type": java_type,
                "selection_mode": sel_mode,
                "entities": sel_ents,
                "selected_entities": len(sel_ents) if sel_ents else None,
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
        if coupling == "ComponentCoupling":
            if any(cp["tag"] == tag for cp in state.component_couplings):
                return err_response(f"Duplicate component coupling tag '{tag}'.")
            kind = str(opts["kind"])
            edim = int(opts["entity_dim"])
            sel_ents = opts.get("entities")
            sel_mode = "entities" if sel_ents else "all"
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
            if coupling == "DeformingElectrodeSurface":
                deforming_domains = opts.get("deforming_domains")
                non_deform_bnds = opts.get("non_deforming_boundaries")
                smoothing_type = opts.get("smoothing_type")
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
                            "options": {"Echem_physics": java_opts.get("Echem_physics")},
                            "active": True,
                            "selected_entities": len(non_deform_bnds),
                        }
                    )
                    state.recorder.record_coupling(
                        "ndbdg1",
                        "NonDeformingBoundaryDeformedGeometry",
                        {"Echem_physics": java_opts.get("Echem_physics"), "BoundaryCondition": "ZeroNormalDisplacement"},
                        entities=list(non_deform_bnds),
                    )
            if coupling == "ElectromechanicalForces":
                deforming_domains = opts.get("deforming_domains")
                mesh_sym_bnds = opts.get("mesh_symmetry_boundaries")
                mesh_fix_bnds = opts.get("mesh_fixed_boundaries")
                smoothing_type = opts.get("smoothing_type")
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
                    state.recorder.record_common_feature(
                        "fix_mm1",
                        "FixedBoundary",
                        selection_mode="entities",
                        entities=list(mesh_fix_bnds),
                    )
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

        state = self._get(model_id)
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

        preset_map = {"coarse": 7, "normal": 5, "fine": 4, "finer": 3}
        hauto = preset_map.get(preset.lower()) if preset else None
        if norm_method == "swept":
            element_type = "Sweep"
        elif norm_method == "mapped":
            element_type = "Map"
        else:
            element_type = "FreeTet" if state.dim == 3 else ("FreeTri" if state.dim == 2 else "Edge")
        state.solved = False
        n_dom = max(len(state.domain_catalog), 1)
        num_el = (
            120 * n_dom * (sweep_layers or 1)
            if norm_method == "swept"
            else (1240 if state.dim == 3 else (360 if state.dim == 2 else 100))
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
            "num_elements": num_el,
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
            method=norm_method,
            source_faces=resolved_sources,
            sweep_layers=sweep_layers,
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
            norm_sweep: dict[str, Any] | None = None
            if auxiliary_sweep is not None:
                try:
                    norm_sweep = normalize_auxiliary_sweep(
                        study_type, auxiliary_sweep, state.params.keys()
                    )
                except ValueError as exc:
                    return err_response(str(exc))

            study_entry: dict[str, Any] = {
                "study_tag": study_tag,
                "study_type": study_type,
                "step_params": dict(effective_step_params),
            }
            if norm_sweep is not None:
                study_entry["auxiliary_sweep"] = norm_sweep
            state.studies.append(study_entry)
            state.solved = True
            state.recorder.record_study_solve(
                study_tag, study_type, effective_step_params, auxiliary_sweep=norm_sweep
            )
            resp: dict[str, Any] = {
                "model_id": model_id,
                "study_tag": study_tag,
                "study_type": study_type,
                "solved": True,
                "backend": "mock",
            }
            if norm_sweep is not None:
                resp["auxiliary_sweep"] = norm_sweep
                resp["num_solutions"] = len(norm_sweep["values"])
            return ok_response(
                resp,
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
            sparams = dict(item.get("params") or {})
            if (
                geometric_nonlinearity is not None
                and stype in {"Stationary", "Transient"}
                and "geometricNonlinearity" not in sparams
            ):
                sparams["geometricNonlinearity"] = bool(geometric_nonlinearity)
            entry: dict[str, Any] = {
                "tag": stag,
                "type": stype,
                "params": sparams,
            }
            if item.get("auxiliary_sweep") is not None:
                entry["auxiliary_sweep"] = dict(item["auxiliary_sweep"])
            step_specs.append(entry)
        if not step_specs:
            return err_response("'steps' cannot be empty when provided.")
        if not state.mesh.get("built"):
            return err_response("Mesh must be built before solving (call mesh_build).")

        norm_multi_sweep: dict[str, Any] | None = None
        last_stat_idx = max(
            (i for i, s in enumerate(step_specs) if s["type"] == "Stationary"),
            default=-1,
        )
        try:
            if auxiliary_sweep is not None and not any(
                "auxiliary_sweep" in s for s in step_specs
            ):
                if last_stat_idx < 0:
                    raise ValueError(
                        "auxiliary_sweep requires at least one Stationary step in 'steps'."
                    )
                step_specs[last_stat_idx]["auxiliary_sweep"] = dict(auxiliary_sweep)
            elif auxiliary_sweep is not None:
                norm_multi_sweep = normalize_auxiliary_sweep(
                    "Stationary", auxiliary_sweep, state.params.keys()
                )
            for spec in step_specs:
                if "auxiliary_sweep" in spec:
                    spec["auxiliary_sweep"] = normalize_auxiliary_sweep(
                        spec["type"], spec["auxiliary_sweep"], state.params.keys()
                    )
                    norm_multi_sweep = spec["auxiliary_sweep"]
        except ValueError as exc:
            return err_response(str(exc))

        multi_study_entry: dict[str, Any] = {
            "study_tag": study_tag,
            "study_type": step_specs[-1]["type"],
            "step_params": dict(step_specs[-1]["params"]),
            "steps": step_specs,
        }
        if norm_multi_sweep is not None:
            multi_study_entry["auxiliary_sweep"] = norm_multi_sweep
        state.studies.append(multi_study_entry)
        state.solved = True
        state.recorder.record_study_solve(
            study_tag,
            study_type,
            step_params,
            steps=step_specs,
            auxiliary_sweep=norm_multi_sweep,
        )
        multi_resp: dict[str, Any] = {
            "model_id": model_id,
            "study_tag": study_tag,
            "study_type": step_specs[-1]["type"],
            "steps": step_specs,
            "solved": True,
            "backend": "mock",
        }
        if norm_multi_sweep is not None:
            multi_resp["auxiliary_sweep"] = norm_multi_sweep
            multi_resp["num_solutions"] = len(norm_multi_sweep["values"])
        return ok_response(
            multi_resp,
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
        cls,
        state: _MockModelState,
        span: float,
        params_override: dict[str, str] | None = None,
    ) -> tuple[float, float, float, float]:
        params = dict(state.params)
        if params_override:
            params.update(params_override)
        voltages: list[float] = []
        eeq_vals: list[float] = []
        sigmal: float | None = None
        for phys in state.physics.values():
            for bc in phys.get("boundaries", []):
                props = bc.get("properties", {})
                for key in ("phisext0", "phisbnd"):
                    if key in props:
                        v = cls._eval_expr_scalar(props[key], params)
                        if v is not None:
                            voltages.append(v)
                if "Eeq" in props:
                    eq = cls._eval_expr_scalar(props["Eeq"], params)
                    if eq is not None:
                        eeq_vals.append(eq)
                if "sigmal" in props and sigmal is None:
                    s = cls._eval_expr_scalar(props["sigmal"], params)
                    if s is not None and s > 0:
                        sigmal = s
        if sigmal is None:
            for mat in state.materials:
                for key in ("sigmal", "electrolyteconductivity"):
                    if key in mat.get("properties", {}):
                        s = cls._eval_expr_scalar(mat["properties"][key], params)
                        if s is not None and s > 0:
                            sigmal = s
                            break
        if sigmal is None:
            sigmal = 10.0

        if len(voltages) >= 2:
            e_cell = abs(max(voltages) - min(voltages))
        elif len(voltages) == 1 and abs(voltages[0]) > 0.0:
            e_cell = abs(voltages[0])
        else:
            parsed_ecell: float | None = None
            for pname in ("E_cell", "V_cell", "E_app"):
                if pname in params:
                    parsed_ecell = cls._eval_expr_scalar(params[pname], params)
                    break
            e_cell = parsed_ecell if parsed_ecell is not None else 1.8

        e_rev = abs(max(eeq_vals) - min(eeq_vals)) if len(eeq_vals) >= 2 else 1.212
        eta = max(e_cell - e_rev, 0.0)
        r_ohm = max(span / max(sigmal, 1e-6), 1e-5)
        j_cell = (eta / r_ohm) * (eta / (eta + 0.15)) if eta > 0 else 0.0
        return e_cell, e_rev, sigmal, j_cell

    @staticmethod
    def _boundary_area_ratio(
        state: _MockModelState,
        numerator_ids: set[int],
        denominator_ids: set[int],
    ) -> float:
        if not state.boundary_catalog or not numerator_ids or not denominator_ids:
            return 1.0
        num_area = sum(
            float(b.get("measure", 0.0)) for b in state.boundary_catalog if int(b["id"]) in numerator_ids
        )
        den_area = sum(
            float(b.get("measure", 0.0)) for b in state.boundary_catalog if int(b["id"]) in denominator_ids
        )
        if num_area > 0.0 and den_area > 0.0:
            return num_area / den_area
        return 1.0

    @classmethod
    def _cooling_area_ratio(cls, state: _MockModelState) -> float:
        meta = state.electrolyzer_meta
        if not meta:
            return 1.0
        roles = meta.get("roles", {})
        return cls._boundary_area_ratio(
            state,
            {int(x) for x in (roles.get("anode_entities") or [])},
            {int(x) for x in (roles.get("cooling_entities") or [])},
        )

    @classmethod
    def _electrode_area_ratio(cls, state: _MockModelState, selected_entities: list[int]) -> float:
        meta = state.electrolyzer_meta
        if not meta:
            return 1.0
        roles = meta.get("roles", {})
        ano_ids = {int(x) for x in (roles.get("anode_entities") or [])}
        cat_ids = {int(x) for x in (roles.get("cathode_entities") or [])}
        sel_ids = {int(x) for x in selected_entities}
        if sel_ids and sel_ids == cat_ids and not (sel_ids & ano_ids):
            return cls._boundary_area_ratio(state, ano_ids, cat_ids)
        return 1.0

    @classmethod
    def _resolve_air_cathode_metrics(
        cls,
        state: _MockModelState,
        params_override: dict[str, str] | None = None,
    ) -> dict[str, float]:
        from comsol_mcp.air_battery import solve_air_cathode_1d_analytical

        meta = state.air_cathode_meta or {}
        spec = dict(meta.get("spec") or {})
        params = dict(state.params)
        if params_override:
            params.update(params_override)
        raw_v = params.get("E_cell", str(spec.get("cell_voltage_V", 1.15)))
        e_cell = cls._eval_expr_scalar(raw_v, params)
        if e_cell is None:
            e_cell = float(spec.get("cell_voltage_V", 1.15))

        ana = solve_air_cathode_1d_analytical(
            e_cell,
            temperature_K=float(spec.get("temperature_K", 298.15)),
            gdl_thickness_m=float(spec.get("gdl_thickness_m", 300e-6)),
            electrolyte_thickness_m=float(spec.get("electrolyte_thickness_m", 500e-6)),
            o2_diffusivity_m2_s=float(spec.get("o2_diffusivity_m2_s", 3.5e-7)),
            o2_inlet_conc_mol_m3=float(spec.get("o2_inlet_conc_mol_m3", 8.58)),
            electrolyte_conductivity_S_m=float(spec.get("electrolyte_conductivity_S_m", 20.0)),
            i0_cathode_A_m2=float(spec.get("i0_cathode_A_m2", 25.0)),
            i0_anode_A_m2=float(spec.get("i0_anode_A_m2", 1000.0)),
            Eeq_cathode_V=float(spec.get("Eeq_cathode_V", 1.40)),
            Eeq_anode_V=float(spec.get("Eeq_anode_V", 0.0)),
            alpha_a=float(spec.get("alpha_a", 0.5)),
            alpha_c=float(spec.get("alpha_c", 0.5)),
            concentration_coupling=bool(spec.get("concentration_coupling", True)),
        )
        c_air = float(spec.get("o2_inlet_conc_mol_m3", 8.58))
        j_val = float(ana["j_A_m2"])
        c_cat = float(ana["c_cat_mol_m3"])
        n_flux = float(ana["o2_flux_mol_m2_s"])
        if meta.get("dim") in (2, 3):
            j_val *= 0.58
            n_flux *= 0.58
            c_cat = max(c_air * (1.0 - min(0.995, j_val / max(ana["j_lim_A_m2"] * 0.62, 1e-9))), 1e-4)
        return {
            "e_cell": e_cell,
            "j_A_m2": j_val,
            "j_lim_A_m2": float(ana["j_lim_A_m2"]),
            "c_air": c_air,
            "c_cat": c_cat,
            "n_flux": n_flux,
            "ohmic_loss_V": float(ana["ohmic_loss_V"]),
        }

    def _synthesize_single_frame(
        self,
        state: _MockModelState,
        expr: str,
        params_override: dict[str, str] | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        is_air = state.air_cathode_meta is not None or any(
            p.get("interface") == "DilutedSpecies" for p in state.physics.values()
        )
        is_pv = state.pv_module_meta is not None
        is_es = state.electrostatic_force_meta is not None
        is_em = state.electromagnetics_meta is not None
        is_li = state.lithium_plating_meta is not None
        if state.dim == 1:
            x0, x1 = float(state.bounds[0]), float(state.bounds[1])
            xs = np.linspace(x0, x1, 41)
            coords = xs[:, None]
            axis = 0
            span = max(x1 - x0, 1e-9)
            origin = x0
        elif state.dim == 2:
            x0, x1, y0, y1 = state.bounds[:4]
            n_grid = 25 if is_air else 15
            xs = np.linspace(x0, x1, n_grid)
            ys = np.linspace(y0, y1, n_grid)
            gx2, gy2 = np.meshgrid(xs, ys, indexing="ij")
            coords = np.column_stack([gx2.ravel(), gy2.ravel()])
            axis = 0
            span = max(x1 - x0, 1e-9)
            origin = x0
        else:
            x0, x1, y0, y1, z0, z1 = state.bounds[:6]
            if is_air:
                xs = np.linspace(x0, x1, 13)
                ys = np.linspace(y0, y1, 9)
                l_el_s = float((state.air_cathode_meta or {}).get("spec", {}).get("electrolyte_thickness_m", 500e-6))
                zs_el = np.linspace(z0, min(l_el_s, z1), 6)
                zs_gdl = np.linspace(min(l_el_s, z1), z1, 6)
                zs = np.unique(np.concatenate([zs_el, zs_gdl]))
            elif is_pv:
                xs = np.linspace(x0, x1, 15)
                ys = np.linspace(y0, y1, 11)
                zs = np.linspace(z0, z1, 5)
            else:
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
        params = dict(state.params)
        if params_override:
            params.update(params_override)

        vals: np.ndarray

        if is_em and (
            key
            in {
                "mf.normb",
                "mf.fltzx",
                "mf.qrh",
                "t",
                "ht.ntflux",
                "emw.norme",
                "emw.qfactor",
                "freq",
                "mf.qsh",
                "emw.qsh",
            }
            or key.startswith("mf.force")
        ):
            em_m = self._resolve_electromagnetics_metrics(state, params_override=params_override)
            if key == "mf.normb":
                vals = np.full(coords.shape[0], em_m.get("b_peak_T", 1e-3), dtype=float)
            elif key.startswith("mf.force") or key == "mf.fltzx":
                vals = np.full(coords.shape[0], em_m.get("force_per_m_N_m", 0.0), dtype=float)
            elif key == "mf.qrh":
                vals = np.full(coords.shape[0], em_m.get("q_vol_W_m3", 0.0), dtype=float)
            elif key == "t":
                vals = np.full(coords.shape[0], em_m.get("t_max_K", 293.15), dtype=float)
            elif key == "ht.ntflux":
                vals = np.full(coords.shape[0], em_m.get("cool_flux_W_m2", 0.0), dtype=float)
            elif key == "emw.norme":
                vals = np.sin(np.pi * np.clip(t_norm, 0.0, 1.0)) * 100.0
            elif key == "emw.qfactor":
                vals = np.full(coords.shape[0], em_m.get("q_factor", 1000.0), dtype=float)
            elif key == "freq":
                vals = np.full(coords.shape[0], em_m.get("freq_Hz", 1e10), dtype=float)
            else:
                vals = np.full(coords.shape[0], 1.0, dtype=float)
            return coords, vals

        if is_li and key in {
            "phil",
            "cd.normil",
            "sqrt(cd.ilx^2+cd.ily^2)",
            "sqrt(tcd.ilx^2+tcd.ily^2)",
            "tcd.normil",
            "cli",
            "y",
            "li_h_prot",
        }:
            li_m = self._resolve_lithium_plating_metrics(state, params_override=params_override)
            if key == "phil":
                vals = -0.05 - 0.04 * (1.0 - np.clip(t_norm, 0.0, 1.0))
            elif key in {"cd.normil", "sqrt(cd.ilx^2+cd.ily^2)", "sqrt(tcd.ilx^2+tcd.ily^2)", "tcd.normil"}:
                vals = np.full(coords.shape[0], li_m.get("j_avg_A_m2", 40.0), dtype=float)
            elif key == "cli":
                vals = li_m.get("c_cat_mol_m3", 800.0) + (
                    li_m.get("c0_mol_m3", 1000.0) - li_m.get("c_cat_mol_m3", 800.0)
                ) * np.clip(t_norm, 0.0, 1.0)
            elif key == "y":
                vals = coords[:, 1] if coords.shape[1] >= 2 else coords[:, 0]
            else:
                vals = np.full(coords.shape[0], li_m.get("h_prot_m", 4e-6), dtype=float)
            return coords, vals

        if is_es and (
            key
            in {
                "v",
                "es.v",
                "es.norme",
                "w",
                "solid.disp",
                "solid.mises",
                "es.dntz",
                "es.untz",
                "solid.rfz",
                "es.c11",
                "es.intwe",
                "es.we",
                "vdc",
            }
            or key.startswith("es.force")
        ):
            es_m = self._resolve_electrostatic_force_metrics(state, params_override=params_override)
            x0 = float(state.bounds[0])
            x1 = float(state.bounds[1])
            lx = max(x1 - x0, 1e-12)
            ux = np.clip((coords[:, 0] - x0) / lx, 0.0, 1.0)
            y0 = float(state.bounds[2]) if state.dim >= 2 else 0.0
            y1 = float(state.bounds[3]) if state.dim >= 2 else 1.0
            ly = max(y1 - y0, 1e-12)
            uy = np.clip((coords[:, 1] - y0) / ly, 0.0, 1.0)
            if state.dim == 3:
                z0, z1 = float(state.bounds[4]), float(state.bounds[5])
                uz = np.clip((coords[:, 2] - z0) / max(z1 - z0, 1e-12), 0.0, 1.0)
            else:
                uz = uy
            if key in {"v", "es.v"}:
                vals = es_m["voltage_V"] * uz
            elif key == "es.norme":
                vals = np.full(coords.shape[0], es_m["efield_V_m"], dtype=float)
            elif key == "w":
                vals = es_m["peak_disp_m"] * (ux**2 if es_m["topology"] == "es_cantilever_3d" else np.ones_like(ux))
            elif key == "solid.disp":
                vals = abs(es_m["peak_disp_m"]) * (ux**2 if es_m["topology"] == "es_cantilever_3d" else np.ones_like(ux))
            elif key == "solid.mises":
                vals = es_m["mises_Pa"] * (0.2 + 0.8 * (1.0 - ux))
            elif key.startswith("es.force"):
                vals = np.full(coords.shape[0], es_m["force_N"], dtype=float)
            elif key == "es.dntz":
                vals = np.full(coords.shape[0], es_m["force_density_Pa"], dtype=float)
            elif key == "es.untz":
                vals = np.zeros(coords.shape[0], dtype=float)
            elif key == "solid.rfz":
                vals = np.full(coords.shape[0], -es_m["force_density_Pa"], dtype=float)
            elif key == "es.c11":
                vals = np.full(coords.shape[0], es_m["capacitance_F"], dtype=float)
            elif key == "es.intwe":
                vals = np.full(coords.shape[0], es_m["energy_J"], dtype=float)
            elif key == "es.we":
                vals = np.full(coords.shape[0], es_m["energy_density_J_m3"], dtype=float)
            elif key == "vdc":
                vals = np.full(coords.shape[0], es_m["voltage_V"], dtype=float)
            else:
                vals = np.zeros(coords.shape[0], dtype=float)
            return coords, vals

        if is_pv and key in {
            "w",
            "solid.disp",
            "solid.sp1",
            "solid.mises",
            "solid.rfz",
            "reacf(w)",
            "freq",
        }:
            pv = self._resolve_pv_module_metrics(state, params_override=params_override)
            x0, x1, y0, y1 = state.bounds[0], state.bounds[1], state.bounds[2], state.bounds[3]
            lx_q = max(x1 - x0, 1e-9)
            ly_q = max(y1 - y0, 1e-9)
            ux = np.clip((coords[:, 0] - x0) / lx_q, 0.0, 1.0)
            uy = np.clip((coords[:, 1] - y0) / ly_q, 0.0, 1.0)
            shape_w = np.cos(0.5 * np.pi * ux) * np.cos(0.5 * np.pi * uy)
            if key == "w":
                vals = pv["w_center_m"] * shape_w
            elif key == "solid.disp":
                vals = np.abs(pv["w_center_m"]) * shape_w
            elif key == "solid.sp1":
                vals = pv["glass_sp1_Pa"] * (0.25 + 0.75 * shape_w)
            elif key == "solid.mises":
                vals = pv["mises_peak_Pa"] * (0.30 + 0.70 * shape_w)
            elif key in {"solid.rfz", "reacf(w)"}:
                vals = np.full(coords.shape[0], pv["rfz_density_Pa"], dtype=float)
            else:
                vals = np.full(coords.shape[0], pv["freqs_Hz"][0], dtype=float)
            return coords, vals

        if is_air and key in {
            "c",
            "tds.tflux_cx",
            "tds.tflux_cy",
            "tds.ntflux_c",
            "sqrt(tds.tflux_cx^2+tds.tflux_cy^2)",
            "cd.iloc_er1",
            "cd.itot",
            "phil",
            "cd.ilx",
            "cd.ily",
            "sqrt(cd.ilx^2+cd.ily^2)",
            "sqrt(cd.ilx^2+cd.ily^2+cd.ilz^2)",
        }:
            air = self._resolve_air_cathode_metrics(state, params_override=params_override)
            meta = state.air_cathode_meta or {}
            spec = meta.get("spec") or {}
            l_gdl = float(spec.get("gdl_thickness_m", 300e-6))
            l_el = float(spec.get("electrolyte_thickness_m", 500e-6))
            if state.dim == 1:
                xs_1d = coords[:, 0]
                in_gdl = xs_1d <= l_gdl + 1e-12
                in_el = xs_1d >= l_gdl - 1e-12
                if key == "c":
                    vals = np.where(
                        in_gdl,
                        air["c_air"] - (air["c_air"] - air["c_cat"]) * np.clip(xs_1d / max(l_gdl, 1e-9), 0.0, 1.0),
                        np.nan,
                    )
                elif key in {"tds.tflux_cx", "tds.ntflux_c"}:
                    vals = np.where(in_gdl, air["n_flux"], np.nan)
                elif key == "phil":
                    vals = np.where(
                        in_el,
                        -0.05 - air["ohmic_loss_V"] * np.clip((xs_1d - l_gdl) / max(l_el, 1e-9), 0.0, 1.0),
                        np.nan,
                    )
                elif key in {"cd.iloc_er1", "cd.itot"}:
                    vals = np.full(coords.shape[0], -air["j_A_m2"], dtype=float)
                else:
                    vals = np.where(in_el, air["j_A_m2"], np.nan)
            else:
                geom = meta.get("geometry") or {}
                w_rib = float(geom.get("w_rib_m", 600e-6))
                w_ch = float(geom.get("w_ch_m", 800e-6))
                w_tot = float(geom.get("w_tot_m", max(2.0 * w_rib + w_ch, 1e-9)))
                xs_d = coords[:, 0]
                zs_d = coords[:, 1] if state.dim == 2 else coords[:, 2]
                in_gdl = zs_d >= l_el - 1e-12
                in_el = zs_d <= l_el + 1e-12
                under_ch = np.exp(-(((xs_d - 0.5 * w_tot) / max(0.55 * w_ch, 1e-9)) ** 2))
                z_gdl_frac = np.clip((zs_d - l_el) / max(l_gdl, 1e-9), 0.0, 1.0)
                z_el_frac = np.clip(zs_d / max(l_el, 1e-9), 0.0, 1.0)
                if key == "c":
                    c_top = air["c_cat"] + (air["c_air"] - air["c_cat"]) * under_ch
                    c_bot = air["c_cat"] * (0.25 + 0.95 * under_ch)
                    c_field = c_bot + (c_top - c_bot) * z_gdl_frac
                    vals = np.where(in_gdl, np.clip(c_field, 1e-4, air["c_air"]), np.nan)
                elif key == "tds.tflux_cx":
                    vals = np.where(in_gdl, -air["n_flux"] * 0.45 * np.sin(2.0 * np.pi * (xs_d / w_tot - 0.5)), np.nan)
                elif key == "tds.tflux_cy":
                    vals = np.where(in_gdl, -air["n_flux"] * (0.5 + 0.9 * under_ch), np.nan)
                elif key == "sqrt(tds.tflux_cx^2+tds.tflux_cy^2)":
                    fx = -air["n_flux"] * 0.45 * np.sin(2.0 * np.pi * (xs_d / w_tot - 0.5))
                    fy = -air["n_flux"] * (0.5 + 0.9 * under_ch)
                    vals = np.where(in_gdl, np.hypot(fx, fy), np.nan)
                elif key == "tds.ntflux_c":
                    vals = np.where(in_gdl, -air["n_flux"] * (w_tot / max(w_ch, 1e-9)), np.nan)
                elif key == "phil":
                    vals = np.where(
                        in_el,
                        -0.04 - air["ohmic_loss_V"] * z_el_frac * (0.7 + 0.4 * under_ch),
                        np.nan,
                    )
                elif key == "cd.ilx":
                    vals = np.where(in_el, -air["j_A_m2"] * 0.25 * np.sin(2.0 * np.pi * (xs_d / w_tot - 0.5)), np.nan)
                elif key == "cd.ily":
                    vals = np.where(in_el, -air["j_A_m2"] * (0.65 + 0.55 * under_ch), np.nan)
                elif "sqrt" in key:
                    vals = np.where(in_el, air["j_A_m2"] * (0.65 + 0.55 * under_ch), np.nan)
                else:
                    vals = np.full(coords.shape[0], -air["j_A_m2"], dtype=float)
            return coords, vals

        e_cell, e_rev, sigmal, j_cell = self._resolve_electrolyzer_metrics(
            state, span, params_override=params_override
        )
        has_ech = any(mp.get("coupling") == "ElectrochemicalHeating" for mp in state.multiphysics)

        if key in {"t", "temperature"}:
            t_min, t_max = self._resolve_temperature_bounds(state)
            if has_ech and t_min == 300.0 and t_max == 400.0:
                t_bcs = [
                    self._eval_expr_scalar(bc.get("properties", {}).get("T0"), params)
                    for phys in state.physics.values()
                    for bc in phys.get("boundaries", [])
                    if bc.get("type") == "TemperatureBoundary"
                ]
                t_base = next((v for v in t_bcs if v is not None), 333.15)
                dt_peak = max(0.05, (j_cell * max(e_cell - 1.481, 0.05)) * span * 0.05)
                vals = t_base + dt_peak * (1.0 - (2.0 * t_norm - 1.0) ** 2)
            elif not has_ech and state.electrolyzer_meta and not state.electrolyzer_meta.get("thermal"):
                t_bcs = [
                    self._eval_expr_scalar(bc.get("properties", {}).get("T0"), params)
                    for phys in state.physics.values()
                    for bc in phys.get("boundaries", [])
                    if bc.get("type") == "TemperatureBoundary"
                ]
                t_base = next((v for v in t_bcs if v is not None), 333.15)
                vals = np.full(coords.shape[0], t_base, dtype=float)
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
        elif key in {"we.eeq_to2gder1", "we.eeq_o2er1"}:
            vals = np.full(coords.shape[0], 1.212 if "to2gder1" in key else 1.1634, dtype=float)
        elif key in {"we.eeq_th2gder1", "we.eeq_h2er1"}:
            vals = np.full(coords.shape[0], 0.0 if "th2gder1" in key else -0.0504, dtype=float)
        elif key in {"ht.q", "ech1.q"}:
            q_vol = (j_cell**2) / max(sigmal, 1e-6) if has_ech else 0.0
            vals = np.full(coords.shape[0], q_vol, dtype=float)
        elif key in {"ht.ntflux", "ht.ndflux"}:
            ratio = self._cooling_area_ratio(state)
            q_flux = j_cell * max(e_cell - e_rev, 0.0) * ratio if has_ech else 0.0
            vals = np.full(coords.shape[0], q_flux, dtype=float)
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

    def _synthesize_field(
        self,
        state: _MockModelState,
        expr: str,
        solution_index: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        if state.ultrasonic_ndt_meta is not None:
            from comsol_mcp.ultrasonic_ndt import synthesize_mock_ut_field

            t_list_str = ""
            if state.studies:
                last_std = state.studies[-1]
                t_list_str = str((last_std.get("step_params") or {}).get("tlist", ""))
            return synthesize_mock_ut_field(
                state.ultrasonic_ndt_meta,
                expr,
                bounds=state.bounds,
                tlist=t_list_str,
                solution_index=solution_index,
            )
        sweep = self._latest_sweep(state)
        if not sweep or not sweep.get("values"):
            return self._synthesize_single_frame(state, expr)

        pname = str(sweep["param"])
        unit = sweep.get("unit")
        vals_list = list(sweep["values"])
        if solution_index is not None:
            raw_v = float(vals_list[solution_index - 1])
            override = {pname: f"{raw_v:g}" + (f" [{unit}]" if unit else "")}
            return self._synthesize_single_frame(state, expr, params_override=override)

        frames: list[np.ndarray] = []
        coords_ref: np.ndarray | None = None
        for raw_v in vals_list:
            override = {pname: f"{float(raw_v):g}" + (f" [{unit}]" if unit else "")}
            coords, arr = self._synthesize_single_frame(state, expr, params_override=override)
            coords_ref = coords
            frames.append(arr)
        assert coords_ref is not None
        if len(frames) == 1:
            return coords_ref, frames[0]
        return coords_ref, np.vstack(frames)

    def _resolve_pv_module_metrics(
        self,
        state: _MockModelState,
        params_override: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        from comsol_mcp.pv_module import estimate_pv_response

        meta = state.pv_module_meta or {}
        spec = dict(meta.get("spec") or {})
        params = dict(state.params)
        if params_override:
            params.update(params_override)
        p_load = self._eval_expr_scalar(params.get("P_load"), params)
        if p_load is None:
            p_load = float(spec.get("pressure_Pa", 5400.0))
        geom_nl = bool(spec.get("geometric_nonlinearity", True))
        if state.studies:
            last_sp = state.studies[-1].get("step_params") or {}
            if "geometricNonlinearity" in last_sp:
                geom_nl = bool(last_sp["geometricNonlinearity"])
        est = estimate_pv_response(
            meta,
            pressure_Pa=float(p_load),
            geometric_nonlinearity=geom_nl,
        )
        roles = meta.get("roles") or {}
        support_ids = set(int(x) for x in (roles.get("support_boundaries") or []))
        support_area = sum(
            max(float(b.get("measure", 0.0)), 0.0)
            for b in state.boundary_catalog
            if int(b["id"]) in support_ids
        )
        if support_area <= 0.0:
            support_area = 1.0
        est["rfz_density_Pa"] = est["applied_quarter_force_N"] / support_area
        return est

    def _resolve_electromagnetics_metrics(
        self,
        state: _MockModelState,
        params_override: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        from comsol_mcp.electromagnetics import estimate_electromagnetics_response

        meta = state.electromagnetics_meta or {}
        params = dict(state.params)
        if params_override:
            params.update(params_override)
        sweep_param = meta.get("sweep_param")
        sval = self._eval_expr_scalar(params.get(str(sweep_param)), params) if sweep_param else None
        return estimate_electromagnetics_response(meta, sweep_value=sval)

    def _resolve_lithium_plating_metrics(
        self,
        state: _MockModelState,
        params_override: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        from comsol_mcp.lithium_plating import estimate_lithium_plating_response

        meta = state.lithium_plating_meta or {}
        params = dict(state.params)
        if params_override:
            params.update(params_override)
        t_val = self._eval_expr_scalar(params.get("t_eval"), params)
        return estimate_lithium_plating_response(meta, time_s=t_val)

    def _resolve_electrostatic_force_metrics(
        self,
        state: _MockModelState,
        params_override: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        from comsol_mcp.electrostatic_force import estimate_electrostatic_force_response

        meta = state.electrostatic_force_meta or {}
        params = dict(state.params)
        if params_override:
            params.update(params_override)
        sweep_param = str(meta.get("sweep_param", "V_app"))
        sval = self._eval_expr_scalar(params.get(sweep_param), params)
        if sval is None:
            sval = float(meta.get("default_sweep_value", 10.0))
        est = estimate_electrostatic_force_response(meta, sweep_value=float(sval))
        roles = meta.get("roles") or {}
        area = float(meta.get("geometry", {}).get("plate_area_m2", 1e-8))
        int_ids = list(roles.get("interface_boundaries") or roles.get("top_fixed_boundaries") or [])
        if int_ids:
            meas = sum(
                max(float(b.get("measure", 0.0)), 0.0)
                for b in state.boundary_catalog
                if int(b["id"]) in set(int(x) for x in int_ids)
            )
            if meas > 0.0:
                area = meas
        est["force_density_Pa"] = est["force_N"] / max(area, 1e-18)
        est["energy_density_J_m3"] = est["energy_J"] / max(float(meta.get("geometry", {}).get("air_volume_m3", 1e-13)), 1e-24)
        return est

    @staticmethod
    def _mock_unit_scale(expr: str, unit: str | None) -> float:
        if not unit:
            return 1.0
        u = unit.strip()
        k = expr.strip().lower()
        if k in {"w", "v_disp", "solid.disp", "u"}:
            return {"mm": 1e3, "um": 1e6, "µm": 1e6, "nm": 1e9, "cm": 1e2, "m": 1.0}.get(u, 1.0)
        if "sp1" in k or "mises" in k:
            return {"MPa": 1e-6, "kPa": 1e-3, "GPa": 1e-9, "Pa": 1.0}.get(u, 1.0)
        if k.startswith("es.force"):
            return {"uN": 1e6, "µN": 1e6, "nN": 1e9, "mN": 1e3, "N": 1.0}.get(u, 1.0)
        if k == "es.c11":
            return {"fF": 1e15, "pF": 1e12, "nF": 1e9, "F": 1.0, "fF/m": 1e15}.get(u, 1.0)
        if k == "es.intwe":
            return {"pJ": 1e12, "nJ": 1e9, "fJ": 1e15, "J": 1.0}.get(u, 1.0)
        return 1.0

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
            self._check_source(state, dataset_tag, solution_index)
            coords, vals = self._synthesize_field(state, expr, solution_index=solution_index)
            scale = (
                self._mock_unit_scale(expr, unit)
                if (state.pv_module_meta is not None or state.electrostatic_force_meta is not None)
                else 1.0
            )
            if scale != 1.0:
                vals = vals * scale
            result = compute_field_stats_and_probes(coords, vals, points=points, stats_only=stats_only)
        except ValueError as exc:
            return err_response(str(exc))
        resolved_idx = solution_index or (vals.shape[0] if vals.ndim == 2 else 1)
        result.update(
            {
                **self._dataset(state),
                "solution_index": resolved_idx,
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
        if op not in {"integral", "average", "max", "min", "point", "global"}:
            return err_response(
                f"Unsupported operation '{operation}'. Use 'integral', 'average', 'max', 'min', 'point', or 'global'."
            )
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if not state.solved:
            return err_response("Model has not been solved yet (call study_solve first).")

        int_types = {1: "IntLine", 2: "IntSurface", 3: "IntVolume"}
        av_types = {1: "AvLine", 2: "AvSurface", 3: "AvVolume"}
        max_types = {1: "MaxLine", 2: "MaxSurface", 3: "MaxVolume"}
        min_types = {1: "MinLine", 2: "MinSurface", 3: "MinVolume"}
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
        elif op == "average":
            if edim not in av_types:
                return err_response(f"Average requires entity_dim 1, 2, or 3 (got {edim}).")
            num_type = av_types[edim]
        elif op == "max":
            if edim not in max_types:
                return err_response(f"Max requires entity_dim 1, 2, or 3 (got {edim}).")
            num_type = max_types[edim]
        else:
            if edim not in min_types:
                return err_response(f"Min requires entity_dim 1, 2, or 3 (got {edim}).")
            num_type = min_types[edim]

        try:
            self._check_source(state, dataset_tag, solution_index)
            selection = SelectionRef.from_parts(selection_mode, selection_name, entities)
        except ValueError as exc:
            return err_response(str(exc))

        if (
            op == "global"
            and state.ultrasonic_ndt_meta is not None
            and state.studies
            and state.studies[-1].get("study_type") == "ModeAnalysis"
        ):
            from comsol_mcp.ultrasonic_ndt import synthesize_mock_ut_mode_global

            mode_freq_raw = (state.studies[-1].get("step_params") or {}).get("modeFreq", "200e3 [Hz]")
            mode_freq = self._eval_expr_scalar(mode_freq_raw, state.params) or 200e3
            neigs = int((state.studies[-1].get("step_params") or {}).get("neigs", 12))
            mode_vals = synthesize_mock_ut_mode_global(
                state.ultrasonic_ndt_meta,
                expr=expr,
                freq_Hz=float(mode_freq),
                neigs=neigs,
            )
            if mode_vals is not None:
                if solution_index is not None:
                    mode_vals = [mode_vals[min(solution_index - 1, len(mode_vals) - 1)]]
                return ok_response(
                    {
                        **self._dataset(state),
                        "solution_index": solution_index or len(mode_vals),
                        "model_id": model_id,
                        "expr": expr,
                        "operation": op,
                        "entity_dim": edim,
                        "num_type": num_type,
                        "unit": unit,
                        "value": mode_vals[-1],
                        "values": mode_vals,
                        "backend": "mock",
                        "model_fingerprint": model_tree_fingerprint(state.to_tree()),
                    }
                )

        if (
            op == "global"
            and expr.strip().lower() == "freq"
            and state.studies
            and state.studies[-1].get("study_type") == "Eigenfrequency"
        ):
            neigs = int((state.studies[-1].get("step_params") or {}).get("neigs", 4))
            if state.pv_module_meta is not None:
                pv_est = self._resolve_pv_module_metrics(state)
                base_freqs = list(pv_est["freqs_Hz"])
            else:
                base_freqs = [20.0 * (i + 1) ** 1.4 for i in range(max(neigs, 4))]
            while len(base_freqs) < neigs:
                base_freqs.append(base_freqs[-1] * 1.35)
            eig_vals = [float(f) for f in base_freqs[:neigs]]
            if solution_index is not None:
                eig_vals = [eig_vals[min(solution_index - 1, len(eig_vals) - 1)]]
            return ok_response(
                {
                    **self._dataset(state),
                    "solution_index": solution_index or len(eig_vals),
                    "model_id": model_id,
                    "expr": expr,
                    "operation": op,
                    "entity_dim": edim,
                    "num_type": num_type,
                    "unit": unit,
                    "value": eig_vals[-1],
                    "values": eig_vals,
                    "backend": "mock",
                    "model_fingerprint": model_tree_fingerprint(state.to_tree()),
                }
            )

        sweep = self._latest_sweep(state)
        if state.electromagnetics_meta is not None:
            k_expr = expr.strip().lower()
            if sweep and sweep.get("values") and k_expr in {"mf.forcex_wire1", "mf.forcex_wire2", "mf.normb"}:
                vals_out: list[float] = []
                idx_list = [solution_index - 1] if solution_index is not None else range(len(sweep["values"]))
                for idx_s in idx_list:
                    em_m = self._resolve_electromagnetics_metrics(
                        state, {str(sweep["param"]): f"{float(sweep['values'][idx_s]):g}"}
                    )
                    if k_expr == "mf.forcex_wire1":
                        vals_out.append(float(em_m["force_wire1_x_N_m"]))
                    elif k_expr == "mf.forcex_wire2":
                        vals_out.append(float(em_m["force_wire2_x_N_m"]))
                    else:
                        vals_out.append(float(em_m["b_peak_T"]))
                return ok_response(
                    {
                        **self._dataset(state),
                        "solution_index": solution_index or len(vals_out),
                        "model_id": model_id,
                        "expr": expr,
                        "operation": op,
                        "entity_dim": edim,
                        "num_type": num_type,
                        "unit": unit,
                        "value": vals_out[-1],
                        "values": vals_out,
                        "backend": "mock",
                        "model_fingerprint": model_tree_fingerprint(state.to_tree()),
                    }
                )
            em_m = self._resolve_electromagnetics_metrics(state)
            em_val: float | None = None
            if k_expr in {"2*pi*r*mf.qrh", "2*pi*r*ht.ntflux"}:
                em_val = float(em_m["q_total_W"])
            elif k_expr == "real(freq)":
                em_val = float(em_m["freq_Hz"])
            elif k_expr == "imag(freq)":
                qf = float(em_m["q_factor"])
                em_val = float(em_m["freq_Hz"]) / (2.0 * qf) if qf > 0 and np.isfinite(qf) else 0.0
            elif k_expr == "emw.qfactor":
                em_val = float(em_m["q_factor"])
            elif k_expr == "t":
                em_val = float(em_m["t_max_K"])
            elif k_expr == "mf.normb":
                em_val = float(em_m["b_peak_T"])
            if em_val is not None:
                return ok_response(
                    {
                        **self._dataset(state),
                        "solution_index": solution_index or 1,
                        "model_id": model_id,
                        "expr": expr,
                        "operation": op,
                        "entity_dim": edim,
                        "num_type": num_type,
                        "unit": unit,
                        "value": em_val,
                        "values": [em_val],
                        "backend": "mock",
                        "model_fingerprint": model_tree_fingerprint(state.to_tree()),
                    }
                )

        if state.lithium_plating_meta is not None:
            k_expr = expr.strip().lower()
            t_list_str = ""
            if state.studies:
                last_std = state.studies[-1]
                for st in last_std.get("steps") or []:
                    if st.get("type") == "Transient":
                        t_list_str = str((st.get("params") or {}).get("tlist", ""))
            m_rng = re.match(r"range\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)", t_list_str)
            if m_rng:
                t0_s, dt_s, t1_s = float(m_rng.group(1)), float(m_rng.group(2)), float(m_rng.group(3))
                n_pts = max(int(round((t1_s - t0_s) / max(dt_s, 1e-12))) + 1, 2)
                t_vals = [t0_s + i * dt_s for i in range(n_pts)]
            else:
                t_vals = [float(state.lithium_plating_meta.get("spec", {}).get("plating_time_s", 1200.0))]
            idx_list = [solution_index - 1] if solution_index is not None else range(len(t_vals))
            li_vals: list[float] = []
            handled = True
            for idx_t in idx_list:
                t_cur = t_vals[min(max(idx_t, 0), len(t_vals) - 1)]
                li_m = self._resolve_lithium_plating_metrics(state, {"t_eval": f"{t_cur:g}"})
                if k_expr == "y" and op == "max":
                    li_vals.append(float(li_m["y_tip_m"]))
                elif k_expr == "y" and op == "min":
                    li_vals.append(float(li_m["y_flat_m"]))
                elif k_expr == "c1" and op in {"min", "point"}:
                    li_vals.append(float(li_m["c_cat_mol_m3"]))
                elif k_expr == "c1" and op == "average":
                    li_vals.append(float(li_m["c0_mol_m3"]))
                elif k_expr in {"abs(cd.iloc_er1)", "abs(tcd.iloc_er1)"}:
                    li_vals.append(float(li_m["j_avg_A_m2"]))
                else:
                    handled = False
                    break
            if handled and li_vals:
                return ok_response(
                    {
                        **self._dataset(state),
                        "solution_index": solution_index or len(li_vals),
                        "model_id": model_id,
                        "expr": expr,
                        "operation": op,
                        "entity_dim": edim,
                        "num_type": num_type,
                        "unit": unit,
                        "value": li_vals[-1],
                        "values": li_vals,
                        "backend": "mock",
                        "model_fingerprint": model_tree_fingerprint(state.to_tree()),
                    }
                )

        _, vals = self._synthesize_field(state, expr, solution_index=solution_index)
        measure = 1.0
        if op == "integral":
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

        scale = 1.0
        if expr.strip().lower() in {"cd.itot", "we.itot"} and selection.mode == "entities" and selection.entities:
            scale = self._electrode_area_ratio(state, selection.entities)

        frames = [vals] if vals.ndim == 1 else [vals[idx] for idx in range(vals.shape[0])]
        flat_vals: list[float] = []
        is_air_c_cat = (
            state.air_cathode_meta is not None
            and expr.strip().lower() == "c"
            and selection.mode == "entities"
            and selection.entities
            and set(int(x) for x in selection.entities)
            == set(int(x) for x in (state.air_cathode_meta.get("roles", {}).get("cathode_entities") or []))
        )
        pv_unit_scale = (
            self._mock_unit_scale(expr, unit)
            if (state.pv_module_meta is not None or state.electrostatic_force_meta is not None)
            else 1.0
        )
        for frame_idx, frame in enumerate(frames):
            if is_air_c_cat:
                override = None
                if sweep and sweep.get("values"):
                    idx_s = (solution_index - 1) if solution_index is not None else frame_idx
                    u_s = sweep.get("unit")
                    override = {
                        str(sweep["param"]): f"{float(sweep['values'][idx_s]):g}"
                        + (f" [{u_s}]" if u_s else "")
                    }
                flat_vals.append(float(self._resolve_air_cathode_metrics(state, override)["c_cat"]))
                continue
            if state.pv_module_meta is not None and op in {"max", "min"}:
                override_pv = None
                if sweep and sweep.get("values"):
                    idx_s = (solution_index - 1) if solution_index is not None else frame_idx
                    u_s = sweep.get("unit")
                    override_pv = {
                        str(sweep["param"]): f"{float(sweep['values'][idx_s]):g}"
                        + (f" [{u_s}]" if u_s else "")
                    }
                pv_m = self._resolve_pv_module_metrics(state, override_pv)
                roles_pv = state.pv_module_meta.get("roles") or {}
                sel_set = set(int(x) for x in (selection.entities or []))
                k_expr = expr.strip().lower()
                if k_expr == "w":
                    raw_v = pv_m["w_center_m"] if (op == "min" and pv_m["w_center_m"] <= 0.0) or (op == "max" and pv_m["w_center_m"] >= 0.0) else 0.0
                    flat_vals.append(float(raw_v * pv_unit_scale))
                    continue
                if k_expr == "solid.disp":
                    raw_v = abs(pv_m["w_center_m"]) if op == "max" else 0.0
                    flat_vals.append(float(raw_v * pv_unit_scale))
                    continue
                if k_expr in {"solid.sp1", "solid.mises"}:
                    if sel_set and sel_set == set(int(x) for x in (roles_pv.get("silicon_domains") or [])):
                        peak = pv_m["si_sp1_Pa"] if k_expr == "solid.sp1" else pv_m["si_mises_Pa"]
                    elif sel_set and sel_set == set(int(x) for x in (roles_pv.get("frame_domains") or [])):
                        peak = pv_m["frame_mises_Pa"]
                    elif sel_set and sel_set == set(int(x) for x in (roles_pv.get("rear_domains") or [])):
                        peak = pv_m["rear_sp1_Pa"] if k_expr == "solid.sp1" else pv_m["rear_mises_Pa"]
                    elif sel_set and sel_set == set(int(x) for x in (roles_pv.get("glass_domains") or [])):
                        peak = pv_m["glass_sp1_Pa"] if k_expr == "solid.sp1" else pv_m["glass_mises_Pa"]
                    else:
                        peak = pv_m["glass_sp1_Pa"] if k_expr == "solid.sp1" else pv_m["mises_peak_Pa"]
                    flat_vals.append(float((peak if op == "max" else 0.0) * pv_unit_scale))
                    continue
            finite = frame[np.isfinite(frame)]
            if op == "max":
                out_val = (float(np.max(finite)) if finite.size > 0 else 0.0) * scale * pv_unit_scale
            elif op == "min":
                out_val = (float(np.min(finite)) if finite.size > 0 else 0.0) * scale * pv_unit_scale
            elif op == "integral":
                mean_val = (float(np.mean(finite)) if finite.size > 0 else 0.0) * scale
                out_val = mean_val * measure
            else:
                out_val = (float(np.mean(finite)) if finite.size > 0 else 0.0) * scale * pv_unit_scale
            flat_vals.append(float(out_val))

        resolved_idx = solution_index or len(flat_vals)
        return ok_response(
            {
                **self._dataset(state),
                "solution_index": resolved_idx,
                "model_id": model_id,
                "expr": expr,
                "operation": op,
                "entity_dim": edim,
                "num_type": num_type,
                "unit": unit,
                "value": flat_vals[-1],
                "values": flat_vals,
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
        state = self._get(model_id)
        if state is None:
            return self._missing_model(model_id)
        if not state.solved:
            return err_response("Model has not been solved yet (call study_solve first).")
        fmt_lower = fmt.strip().lower()
        if fmt_lower == "native_png":
            return err_response(
                "Native COMSOL raw PNG export ('native_png') requires the live COMSOL backend.",
                next_steps=["Use format='png' for matplotlib preview in Mock mode, or connect --backend live."],
            )
        if fmt_lower not in {"png", "csv"}:
            return err_response(f"Unsupported export format '{fmt}'. Use 'png', 'csv', or 'native_png'.")

        try:
            self._check_source(state, dataset_tag, solution_index)
            validated_out = validate_file_path(
                output_path,
                workspace_dir=self.config.workspace_dir,
                allowed_suffixes={f".{fmt_lower}"},
                must_exist=False,
            )
        except (ValueError, PermissionError) as exc:
            return err_response(str(exc))

        coords, vals = self._synthesize_field(state, expr, solution_index=solution_index)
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
        resolved_idx = solution_index or (vals.shape[0] if vals.ndim == 2 else 1)
        info.update(self._dataset(state))
        info.update(
            {"model_id": model_id, "expr": expr, "backend": "mock", "solution_index": resolved_idx}
        )
        return ok_response(info)

    def shutdown(self) -> None:
        self._models.clear()
