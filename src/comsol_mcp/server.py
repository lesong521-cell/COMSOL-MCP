"""FastMCP server exposing COMSOL Multiphysics tools, resources, and prompts."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Annotated, Any, Literal, cast

from anyio import wrap_file
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.stdio import stdio_server
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl, Field
from starlette.applications import Starlette

from comsol_mcp import __version__
from comsol_mcp.air_battery import analyze_air_cathode, build_air_cathode
from comsol_mcp.backends import create_backend
from comsol_mcp.backends.postprocess import model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.electrolyzer import analyze_electrolyzer, build_electrolyzer
from comsol_mcp.electromagnetics import analyze_electromagnetics, build_electromagnetics
from comsol_mcp.electrostatic_force import analyze_electrostatic_force, build_electrostatic_force
from comsol_mcp.guardrails.couplings import RECIPES
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import export_verified_tags_doc
from comsol_mcp.jobs import JobManager, JobUnavailableError
from comsol_mcp.knowledge import (
    get_best_practices_markdown,
    get_physics_guides_markdown,
    get_troubleshooting_markdown,
)
from comsol_mcp.lithium_plating import analyze_lithium_plating, build_lithium_plating
from comsol_mcp.models import (
    AirCathodeSpec,
    AirCathodeTopology,
    AuxiliarySweepSpec,
    BoundarySelection,
    ElectrolyzerSpec,
    ElectrolyzerTopology,
    ElectromagneticsSpec,
    ElectromagneticsTopology,
    ElectrostaticForceSpec,
    ElectrostaticForceTopology,
    LithiumPlatingSpec,
    LithiumPlatingTopology,
    LocalSizeSpec,
    PvModuleSpec,
    PvModuleTopology,
    SelectionRef,
    StudyStepSpec,
    UltrasonicNdtSpec,
    UltrasonicNdtTopology,
    err_response,
    ok_response,
)
from comsol_mcp.mph_inspector import inspect_mph_file
from comsol_mcp.pv_module import analyze_pv_module, build_pv_module
from comsol_mcp.security import StaticBearerTokenVerifier, validate_http_security
from comsol_mcp.ultrasonic_ndt import analyze_ultrasonic_ndt, build_ultrasonic_ndt
from comsol_mcp.versions import COMSOL_VERSIONS

SolutionIndex = Annotated[int, Field(strict=True, gt=0)]


class _ComsolServer(FastMCP):
    _comsol_config: ComsolMcpConfig
    _comsol_backend: ComsolBackend
    _comsol_job_manager: JobManager

    def _shutdown(self) -> None:
        self._comsol_job_manager.shutdown()
        self._comsol_backend.shutdown()

    async def run_stdio_async(self) -> None:
        try:
            if sys.platform == "win32" and self._comsol_config.backend == "live":
                await self._run_windows_live_stdio()
            else:
                await super().run_stdio_async()
        finally:
            self._shutdown()

    async def _run_windows_live_stdio(self) -> None:
        # JPype startup can inspect Python's standard streams while MCP reads stdin in a
        # worker thread. Separate buffers prevent the blocked read from holding that lock.
        with (
            os.fdopen(os.dup(sys.stdin.fileno()), "r", encoding="utf-8", errors="replace") as stdin,
            os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as stdout,
        ):
            async with stdio_server(stdin=wrap_file(stdin), stdout=wrap_file(stdout)) as (reader, writer):
                await self._mcp_server.run(
                    reader, writer, self._mcp_server.create_initialization_options()
                )

    def streamable_http_app(self) -> Starlette:
        validate_http_security(
            replace(self._comsol_config, transport="streamable-http", host=self.settings.host)
        )
        app = cast(Starlette, super().streamable_http_app())
        # The backend and job queue are shared by all HTTP sessions.
        session_manager_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def app_lifespan(application: Starlette) -> AsyncIterator[None]:
            try:
                async with session_manager_lifespan(application):
                    yield
            finally:
                self._shutdown()

        app.router.lifespan_context = app_lifespan
        return app


def create_server(
    config: ComsolMcpConfig | None = None,
    *,
    backend: ComsolBackend | None = None,
) -> _ComsolServer:
    """Create and configure the comsol-mcp FastMCP server instance."""
    cfg = config or ComsolMcpConfig.from_env()
    validate_http_security(cfg)
    active_backend = backend or create_backend(cfg)
    job_manager = JobManager()

    auth_settings: AuthSettings | None = None
    token_verifier: StaticBearerTokenVerifier | None = None
    if cfg.auth_token:
        server_url = AnyHttpUrl(f"http://127.0.0.1:{cfg.port}")
        auth_settings = AuthSettings(
            issuer_url=server_url,
            resource_server_url=server_url,
            validate_token_resource=False,
        )
        token_verifier = StaticBearerTokenVerifier(cfg.auth_token)

    mcp = _ComsolServer(
        name="comsol-mcp",
        host=cfg.host,
        port=cfg.port,
        auth=auth_settings,
        token_verifier=token_verifier,
    )
    mcp._mcp_server.version = __version__

    @mcp.tool(
        description=(
            "Inspect local COMSOL Multiphysics installation, session mode, compatibility "
            "warnings (including COMSOL 6.4 HeatTransfer stand-alone guard), and optionally "
            "probe live client modules."
        )
    )
    def comsol_doctor(check_live: bool = False) -> dict[str, Any]:
        return active_backend.doctor(check_live=check_live)

    @mcp.tool(
        description=(
            "Create a new COMSOL model and initialize component and geometry nodes in the "
            "verified Java API order."
        )
    )
    def model_create(
        name: str,
        dim: Literal[1, 2, 3] = 3,
        component_tag: str = "comp1",
        geom_tag: str = "geom1",
        axisymmetric: bool = False,
    ) -> dict[str, Any]:
        return active_backend.model_create(
            name=name,
            dim=dim,
            component_tag=component_tag,
            geom_tag=geom_tag,
            axisymmetric=axisymmetric,
        )

    @mcp.tool(
        description=(
            "Manage open COMSOL models: open, save, close, list, inspect model tree "
            "(including fluid-structure bindings and CouplingType), "
            "inspect_file (.mph ZIP/XML offline without COMSOL), export_script (standalone "
            "runnable Python mph script), export_java (native COMSOL Java source; live or batch), "
            "upload_mph (stage a local .mph to remote cluster), or download_mph (pull remote .mph "
            "to local disk). In SSH batch mode, open/inspect_file accept local paths (auto-staged) "
            "or remote cluster paths, and save accepts remote paths or 'local:' / workspace paths. "
            "Review paths and model history before sharing."
        )
    )
    def model_manage(
        action: Literal[
            "open",
            "save",
            "close",
            "list",
            "inspect",
            "inspect_file",
            "export_script",
            "export_java",
            "upload_mph",
            "download_mph",
        ],
        model_id: str | None = None,
        path: str | None = None,
        name: str | None = None,
        remote_path: str | None = None,
    ) -> dict[str, Any]:
        if action == "list":
            return active_backend.model_list()
        if action == "inspect_file":
            if not path:
                return err_response("'path' is required for action='inspect_file'.")
            inspect_fn = getattr(active_backend, "inspect_file", None)
            if callable(inspect_fn):
                return cast(dict[str, Any], inspect_fn(path))
            return inspect_mph_file(path=path, workspace_dir=cfg.workspace_dir)
        if action == "open":
            if not path:
                return err_response("'path' is required for action='open'.")
            return active_backend.model_open(path=path, name=name)
        if action == "upload_mph":
            if not path:
                return err_response("'path' (local .mph path) is required for action='upload_mph'.")
            upload_fn = getattr(active_backend, "model_upload_mph", None)
            if callable(upload_fn):
                return cast(dict[str, Any], upload_fn(path, remote_path=remote_path))
            return err_response("action='upload_mph' is only supported with --backend batch.")
        if not model_id:
            return err_response(f"'model_id' is required for action='{action}'.")
        if action == "save":
            if not path:
                return err_response("'path' is required for action='save'.")
            return active_backend.model_save(model_id=model_id, path=path)
        if action == "download_mph":
            if not path:
                return err_response("'path' (local output .mph path) is required for action='download_mph'.")
            download_fn = getattr(active_backend, "model_download_mph", None)
            if callable(download_fn):
                return cast(dict[str, Any], download_fn(model_id=model_id, local_path=path))
            return err_response("action='download_mph' is only supported with --backend batch.")
        if action == "export_java":
            if not path:
                return err_response("'path' is required for action='export_java'.")
            return active_backend.model_export_java(model_id=model_id, path=path)
        if action == "close":
            return active_backend.model_close(model_id=model_id)
        if action == "inspect":
            return active_backend.model_inspect(model_id=model_id)
        if action == "export_script":
            return active_backend.model_export_script(model_id=model_id)
        return err_response(f"Unsupported action '{action}'.")

    @mcp.tool(
        description=(
            "Batch-set global model parameters with COMSOL unit bracket linting "
            "(e.g. {'Lx': '0.1 [m]', 'T_amb': '293.15 [K]'})."
        )
    )
    def param_set(model_id: str, params: dict[str, str]) -> dict[str, Any]:
        return active_backend.param_set(model_id=model_id, params=params)

    @mcp.tool(
        description=(
            "Add a primitive geometry feature (Block, Cylinder, Sphere, Cone, "
            "Rectangle, Circle, Polygon, or 1D Interval) to the model geometry."
        )
    )
    def geom_add_primitive(
        model_id: str,
        shape: Literal[
            "Block", "Cylinder", "Sphere", "Cone", "Rectangle", "Circle", "Polygon", "Interval"
        ],
        tag: str,
        properties: dict[str, Any],
        geom_tag: str = "geom1",
    ) -> dict[str, Any]:
        return active_backend.geom_add_primitive(
            model_id=model_id,
            shape=shape,
            tag=tag,
            properties=properties,
            geom_tag=geom_tag,
        )

    @mcp.tool(
        description=(
            "Apply a geometry boolean, transform, or CAD/STEP import operation "
            "(Union, Difference, Intersection, Move, Rotate, Array, Import)."
        )
    )
    def geom_operation(
        model_id: str,
        op: Literal["Union", "Difference", "Intersection", "Move", "Rotate", "Array", "Import"],
        tag: str,
        inputs: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        geom_tag: str = "geom1",
    ) -> dict[str, Any]:
        return active_backend.geom_operation(
            model_id=model_id,
            op=op,
            tag=tag,
            inputs=inputs or [],
            properties=properties,
            geom_tag=geom_tag,
        )

    @mcp.tool(
        description=(
            "Build/finalize geometry (geom.run('fin')) and return domain/boundary/"
            "edge/vertex counts and bounding box."
        )
    )
    def geom_build(model_id: str, geom_tag: str = "geom1") -> dict[str, Any]:
        return active_backend.geom_build(model_id=model_id, geom_tag=geom_tag)

    @mcp.tool(
        description=(
            "Create a named selection (Box, Ball, Cylinder, Explicit, Adjacent, Union, "
            "Difference). Numbered boundaries in params.entities require inspection_id."
        )
    )
    def selection_create(
        model_id: str,
        tag: str,
        kind: str,
        entity_dim: Literal[0, 1, 2, 3],
        params: dict[str, Any],
        inspection_id: str | None = None,
    ) -> dict[str, Any]:
        return active_backend.selection_create(
            inspection_id=inspection_id or "",
            model_id=model_id,
            tag=tag,
            kind=kind,
            entity_dim=entity_dim,
            params=params,
        )

    @mcp.tool(
        description=(
            "Define a Common material with an optional preset. RefractiveIndex.n and "
            "RefractiveIndex.ki set the refractive index and extinction coefficient in the "
            "RefractiveIndex group. Other properties use propertyGroup('def')."
        )
    )
    def material_define(
        model_id: str,
        tag: str,
        label: str = "Material",
        properties: dict[str, Any] | None = None,
        preset: str | None = None,
        selection: SelectionRef | None = None,
        entity_dim: Literal[0, 1, 2, 3] | None = None,
    ) -> dict[str, Any]:
        sel = selection or SelectionRef()
        return active_backend.material_define(
            model_id=model_id,
            tag=tag,
            label=label,
            properties=properties or {},
            preset=preset,
            selection_mode=sel.mode,
            selection_name=sel.name,
            entities=sel.entities,
            entity_dim=entity_dim,
        )

    @mcp.tool(
        description=(
            "Add a physics interface (e.g. HeatTransfer, SolidMechanics, Electrostatics, "
            "ElectricCurrents, LaminarFlow, PressureAcoustics, SecondaryCurrentDistribution, "
            "WaterElectrolyzer, ElectromagneticWavesFrequencyDomain / ewfd) "
            "with optional domain selection, physics-level properties, version guidance, "
            "and Java tag resolution."
        )
    )
    def physics_add(
        model_id: str,
        tag: str,
        interface: str,
        geom_tag: str = "geom1",
        selection: SelectionRef | None = None,
        properties: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return active_backend.physics_add(
            model_id=model_id,
            tag=tag,
            interface=interface,
            geom_tag=geom_tag,
            selection_mode=selection.mode if selection else "all",
            selection_name=selection.name if selection else None,
            entities=selection.entities if selection else None,
            properties=properties,
        )

    @mcp.tool(
        description=(
            "Inspect finalized boundaries before boundary_add. Page by offset or resolve "
            "an entire axis end by position. For split ends specify expected_count or "
            "expected_measure (area in 3D or length in 2D, geometry units, rel_tol 1e-5), "
            "or pass allow_subset=True with position when assigning a subset of faces/edges "
            "(e.g. rib vs channel). Pass inspection_id and matched_entities to boundary_add. Mock is synthetic."
        )
    )
    def boundary_inspect(
        model_id: str,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=256)] = 64,
        position: Literal["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"] | None = None,
        expected_count: Annotated[int, Field(gt=0)] | None = None,
        expected_measure: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None,
        allow_subset: bool = False,
    ) -> dict[str, Any]:
        return active_backend.boundary_inspect(
            model_id,
            offset,
            limit,
            position,
            expected_count,
            expected_measure,
            allow_subset=allow_subset,
        )

    @mcp.tool(
        description=(
            "Create or update a boundary, domain, or nested sub-feature (via parent_feature, "
            "e.g. 'es_ano/er1' or 'ecph1/pot1') on a physics interface. Requires explicit "
            "selection for new top-level features (2D/3D numbered faces require inspection_id "
            "from boundary_inspect). For ElectrodeSurface, supports er1.* or parent_feature."
        )
    )
    def boundary_add(
        model_id: str,
        physics_tag: str,
        feature_tag: str,
        feature_type: str,
        dim: Literal[0, 1, 2, 3],
        selection: BoundarySelection | None = None,
        properties: dict[str, Any] | None = None,
        inspection_id: str | None = None,
        parent_feature: str | None = None,
        mode: Literal["upsert", "create", "update"] = "upsert",
    ) -> dict[str, Any]:
        if selection is None and parent_feature is None and mode != "update":
            raise ValueError(
                "selection is required unless updating an existing feature or sub-feature."
            )
        if selection is not None and selection.mode == "entities" and inspection_id is None:
            # An empty receipt cannot take the direct-Python catalog fallback.
            inspection_id = ""
        return active_backend.boundary_add(
            inspection_id=inspection_id,
            model_id=model_id,
            physics_tag=physics_tag,
            feature_tag=feature_tag,
            feature_type=feature_type,
            dim=dim,
            properties=properties or {},
            selection_mode=selection.mode if selection else None,
            selection_name=selection.name if selection else None,
            entities=selection.entities if selection else None,
            parent_feature=parent_feature,
            mode=mode,
        )

    @mcp.tool(
        description=(
            "Bind ThermalExpansion (solid_tag), JouleHeating (ec_tag, heat_tag), "
            "ElectrochemicalHeating (echem_tag, heat_tag), NonIsothermalFlow (flow_tag, heat_tag), "
            "AcousticStructureBoundary (acoustic_tag, solid_tag), or a native coupling with Java properties. "
            "See comsol://api/capabilities and check the selection before solving."
        )
    )
    def multiphysics_add(
        model_id: str,
        tag: str,
        coupling: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return active_backend.multiphysics_add(
            model_id=model_id, tag=tag, coupling=coupling, options=options
        )

    @mcp.tool(
        description=(
            "Configure global mesh size / preset and optional local refinements, then build "
            "FreeTet/FreeTri/Edge (`method='free'`), structured 3D swept hexahedral/prism mesh "
            "(`method='swept'` with optional `source_faces` and `sweep_layers`, ideal for thin "
            "laminates such as PV modules), or 2D mapped quad mesh (`method='mapped'`)."
        )
    )
    def mesh_build(
        model_id: str,
        mesh_tag: str = "mesh1",
        preset: Literal["coarse", "normal", "fine", "finer"] | None = None,
        hmax: str | None = None,
        hmin: str | None = None,
        local_refinements: list[LocalSizeSpec] | None = None,
        method: Literal["free", "swept", "mapped"] = "free",
        source_faces: list[Annotated[int, Field(gt=0)]] | None = None,
        sweep_layers: Annotated[int, Field(ge=1, le=20)] | None = None,
    ) -> dict[str, Any]:
        specs = [spec.model_dump() for spec in (local_refinements or [])]
        return active_backend.mesh_build(
            model_id=model_id,
            mesh_tag=mesh_tag,
            preset=preset,
            hmax=hmax,
            hmin=hmin,
            local_refinements=specs,
            method=method,
            source_faces=source_faces,
            sweep_layers=sweep_layers,
        )

    @mcp.tool(
        description=(
            "Run static pre-solve validation checks for missing geometry, materials, "
            "physics interfaces, boundary conditions, and mesh."
        )
    )
    def model_preflight_check(model_id: str) -> dict[str, Any]:
        try:
            tree = active_backend.get_model_tree(model_id)
        except KeyError:
            return err_response(f"Unknown model_id '{model_id}'.")
        blocking, warnings = run_preflight(tree)
        ready = len(blocking) == 0
        payload = {
            "model_id": model_id,
            "ready_to_solve": ready,
            "blocking_issues": blocking,
            "model_fingerprint": model_tree_fingerprint(tree),
        }
        if not ready:
            return err_response(
                blocking,
                data=payload,
                warnings=warnings,
                next_steps=["Resolve blocking_issues before calling study_solve."],
            )
        return ok_response(
            payload,
            warnings=warnings,
            next_steps=["Model passed preflight checks; call study_solve."],
        )

    @mcp.tool(
        description=(
            "Create and solve a COMSOL study (single step or multi-step via `steps`, e.g. "
            "CurrentDistributionInitialization + Stationary) with optional native Stationary "
            "`auxiliary_sweep` continuation and optional `geometric_nonlinearity` (large-deflection "
            "membrane stiffening for thin plates/PV laminates), synchronously or asynchronously via JobManager."
        )
    )
    def study_solve(
        model_id: str,
        study_tag: str = "std1",
        study_type: Literal[
            "Stationary",
            "Transient",
            "Eigenfrequency",
            "FrequencyDomain",
            "FrequencyStationary",
            "FrequencyTransient",
            "CurrentDistributionInitialization",
        ] = "Stationary",
        step_params: dict[str, Any] | None = None,
        steps: list[StudyStepSpec] | None = None,
        auxiliary_sweep: AuxiliarySweepSpec | None = None,
        async_mode: bool = False,
        geometric_nonlinearity: bool | None = None,
    ) -> dict[str, Any]:
        step_dicts = [s.model_dump() for s in steps] if steps else None
        sweep_dict = auxiliary_sweep.model_dump() if auxiliary_sweep else None
        if not async_mode:
            return active_backend.study_solve(
                model_id=model_id,
                study_tag=study_tag,
                study_type=study_type,
                step_params=step_params,
                steps=step_dicts,
                auxiliary_sweep=sweep_dict,
                geometric_nonlinearity=geometric_nonlinearity,
            )

        try:
            rec = job_manager.submit(
                model_id=model_id,
                study_tag=study_tag,
                fn=lambda: active_backend.study_solve(
                    model_id=model_id,
                    study_tag=study_tag,
                    study_type=study_type,
                    step_params=step_params,
                    steps=step_dicts,
                    auxiliary_sweep=sweep_dict,
                    geometric_nonlinearity=geometric_nonlinearity,
                ),
            )
        except JobUnavailableError as exc:
            return err_response(str(exc))
        return ok_response(
            {
                "job_id": rec.job_id,
                "model_id": model_id,
                "study_tag": study_tag,
                "status": rec.status,
                "async_mode": True,
            },
            next_steps=[f"Poll job_status(job_id='{rec.job_id}') until succeeded."],
        )

    @mcp.tool(
        description="Check status, elapsed time, and results of an asynchronous solve job.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    )
    def job_status(job_id: str) -> dict[str, Any]:
        status = job_manager.get_status(job_id)
        if status is None:
            return err_response(f"Unknown job_id '{job_id}'.")
        return ok_response(status)

    @mcp.tool(
        description=(
            "Evaluate solved field expression statistics (min/max/mean/std) and optional "
            "nearest-node probes. Use model_manage inspect for dataset_tag. "
            "solution_index selects one time/frequency sample (1-based), default last with "
            "probe history. Use abs(), real() or imag() for complex fields."
        )
    )
    def field_evaluate(
        model_id: str,
        expr: str,
        unit: str | None = None,
        points: list[list[float]] | None = None,
        stats_only: bool = False,
        dataset_tag: str | None = None,
        solution_index: SolutionIndex | None = None,
    ) -> dict[str, Any]:
        return active_backend.field_evaluate(
            model_id=model_id,
            expr=expr,
            unit=unit,
            points=points,
            stats_only=stats_only,
            dataset_tag=dataset_tag,
            solution_index=solution_index,
        )

    @mcp.tool(
        description=(
            "Compute derived numerical integrals, averages, domain/boundary maxima or minima "
            "(`max`/`min` via MaxVolume/MinVolume/MaxSurface/MinSurface, e.g. per-layer silicon "
            "cell or glass peak principal stress `solid.sp1` and reaction force `solid.RFz`), "
            "point evaluations, or global expressions (`freq`, `cd.itot`, `we.itot`)."
        )
    )
    def field_integrate(
        model_id: str,
        expr: str,
        operation: Literal["integral", "average", "max", "min", "point", "global"] = "integral",
        entity_dim: Literal[0, 1, 2, 3] | None = None,
        unit: str | None = None,
        selection: SelectionRef | None = None,
        dataset_tag: str | None = None,
        solution_index: SolutionIndex | None = None,
    ) -> dict[str, Any]:
        sel = selection or SelectionRef()
        return active_backend.field_integrate(
            model_id=model_id,
            expr=expr,
            operation=operation,
            entity_dim=entity_dim,
            unit=unit,
            selection_mode=sel.mode,
            selection_name=sel.name,
            entities=sel.entities,
            dataset_tag=dataset_tag,
            solution_index=solution_index,
        )

    @mcp.tool(
        description=(
            "Export a real nodal field to PNG/CSV, or export a real-machine COMSOL native plot "
            "render using `format='native_png'` (live COMSOL backend only; supports existing "
            "`plot_group`, 2D axisymmetric `revolve_2d`, `contour_expr`, `streamline_expr`, "
            "`deform_expr`, `mesh_overlay`, `domain_selection`, and custom `colormap`/`title`)."
        )
    )
    def result_export(
        model_id: str,
        expr: str,
        output_path: str,
        format: Literal["png", "csv", "native_png"] = "png",
        unit: str | None = None,
        slice_axis: Literal["x", "y", "z"] | None = None,
        slice_value: float | None = None,
        dataset_tag: str | None = None,
        solution_index: SolutionIndex | None = None,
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
        return active_backend.result_export(
            model_id=model_id,
            expr=expr,
            output_path=output_path,
            fmt=format,
            unit=unit,
            slice_axis=slice_axis,
            slice_value=slice_value,
            dataset_tag=dataset_tag,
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
            width=width,
            height=height,
        )

    @mcp.tool(
        description=(
            "Build and mesh a parametric water electrolyzer model (pem_1d, alkaline_2d, "
            "scd_thermal_2d, rib_channel_2d, rib_channel_3d) with COMSOL 6.4 electrochemistry "
            "guardrails, preflight verification, and full Python/Java script recording."
        )
    )
    def electrolyzer_build(
        topology: ElectrolyzerTopology = "pem_1d",
        name: str | None = None,
        params: ElectrolyzerSpec | None = None,
    ) -> dict[str, Any]:
        return build_electrolyzer(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve (via native Stationary auxiliary sweep with continuation when `voltages` "
            "is provided) and extract electrolyzer polarization curve, H2 flux/rate, HHV/LHV "
            "efficiency, overpotential breakdown, charge/energy conservation checks, and "
            "optional CSV/PNG/dashboard/reproduce-script artifacts."
        )
    )
    def electrolyzer_analyze(
        model_id: str,
        voltages: list[float] | None = None,
        study_tag: str = "std1",
        output_dir: str | None = None,
        export_dashboard: bool = True,
    ) -> dict[str, Any]:
        return analyze_electrolyzer(
            active_backend,
            model_id=model_id,
            voltages=voltages,
            study_tag=study_tag,
            output_dir=output_dir,
            export_dashboard=export_dashboard,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.tool(
        description=(
            "Build and mesh a parametric air-battery cathode mass-transport model "
            "(air_cathode_1d, air_cathode_2d, or air_cathode_3d) coupling DilutedSpecies O2 "
            "diffusion in the porous GDL with SecondaryCurrentDistribution ConcentrationDependentKinetics ORR."
        )
    )
    def air_cathode_build(
        topology: AirCathodeTopology = "air_cathode_1d",
        name: str | None = None,
        params: AirCathodeSpec | None = None,
    ) -> dict[str, Any]:
        return build_air_cathode(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve (via native Stationary auxiliary sweep with continuation when `voltages` "
            "is provided) and extract air-battery cathode discharge polarization, limiting "
            "current density, O2 depletion, Faraday O2 mass conservation, charge balance, and "
            "optional CSV/PNG/dashboard/reproduce-script artifacts."
        )
    )
    def air_cathode_analyze(
        model_id: str,
        voltages: list[float] | None = None,
        study_tag: str = "std1",
        output_dir: str | None = None,
        export_dashboard: bool = True,
    ) -> dict[str, Any]:
        return analyze_air_cathode(
            active_backend,
            model_id=model_id,
            voltages=voltages,
            study_tag=study_tag,
            output_dir=output_dir,
            export_dashboard=export_dashboard,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.tool(
        description=(
            "Build and swept-mesh a parametric 3D photovoltaic (PV) module mechanical load model "
            "(`pv_glass_plate_3d`, `pv_laminate_3d`, or `pv_framed_3d` with Aluminum 6063-T6 frame "
            "and 4-point IEC 61215 mounting clamps) supporting glass-backsheet and dual-glass stacks, "
            "temperature-dependent EVA/POE modulus, optional gravity/thermal-expansion coupling, "
            "and COMSOL 6.4 SolidMechanics guardrails."
        )
    )
    def pv_module_build(
        topology: PvModuleTopology = "pv_laminate_3d",
        name: str | None = None,
        params: PvModuleSpec | None = None,
    ) -> dict[str, Any]:
        return build_pv_module(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve an IEC 61215 PV module mechanical load sweep (native Stationary auxiliary sweep "
            "with continuation and geometric nonlinearity) plus optional Eigenfrequency modal analysis, "
            "verify static reaction-force equilibrium (`solid.RFz`), compute layer-wise peak stresses "
            "(front glass σ1, silicon cell σ1, aluminum frame von Mises) and safety factors, and "
            "export CSV, light-theme engineering dashboard PNG, and standalone Python replay script."
        )
    )
    def pv_module_analyze(
        model_id: str,
        pressures_Pa: list[float] | None = None,
        include_eigenfrequency: bool = False,
        num_modes: Annotated[int, Field(ge=1, le=12)] = 4,
        study_tag: str = "std1",
        output_dir: str | None = None,
        export_dashboard: bool = True,
    ) -> dict[str, Any]:
        return analyze_pv_module(
            active_backend,
            model_id=model_id,
            pressures_Pa=pressures_Pa,
            include_eigenfrequency=include_eigenfrequency,
            num_modes=num_modes,
            study_tag=study_tag,
            output_dir=output_dir,
            export_dashboard=export_dashboard,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.tool(
        description=(
            "Build a COMSOL 6.4-verified electrostatic force or MEMS pull-in model in one call: "
            "`es_parallel_plate_3d` (4-way analytical/Maxwell/reaction benchmark with swept mesh), "
            "`es_cantilever_3d` (half-symmetry 3D electrostatically actuated cantilever matching "
            "the official COMSOL tutorial), or `es_pull_in_2d` (2D doubly-clamped MEMS resonator "
            "with GlobalEquations displacement-controlled fold-bifurcation tracking). "
            "Automatically configures defineAllFrames(True), DeformingDomain moving mesh, "
            "DomainTerminal, ForceCalculation, ElectromechanicalForces, and preflight checks."
        )
    )
    def electrostatic_force_build(
        topology: ElectrostaticForceTopology = "es_parallel_plate_3d",
        name: str | None = None,
        params: ElectrostaticForceSpec | None = None,
    ) -> dict[str, Any]:
        return build_electrostatic_force(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve a coupled electrostatic force or MEMS pull-in sweep (`Stationary` auxiliary "
            "sweep with continuation and geometric nonlinearity), run 4-way verification checks "
            "(analytical vs `ForceCalculation` vs air-side `es.dnTz` vs mechanical `solid.RFz` "
            "plus `es.unTz=0` silent-trap detection) or capture exact fold-bifurcation pull-in "
            "voltage `V_pi`, and export CSV, verification curves, light-theme dashboard PNG, and "
            "standalone Python replay script."
        )
    )
    def electrostatic_force_analyze(
        model_id: str,
        sweep_values: list[float] | None = None,
        study_tag: str = "std1",
        output_dir: str | None = None,
        export_dashboard: bool = True,
    ) -> dict[str, Any]:
        return analyze_electrostatic_force(
            active_backend,
            model_id=model_id,
            sweep_values=sweep_values,
            study_tag=study_tag,
            output_dir=output_dir,
            export_dashboard=export_dashboard,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.tool(
        description=(
            "Build and mesh a COMSOL 6.4-verified electromagnetics model in one call: "
            "`em_parallel_wires_2d` (InductionCurrents Lorentz/Maxwell force), "
            "`em_induction_heating_2daxi` (2D axisymmetric InductionCurrents + Coil + "
            "HeatTransfer + ElectromagneticHeating), or `em_cavity_resonator_3d` "
            "(3D WR-90 ElectromagneticWaves RF cavity with lossy copper Impedance walls)."
        )
    )
    def electromagnetics_build(
        topology: ElectromagneticsTopology = "em_parallel_wires_2d",
        name: str | None = None,
        params: ElectromagneticsSpec | None = None,
    ) -> dict[str, Any]:
        return build_electromagnetics(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve an electromagnetics benchmark (Stationary current sweep, FrequencyStationary "
            "induction heating with exact `2*pi*r` first-law balance, or Eigenfrequency RF cavity "
            "TE101 & Q factor), and export CSV, replay script, and real-machine COMSOL native PNGs."
        )
    )
    def electromagnetics_analyze(
        model_id: str,
        sweep_values: list[float] | None = None,
        study_tag: str = "std1",
        output_dir: str | None = None,
    ) -> dict[str, Any]:
        return analyze_electromagnetics(
            active_backend,
            model_id=model_id,
            sweep_values=sweep_values,
            study_tag=study_tag,
            output_dir=output_dir,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.tool(
        description=(
            "Build and mesh a COMSOL 6.4-verified lithium crystallization / plating & dendrite "
            "growth model: `li_dendrite_growth_2d` (SecondaryCurrentDistribution DC or dual-physics "
            "pulse-reverse with Deformed Geometry), `li_dendrite_tertiary_2d` (binary LiPF6 "
            "Nernst-Planck concentration polarization + deformed dendrite), or `li_plating_1d_onset` "
            "(1D Li+ depletion vs analytical Sand's time)."
        )
    )
    def lithium_plating_build(
        topology: LithiumPlatingTopology = "li_dendrite_growth_2d",
        name: str | None = None,
        params: LithiumPlatingSpec | None = None,
    ) -> dict[str, Any]:
        return build_lithium_plating(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve a transient lithium plating / dendrite growth study (`CurrentDistributionInitialization` "
            "+ `Transient`), check Faraday thickness, pulse-reverse protrusion leveling, or Sand's "
            "time Li+ depletion, and export CSV, replay script, and real-machine COMSOL native PNGs."
        )
    )
    def lithium_plating_analyze(
        model_id: str,
        plating_time_s: float | None = None,
        num_time_steps: int | None = None,
        study_tag: str = "std1",
        output_dir: str | None = None,
    ) -> dict[str, Any]:
        return analyze_lithium_plating(
            active_backend,
            model_id=model_id,
            plating_time_s=plating_time_s,
            num_time_steps=num_time_steps,
            study_tag=study_tag,
            output_dir=output_dir,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.tool(
        description=(
            "Build and mesh a COMSOL 6.4-verified ultrasonic NDT model: "
            "`ut_pulse_echo_2d` (ElasticWavesTimeExplicit pulse-echo with zero-thickness Fracture "
            "flaw and optional PZT-5H PiezoelectricEffectTimeExplicit transducer), "
            "`ut_angle_beam_2d` (PMMA 28 deg wedge mode conversion to 45 deg shear wave with vertical crack), "
            "`ut_immersion_2d` (PressureAcousticsTimeExplicit water + ElasticWavesTimeExplicit solid "
            "coupled via AcousticStructureBoundaryTimeExplicit), or `ut_lamb_dispersion_2d` "
            "(2D plate cross-section SAFE ModeAnalysis vs Rayleigh-Lamb analytical curves)."
        )
    )
    def ultrasonic_ndt_build(
        topology: UltrasonicNdtTopology = "ut_pulse_echo_2d",
        name: str | None = None,
        params: UltrasonicNdtSpec | None = None,
    ) -> dict[str, Any]:
        return build_ultrasonic_ndt(
            active_backend,
            topology=topology,
            name=name,
            spec=params,
        )

    @mcp.tool(
        description=(
            "Solve a COMSOL 6.4 ultrasonic NDT study (Transient explicit dG-FEM or ModeAnalysis SAFE "
            "dispersion sweep), verify wave speeds, ToF/flaw depth, Snell refraction, fluid-solid "
            "transmission, or Rayleigh-Lamb phase velocities, and export CSV, replay script, and "
            "real-machine COMSOL native PNGs."
        )
    )
    def ultrasonic_ndt_analyze(
        model_id: str,
        study_tag: str = "std1",
        output_dir: str | None = None,
    ) -> dict[str, Any]:
        return analyze_ultrasonic_ndt(
            active_backend,
            model_id=model_id,
            study_tag=study_tag,
            output_dir=output_dir,
            workspace_dir=cfg.workspace_dir,
        )

    @mcp.resource("comsol://api/capabilities", mime_type="application/json")
    def capabilities_resource() -> str:
        """Static project evidence. Use doctor to check local installations and licenses."""
        return json.dumps(
            {
                "server_version": __version__,
                "backend": cfg.backend,
                "supported_backends": ["live", "mock", "batch"],
                "batch_transports": ["local", "ssh"],
                "schedulers": ["none", "slurm"],
                "requested_version": cfg.comsol_version or "auto",
                "version_selectors": ["auto", *COMSOL_VERSIONS],
                "evidence": {
                    "6.4.0.293 Windows": {
                        "analytical_comparisons": [
                            "HeatTransfer",
                            "SolidMechanics",
                            "Electrostatics",
                            "ThermalExpansion",
                            "JouleHeating",
                            "PressureAcoustics",
                            "ElectromagneticWavesFrequencyDomain",
                        ],
                        "reduced_model_comparisons": ["SecondaryCurrentDistribution (SOFC)"],
                        "electrolyzer_benchmarks": [
                            "WaterElectrolyzer (1D PEMWE, 2D Alkaline)",
                            "SecondaryCurrentDistribution + ElectrochemicalHeating (2D/3D Rib-Channel & Planar)",
                            "Native Stationary auxiliary_sweep continuation + electrolyzer_build / electrolyzer_analyze",
                            "Verified charge conservation (<1%) & first-law thermal energy balance (<1%)",
                        ],
                        "air_battery_mass_transport_benchmarks": [
                            "DilutedSpecies + SecondaryCurrentDistribution (1D analytical O2 diffusion + 2D/3D rib-channel under-rib O2 starvation)",
                            "ConcentrationDependentKinetics (CO/CR) + FluxBoundary + conservative tds.ntflux_c Faraday O2 mass balance (<=0.10%)",
                            "air_cathode_build / air_cathode_analyze + fixed COMSOL 6.4 DilutedSpecies/ConcentratedSpecies/Brinkman guardrails",
                        ],
                        "pv_module_mechanical_load_benchmarks": [
                            "SolidMechanics + FreeQuad/Sweep hexahedral mesh + geometricNonlinearity continuation (pv_glass_plate_3d, pv_laminate_3d, pv_framed_3d)",
                            "Navier Kirchhoff plate benchmark + linear vs geometrically nonlinear membrane-stiffening control + 5-layer Glass/EVA/Si/EVA/Backsheet & Dual-Glass & Framed 4-clamp IEC 61215 sweeps (+5400/-2400 Pa)",
                            "Static force equilibrium via IntSurface(solid.RFz), layer-scoped MaxVolume(solid.sp1/solid.mises), and Eigenfrequency modal checks",
                        ],
                        "electrostatic_force_benchmarks": [
                            "Electrostatics + SolidMechanics + Moving Mesh (DeformingDomain/Symmetry with defineAllFrames(True)) + ElectromechanicalForces",
                            "es_parallel_plate_3d 4-way check (analytical vs ForceCalculation vs es.dnTz vs solid.RFz) + es.unTz=0 silent-trap check",
                            "es_cantilever_3d vs official electrostatically_actuated_cantilever.mph + no-moving-mesh negative control",
                            "es_pull_in_2d GlobalEquations fold-bifurcation pull-in tracking vs official biased_resonator_2d_pull_in.mph",
                        ],
                        "electromagnetics_benchmarks": [
                            "InductionCurrents (mf) 2D parallel wires Ampere/Maxwell stress force vs exact analytic + Newton's 3rd law",
                            "2D axisymmetric InductionCurrents + AmperesLawSolid + Coil + HeatTransfer + ElectromagneticHeating + FrequencyStationary with exact 2*pi*r energy balance & 3D Revolve2D cutaway native renders",
                            "3D WR-90 RF cavity ElectromagneticWaves (emw) + lossy copper Impedance boundary material TE101 eigenfrequency & Q factor",
                            "Real-machine COMSOL native PNG export (format='native_png') including official helmholtz_coil.mph",
                        ],
                        "lithium_plating_benchmarks": [
                            "2D DC lithium plating on Gaussian seed with SecondaryCurrentDistribution + Deformed Geometry vs Faraday's law",
                            "2D dual-physics pulse-reverse plating suppressing protrusion amplification (matching pulse_reverse_plating.mph)",
                            "2D binary LiPF6 Nernst-Planck tertiary current distribution concentration polarization + deformed dendrite",
                            "1D Li+ depletion onset vs analytical Sand's equation + real-machine COMSOL native PNG exports",
                        ],
                        "ultrasonic_ndt_benchmarks": [
                            "2D ElasticWavesTimeExplicit pulse-echo with zero-thickness Fracture flaw & PZT-5H PiezoelectricEffectTimeExplicit transducer",
                            "2D PMMA 28 deg angle-beam wedge mode conversion to refracted shear wave with vertical backwall crack",
                            "2D immersion UT coupling PressureAcousticsTimeExplicit (water) + ElasticWavesTimeExplicit (solid) via AcousticStructureBoundaryTimeExplicit (+ uncoupled negative control)",
                            "2D plate cross-section SAFE ModeAnalysis dispersion sweep vs exact Rayleigh-Lamb analytical curves",
                        ],
                        "flow_control_comparison": ["NonIsothermalFlow"],
                        "imported_transient_models": ["FluidStructureInteractionBC (MEMS, ALE)"],
                        "node_creation_only": ["AcousticStructureBoundary (frequency-domain; transient AcousticStructureBoundaryTimeExplicit verified live)"],
                    }
                },
                "scope": "Comparisons cover specific examples. No live evidence for 6.1-6.3. "
                "Mock fields are synthetic. Check modules and study activation separately.",
                "couplings": {
                    "ThermalExpansion": {
                        "parent": "SolidMechanics/lemm1",
                        "options": ["solid_tag", "Tref", "temp_expr", "alpha"],
                    },
                    **{
                        name: {
                            "java_type": recipe.java_type,
                            "bindings": {
                                option: {"interface": iface, "property": key}
                                for option, iface, key in recipe.bindings
                            },
                        }
                        for name, recipe in RECIPES.items()
                    },
                },
            },
            indent=2,
        )

    @mcp.resource("comsol://api/verified-tags/6.4", mime_type="application/json")
    def verified_tags_resource() -> str:
        return export_verified_tags_doc()

    @mcp.resource("comsol://guides/live-gui-session", mime_type="text/markdown")
    def live_gui_session_guide() -> str:
        return (
            "# Live COMSOL Desktop GUI Session Sharing (Attach-First)\n\n"
            "Watch AI edits appear live in COMSOL Desktop while running MCP tools:\n\n"
            "1. Start a COMSOL Multiphysics Server (default port 2036):\n"
            "   `comsol mphserver -port 2036`\n"
            "2. Attach COMSOL Desktop to the same server:\n"
            "   `File -> Client Server -> Connect to Server` (`localhost`, port `2036`)\n"
            "3. Start `comsol-mcp` attached to the same server port:\n"
            "   `comsol-mcp serve --comsol-port 2036 --cores 4`\n"
        )

    @mcp.resource("comsol://guides/remote-hpc-slurm", mime_type="text/markdown")
    def remote_hpc_slurm_guide() -> str:
        return (
            "# Remote Linux HPC / Slurm Execution (Zero Local COMSOL Required)\n\n"
            "Run Codex CLI / Claude Code / Cursor locally without COMSOL installed, while\n"
            "COMSOL 6.4 (`glnxa64`) executes on a remote Linux Slurm cluster via SSH.\n\n"
            "## Quick Setup (`comsol-mcp hpc init`)\n"
            "```bash\n"
            "comsol-mcp hpc init --ssh-target user@hpc-login --remote-workdir /scratch/user/comsol_mcp \\\n"
            "  --scheduler slurm --slurm-partition compute --slurm-cpus-per-task 4 \\\n"
            "  --remote-setup-cmd \"module load comsol/6.4\" --output ~/.comsol-mcp/hpc.toml --check\n"
            "comsol-mcp serve --config ~/.comsol-mcp/hpc.toml\n"
            "```\n\n"
            "## Mode A: SSH + Slurm Batch Java Backend (`--backend batch`)\n"
            "- Zero cluster-side Python installation required; each solve compiles and runs pure COMSOL 6.4 Java.\n"
            "- `model_manage(action='inspect_file'|'open')` reads `.mph` metadata without JVM; local `.mph` files are auto-staged via SCP, and `action='download_mph'` pulls solved `.mph` files back.\n"
            "- `boundary_inspect` reuses `geom_build` measurements (<=64 faces), and multi-field post-processing is coalesced into a single `BatchPost` job.\n\n"
            "## Mode B: Interactive Headless `mphserver` / `mcp-http` (Best for Multi-Step GUI/2FA/Windows)\n"
            "Recommended when your cluster uses 2FA/Duo, Windows OpenSSH lacks `ControlMaster`, or you run many interactive steps:\n"
            "1. Generate script: `comsol-mcp hpc slurm-script --mode mphserver` (or `--mode mcp-http`).\n"
            "2. Submit once (`sbatch ...`), open one SSH tunnel (`ssh -N -L 2036:<compute-node>:<port> user@hpc-login`), and attach `comsol-mcp serve --comsol-port 2036`.\n"
            "3. Headless `mphserver` uses `-silent -login auto -port 0 -portfile $PORTFILE -multi on -autosave off -np 4 -prefsdir $PREFSDIR` so empty `-prefsdir` sessions never hang on interactive auth.\n"
        )

    @mcp.resource("comsol://knowledge/physics-guides", mime_type="text/markdown")
    def knowledge_physics_guides_resource() -> str:
        return get_physics_guides_markdown()

    @mcp.resource("comsol://knowledge/troubleshooting", mime_type="text/markdown")
    def knowledge_troubleshooting_resource() -> str:
        return get_troubleshooting_markdown()

    @mcp.resource("comsol://knowledge/best-practices", mime_type="text/markdown")
    def knowledge_best_practices_resource() -> str:
        return get_best_practices_markdown()

    @mcp.resource("comsol://model/{model_id}/tree", mime_type="application/json")
    def model_tree_resource(model_id: str) -> str:
        try:
            tree = active_backend.get_model_tree(model_id)
            return json.dumps(tree, indent=2)
        except KeyError as exc:
            return json.dumps({"error": str(exc)})

    @mcp.resource("comsol://model/{model_id}/script", mime_type="text/x-python")
    def model_script_resource(model_id: str) -> str:
        try:
            return active_backend.get_model_script(model_id)
        except KeyError as exc:
            return f"# Error: {exc}\n"

    @mcp.prompt(
        description="Guided COMSOL Multiphysics modeling and verification workflow."
    )
    def guided_simulation_workflow(
        goal: str = "3D steady-state heat transfer simulation",
    ) -> str:
        return (
            f"Run the following COMSOL Multiphysics workflow for goal: {goal}\n"
            "1. Read comsol://api/capabilities and call comsol_doctor to check release and session.\n"
            "2. Call model_create, then param_set using explicit COMSOL unit brackets.\n"
            "3. Add geometry with geom_add_primitive/geom_operation and call geom_build.\n"
            "4. Use material_define and physics_add, then boundary_inspect. Pass inspection_id "
            "and selected IDs to numbered boundary_add.\n"
            "5. Build mesh via mesh_build and run model_preflight_check.\n"
            "6. Solve with study_solve, verify physical bounds via field_evaluate, and export PNG/CSV or Python script."
        )

    @mcp.prompt(
        description="Diagnose and resolve a COMSOL Multiphysics modeling or solver failure."
    )
    def troubleshoot_comsol_issue(
        error_message: str = "",
        physics: str = "",
    ) -> str:
        return (
            "Diagnose the COMSOL simulation issue using verified resources:\n"
            f"- Reported error: {error_message or '(inspect recent tool output)'}\n"
            f"- Physics context: {physics or '(check model tree)'}\n"
            "1. Read `comsol://knowledge/troubleshooting` and `comsol://api/verified-tags/6.4`.\n"
            "2. Call `comsol_doctor` to verify session mode (client-server vs stand-alone) and port.\n"
            "3. Call `model_preflight_check` and `model_manage(action='inspect')` to check material properties, "
            "selections, and multiphysics links before retrying `study_solve`."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for parametric water electrolyzer modeling, auxiliary sweeps, and conservation checks."
    )
    def electrolyzer_simulation_workflow(
        topology: str = "pem_1d",
        goal: str = "PEM water electrolyzer polarization curve and loss breakdown",
    ) -> str:
        return (
            f"Run the water electrolyzer simulation workflow for goal: {goal}\n"
            f"1. Call `comsol_doctor` to confirm backend/release (`pem_1d`, `alkaline_2d`, "
            "`scd_thermal_2d`, `rib_channel_2d`, or `rib_channel_3d`).\n"
            f"2. Call `electrolyzer_build(topology='{topology}', params={{...}})` to build geometry, "
            "materials, WaterElectrolyzer/SecondaryCurrentDistribution physics, optional ElectrochemicalHeating, "
            "mesh, and run `model_preflight_check` automatically.\n"
            "3. Call `electrolyzer_analyze(model_id=..., voltages=[1.45, 1.55, 1.65, 1.75, 1.85, 1.95, 2.05], "
            "output_dir=...)` to run one native Stationary `auxiliary_sweep` with continuation, extract "
            "polarization/H2/HHV/overpotential KPIs, verify charge & energy conservation, and export CSV/PNG/script.\n"
            "4. For custom edits after `electrolyzer_build`, modify boundaries with `boundary_inspect(allow_subset=True)` "
            "+ `boundary_add`, or export standalone Python/Java via `model_manage`."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for air-battery cathode O2 mass-transport modeling, limiting current, and Faraday O2 balance."
    )
    def air_cathode_simulation_workflow(
        topology: str = "air_cathode_2d",
        goal: str = "Air-battery cathode O2 diffusion limitation and under-rib depletion analysis",
    ) -> str:
        return (
            f"Run the air-battery cathode mass-transport workflow for goal: {goal}\n"
            "1. Call `comsol_doctor` to verify backend/release and Electrochemistry / Battery / Chemical modules.\n"
            f"2. Call `air_cathode_build(topology='{topology}', params={{...}})` (`air_cathode_1d` or `air_cathode_2d`) "
            "to build the GDL + electrolyte geometry, DilutedSpecies O2 transport, SecondaryCurrentDistribution "
            "ConcentrationDependentKinetics ORR, mesh, and run `model_preflight_check`.\n"
            "3. Call `air_cathode_analyze(model_id=..., voltages=[1.30, 1.15, 1.00, 0.85, 0.70, 0.55], "
            "output_dir=...)` to solve the native discharge auxiliary sweep, verify Faraday O2 mass conservation "
            "(via `tds.ntflux_c`) and charge balance, and export CSV/PNG/dashboard/script."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for IEC 61215 PV module mechanical load simulation, large-deflection sweeps, layer safety factors, and modal analysis."
    )
    def pv_module_load_workflow(
        topology: str = "pv_framed_3d",
        goal: str = "IEC 61215 +5400 Pa snow load and -2400 Pa wind uplift stress & deflection analysis",
    ) -> str:
        return (
            f"Run the PV module mechanical load workflow for goal: {goal}\n"
            "1. Call `comsol_doctor` to verify backend/release and Structural Mechanics module.\n"
            f"2. Call `pv_module_build(topology='{topology}', params={{...}})` (`pv_glass_plate_3d`, "
            "`pv_laminate_3d`, or `pv_framed_3d` with `glass_backsheet` or `dual_glass`, `eva`/`poe`, "
            "`four_clamp`/`fixed_edges`/`simply_supported`, and `geometric_nonlinearity=True`) to build "
            "the quarter-symmetry 3D stack, swept hexahedral mesh, SymmetrySolid/BoundaryLoad/Fixed BCs, "
            "and run `model_preflight_check` automatically.\n"
            "3. Call `pv_module_analyze(model_id=..., pressures_Pa=[600, 1200, 2400, 3600, 5400], "
            "include_eigenfrequency=True, output_dir=...)` to solve the geometrically nonlinear load ramp "
            "and eigenmodes, verify `solid.RFz` static force equilibrium, inspect per-layer peak principal "
            "stresses (glass, silicon cell, Al 6063 frame) and safety factors, and export CSV/PNG/script."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for COMSOL 6.4 electrostatic force, Moving Mesh electromechanics, and MEMS pull-in voltage tracking."
    )
    def electrostatic_force_workflow(
        topology: str = "es_pull_in_2d",
        goal: str = "Compute electrostatic force, 4-way Maxwell/reaction verification, and exact MEMS pull-in voltage",
    ) -> str:
        return (
            f"Run the electrostatic force simulation workflow for goal: {goal}\n"
            "1. Call `comsol_doctor` to verify backend/release and MEMS / AC/DC modules.\n"
            f"2. Call `electrostatic_force_build(topology='{topology}', params={{...}})` "
            "(`es_parallel_plate_3d`, `es_cantilever_3d`, or `es_pull_in_2d` with "
            "`pull_in_mode='displacement_controlled'` or `'voltage_sweep'`, `include_moving_mesh=True`) "
            "to enable `defineAllFrames(True)`, build Moving Mesh `DeformingDomain`, `DomainTerminal`, "
            "`ForceCalculation`, `ElectromechanicalForces`, and run `model_preflight_check`.\n"
            "3. Call `electrostatic_force_analyze(model_id=..., sweep_values=[...], output_dir=...)` "
            "to solve the coupled sweep, verify `es.Forcez_*` / `es.dnTz` / `solid.RFz` / `es.intWe` "
            "(or capture exact pull-in `V_pi` via `GlobalEquations`), and export CSV/PNG/dashboard/script."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for COMSOL 6.4 electromagnetics (parallel wires, 2D axi induction heating, 3D RF cavity) with native raw PNG export."
    )
    def electromagnetics_workflow(
        topology: str = "em_induction_heating_2daxi",
        goal: str = "Solve electromagnetic fields, heating or RF resonance, and export native COMSOL raw PNGs",
    ) -> str:
        return (
            f"Run the electromagnetics simulation workflow for goal: {goal}\n"
            "1. Call `comsol_doctor` to verify AC/DC / RF / Heat Transfer licenses and client-server session.\n"
            f"2. Call `electromagnetics_build(topology='{topology}', params={{...}})` "
            "(`em_parallel_wires_2d`, `em_induction_heating_2daxi`, or `em_cavity_resonator_3d`). "
            "COMSOL 6.4 uses `InductionCurrents` (not `MagneticFields`), mirrors `relpermittivity`/`relpermeability`, "
            "and uses `HeatFluxBoundary(HeatFluxType='ConvectiveHeatFlux')`.\n"
            "3. Call `electromagnetics_analyze(model_id=..., output_dir=...)` to solve, verify Ampere force, "
            "exact `2*pi*r` energy balance, or TE101 frequency/Q factor, and export native COMSOL PNGs."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for COMSOL 6.4 lithium plating, dendrite growth, pulse-reverse leveling, and Sand's time depletion."
    )
    def lithium_plating_workflow(
        topology: str = "li_dendrite_growth_2d",
        goal: str = "Simulate lithium dendrite growth or pulse-reverse suppression and export native COMSOL raw PNGs",
    ) -> str:
        return (
            f"Run the lithium plating / dendrite simulation workflow for goal: {goal}\n"
            "1. Call `comsol_doctor` to verify Electrochemistry / Electrodeposition / Battery Design licenses.\n"
            f"2. Call `lithium_plating_build(topology='{topology}', params={{...}})` "
            "(`li_dendrite_growth_2d` with `plating_mode='dc'|'pulse_reverse'`, `li_dendrite_tertiary_2d`, "
            "or `li_plating_1d_onset`).\n"
            "3. Call `lithium_plating_analyze(model_id=..., output_dir=...)` to solve transient plating with "
            "Deformed Geometry, verify Faraday thickness / leveling / Sand's time, and export native COMSOL PNGs."
        )

    @mcp.prompt(
        description="Fast 2-step workflow for COMSOL 6.4 ultrasonic NDT (pulse-echo, PZT-5H transducer, angle-beam wedge, immersion UT, Lamb-wave SAFE dispersion)."
    )
    def ultrasonic_ndt_workflow(
        topology: str = "ut_pulse_echo_2d",
        goal: str = "Simulate ultrasonic pulse-echo flaw detection, angle-beam shear refraction, immersion coupling, or Lamb-wave dispersion",
    ) -> str:
        return (
            f"Run the ultrasonic NDT simulation workflow for goal: {goal}\n"
            "1. Call `comsol_doctor` to verify Acoustics / MEMS / Structural Mechanics licenses and client-server session.\n"
            f"2. Call `ultrasonic_ndt_build(topology='{topology}', params={{...}})` "
            "(`ut_pulse_echo_2d`, `ut_angle_beam_2d`, `ut_immersion_2d`, or `ut_lamb_dispersion_2d`).\n"
            "3. Call `ultrasonic_ndt_analyze(model_id=..., output_dir=...)` to solve, verify wave speeds / "
            "flaw ToF / Snell mode conversion / fluid-solid transmission / Rayleigh-Lamb phase velocities, "
            "and export CSV, replay script, and native COMSOL PNGs."
        )

    mcp._comsol_config = replace(cfg)
    mcp._comsol_backend = active_backend
    mcp._comsol_job_manager = job_manager
    return mcp
