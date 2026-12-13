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
from pydantic import AnyHttpUrl, Field
from starlette.applications import Starlette

from comsol_mcp.backends import create_backend
from comsol_mcp.backends.postprocess import model_tree_fingerprint
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.couplings import RECIPES
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import export_verified_tags_doc
from comsol_mcp.jobs import JobManager, JobUnavailableError
from comsol_mcp.knowledge import (
    get_best_practices_markdown,
    get_physics_guides_markdown,
    get_troubleshooting_markdown,
)
from comsol_mcp.models import (
    BoundarySelection,
    LocalSizeSpec,
    SelectionRef,
    StudyStepSpec,
    err_response,
    ok_response,
)
from comsol_mcp.mph_inspector import inspect_mph_file
from comsol_mcp.security import StaticBearerTokenVerifier, validate_http_security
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
    ) -> dict[str, Any]:
        return active_backend.model_create(
            name=name, dim=dim, component_tag=component_tag, geom_tag=geom_tag
        )

    @mcp.tool(
        description=(
            "Manage open COMSOL models: open, save, close, list, inspect model tree "
            "(including fluid-structure bindings and CouplingType), "
            "inspect_file (.mph ZIP/XML offline without COMSOL), or export a standalone "
            "runnable Python (mph) script. Live only: export_java writes native model "
            "source to a new ClassName.java file. Review paths and model history before sharing."
        )
    )
    def model_manage(
        action: Literal[
            "open", "save", "close", "list", "inspect", "inspect_file", "export_script", "export_java"
        ],
        model_id: str | None = None,
        path: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        if action == "list":
            return active_backend.model_list()
        if action == "inspect_file":
            if not path:
                return err_response("'path' is required for action='inspect_file'.")
            return inspect_mph_file(path=path, workspace_dir=cfg.workspace_dir)
        if action == "open":
            if not path:
                return err_response("'path' is required for action='open'.")
            return active_backend.model_open(path=path, name=name)
        if not model_id:
            return err_response(f"'model_id' is required for action='{action}'.")
        if action == "save":
            if not path:
                return err_response("'path' is required for action='save'.")
            return active_backend.model_save(model_id=model_id, path=path)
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
        properties: dict[str, str] | None = None,
        preset: str | None = None,
        selection: SelectionRef | None = None,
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
            "expected_measure (area in 3D or length in 2D, geometry units, rel_tol 1e-5). "
            "Pass inspection_id and matched_entities to boundary_add. Mock is synthetic."
        )
    )
    def boundary_inspect(
        model_id: str,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=256)] = 64,
        position: Literal["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"] | None = None,
        expected_count: Annotated[int, Field(gt=0)] | None = None,
        expected_measure: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None,
    ) -> dict[str, Any]:
        return active_backend.boundary_inspect(
            model_id, offset, limit, position, expected_count, expected_measure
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
            "FreeTet (3D) or FreeTri (2D) mesh."
        )
    )
    def mesh_build(
        model_id: str,
        mesh_tag: str = "mesh1",
        preset: Literal["coarse", "normal", "fine", "finer"] | None = None,
        hmax: str | None = None,
        hmin: str | None = None,
        local_refinements: list[LocalSizeSpec] | None = None,
    ) -> dict[str, Any]:
        specs = [spec.model_dump() for spec in (local_refinements or [])]
        return active_backend.mesh_build(
            model_id=model_id,
            mesh_tag=mesh_tag,
            preset=preset,
            hmax=hmax,
            hmin=hmin,
            local_refinements=specs,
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
            "CurrentDistributionInitialization + Stationary) synchronously or asynchronously via JobManager."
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
            "CurrentDistributionInitialization",
        ] = "Stationary",
        step_params: dict[str, Any] | None = None,
        steps: list[StudyStepSpec] | None = None,
        async_mode: bool = False,
    ) -> dict[str, Any]:
        step_dicts = [s.model_dump() for s in steps] if steps else None
        if not async_mode:
            return active_backend.study_solve(
                model_id=model_id,
                study_tag=study_tag,
                study_type=study_type,
                step_params=step_params,
                steps=step_dicts,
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

    @mcp.tool(description="Check status, elapsed time, and results of an asynchronous solve job.")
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
            "Compute derived numerical integrals, averages, point evaluations, or global "
            "expressions (e.g. total electrode current cd.itot/we.itot, heat flux, pressure drop)."
        )
    )
    def field_integrate(
        model_id: str,
        expr: str,
        operation: Literal["integral", "average", "point", "global"] = "integral",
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
            "Export a real nodal field to PNG or CSV. Use model_manage inspect for dataset_tag. "
            "solution_index selects a 1-based time/frequency sample (default last)."
        )
    )
    def result_export(
        model_id: str,
        expr: str,
        output_path: str,
        format: Literal["png", "csv"] = "png",
        unit: str | None = None,
        slice_axis: Literal["x", "y", "z"] | None = None,
        slice_value: float | None = None,
        dataset_tag: str | None = None,
        solution_index: SolutionIndex | None = None,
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
        )

    @mcp.resource("comsol://api/capabilities", mime_type="application/json")
    def capabilities_resource() -> str:
        """Static project evidence. Use doctor to check local installations and licenses."""
        return json.dumps(
            {
                "backend": cfg.backend,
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
                            "SecondaryCurrentDistribution + ElectrochemicalHeating (2D/3D Rib-Channel)",
                        ],
                        "flow_control_comparison": ["NonIsothermalFlow"],
                        "imported_transient_models": ["FluidStructureInteractionBC (MEMS, ALE)"],
                        "node_creation_only": ["AcousticStructureBoundary"],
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

    mcp._comsol_config = replace(cfg)
    mcp._comsol_backend = active_backend
    mcp._comsol_job_manager = job_manager
    return mcp
