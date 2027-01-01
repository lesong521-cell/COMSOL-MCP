"""Backend protocol contract shared by LiveBackend and MockBackend."""

from __future__ import annotations

from typing import Any, Protocol


class ComsolBackend(Protocol):
    """Protocol implemented by both COMSOL LiveBackend and Dry-Run MockBackend."""

    def doctor(self, check_live: bool = False) -> dict[str, Any]: ...

    def model_create(
        self,
        name: str,
        dim: int = 3,
        component_tag: str = "comp1",
        geom_tag: str = "geom1",
        axisymmetric: bool = False,
    ) -> dict[str, Any]: ...

    def model_open(self, path: str, name: str | None = None) -> dict[str, Any]: ...

    def model_save(self, model_id: str, path: str) -> dict[str, Any]: ...

    def model_export_java(self, model_id: str, path: str) -> dict[str, Any]: ...

    def model_close(self, model_id: str) -> dict[str, Any]: ...

    def model_list(self) -> dict[str, Any]: ...

    def model_inspect(self, model_id: str) -> dict[str, Any]: ...

    def model_export_script(self, model_id: str) -> dict[str, Any]: ...

    def get_model_tree(self, model_id: str) -> dict[str, Any]: ...

    def get_model_script(self, model_id: str) -> str: ...

    def get_electrolyzer_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_electrolyzer_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def get_air_cathode_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_air_cathode_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def get_pv_module_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_pv_module_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def get_electrostatic_force_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_electrostatic_force_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def get_electromagnetics_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_electromagnetics_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def get_lithium_plating_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_lithium_plating_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def get_ultrasonic_ndt_meta(self, model_id: str) -> dict[str, Any] | None: ...

    def set_ultrasonic_ndt_meta(self, model_id: str, meta: dict[str, Any]) -> None: ...

    def param_set(self, model_id: str, params: dict[str, str]) -> dict[str, Any]: ...

    def geom_add_primitive(
        self,
        model_id: str,
        shape: str,
        tag: str,
        properties: dict[str, Any],
        geom_tag: str = "geom1",
    ) -> dict[str, Any]: ...

    def geom_operation(
        self,
        model_id: str,
        op: str,
        tag: str,
        inputs: list[str],
        properties: dict[str, Any] | None = None,
        geom_tag: str = "geom1",
    ) -> dict[str, Any]: ...

    def geom_build(self, model_id: str, geom_tag: str = "geom1") -> dict[str, Any]: ...

    def selection_create(
        self,
        model_id: str,
        tag: str,
        kind: str,
        entity_dim: int,
        params: dict[str, Any],
        inspection_id: str | None = None,
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    def boundary_inspect(
        self,
        model_id: str,
        offset: int = 0,
        limit: int = 64,
        position: str | None = None,
        expected_count: int | None = None,
        expected_measure: float | None = None,
        allow_subset: bool = False,
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    def multiphysics_add(
        self,
        model_id: str,
        tag: str,
        coupling: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    def study_solve(
        self,
        model_id: str,
        study_tag: str = "std1",
        study_type: str = "Stationary",
        step_params: dict[str, Any] | None = None,
        steps: list[dict[str, Any]] | None = None,
        auxiliary_sweep: dict[str, Any] | None = None,
        geometric_nonlinearity: bool | None = None,
    ) -> dict[str, Any]: ...

    def field_evaluate(
        self,
        model_id: str,
        expr: str,
        unit: str | None = None,
        points: list[list[float]] | None = None,
        stats_only: bool = False,
        dataset_tag: str | None = None,
        solution_index: int | None = None,
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    def shutdown(self) -> None: ...
