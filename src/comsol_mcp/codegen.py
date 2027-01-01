"""Standalone Python (mph) script recorder for reproducible COMSOL workflows."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from comsol_mcp.guardrails.registry import (
    MATERIAL_PROPERTY_GROUP_LABELS,
    boundary_property_target,
    material_property_groups,
)
from comsol_mcp.security import safe_ident
from comsol_mcp.versions import release_line


def _format_java_value(value: Any) -> str:
    """Render a Python value into JPype-safe COMSOL Java API literal syntax."""
    if isinstance(value, list):
        if value and all(isinstance(v, list) for v in value):
            rows = [[str(item) for item in row] for row in value]
            return f"jpype.JArray(jpype.JString, 2)({rows!r})"
        if value and all(isinstance(v, bool) for v in value):
            return f"jpype.JArray(jpype.JBoolean, 1)({value!r})"
        if value and all(isinstance(v, int) for v in value):
            return f"jpype.JArray(jpype.JInt, 1)({value!r})"
        if value and all(isinstance(v, float) for v in value):
            return f"jpype.JArray(jpype.JDouble, 1)({value!r})"
        return f"jpype.JArray(jpype.JString, 1)({[str(v) for v in value]!r})"
    if isinstance(value, bool):
        return f"jpype.JBoolean({value!r})"
    if isinstance(value, int):
        return f"jpype.JInt({value!r})"
    if isinstance(value, float):
        return f"jpype.JDouble({value!r})"
    return repr(value)


@dataclass
class ScriptRecorder:
    """Records MCP modeling operations and renders a runnable mph Python script."""

    model_name: str
    dim: int = 3
    component_tag: str = "comp1"
    geom_tag: str = "geom1"
    session_mode: str = "client-server"
    loaded_from: str | None = None
    lines: list[str] = field(default_factory=list)
    comsol_version: str | None = None
    cores: int | None = None
    axisymmetric: bool = False

    def __post_init__(self) -> None:
        if not self.lines:
            header = [
                "import re",
                "import jpype",
                "import mph",
                "import numpy as np",
                "",
                f"mph.option('session', {self.session_mode!r})",
            ]
            kwargs = []
            if self.comsol_version:
                kwargs.append(f"version={self.comsol_version!r}")
            if self.cores is not None:
                kwargs.append(f"cores={self.cores!r}")
            header.append(f"client = mph.start({', '.join(kwargs)})")
            if self.comsol_version:
                header.extend(
                    [
                        r"runtime = re.search(r'\b(\d+\.\d+)', str(client.java.getComsolVersion()))",
                        f"if (str(client.version) != {self.comsol_version!r} or not runtime",
                        f"        or runtime.group(1) != {release_line(self.comsol_version)!r}):",
                        "    raise RuntimeError('COMSOL version mismatch. Run in a new process.')",
                    ]
                )
            if self.loaded_from is not None:
                header.extend(
                    [
                        f"pymodel = client.load({self.loaded_from!r})",
                        "j = pymodel.java",
                        f"comp = j.component({self.component_tag!r})",
                        f"geom = comp.geom({self.geom_tag!r})",
                    ]
                )
            else:
                header.extend(
                    [
                        f"pymodel = client.create({self.model_name!r})",
                        "j = pymodel.java",
                        f"comp = j.component().create({self.component_tag!r}, True)",
                        f"geom = comp.geom().create({self.geom_tag!r}, {self.dim})",
                    ]
                )
                if self.axisymmetric and self.dim in (1, 2):
                    header.append("geom.axisymmetric(True)")
            self.lines.extend(header)

    def record_params(self, params: dict[str, str]) -> None:
        for key, value in params.items():
            self.lines.append(f"j.param().set({key!r}, {value!r})")

    def record_primitive(self, shape: str, tag: str, properties: dict[str, Any]) -> None:
        var = safe_ident("feat", tag)
        self.lines.append(f"{var} = geom.create({tag!r}, {shape!r})")
        for key, val in properties.items():
            self.lines.append(f"{var}.set({key!r}, {_format_java_value(val)})")

    def record_geom_op(
        self,
        op: str,
        tag: str,
        inputs: list[str],
        properties: dict[str, Any] | None = None,
    ) -> None:
        var = safe_ident("op", tag)
        self.lines.append(f"{var} = geom.create({tag!r}, {op!r})")
        if inputs:
            self.lines.append(
                f"{var}.selection('input').set({_format_java_value([str(x) for x in inputs])})"
            )
        for key, val in (properties or {}).items():
            self.lines.append(f"{var}.set({key!r}, {_format_java_value(val)})")

    def record_geom_build(self) -> None:
        self.lines.append("geom.run('fin')")

    def record_selection(self, tag: str, kind: str, params: dict[str, Any]) -> None:
        var = safe_ident("sel", tag)
        self.lines.append(f"{var} = comp.selection().create({tag!r}, {kind!r})")
        ordered = dict(params)
        entities = ordered.pop("entities", None)
        if "entitydim" in ordered:
            self.lines.append(f"{var}.set('entitydim', {str(ordered.pop('entitydim'))!r})")
        for key, val in ordered.items():
            self.lines.append(f"{var}.set({key!r}, {_format_java_value(val)})")
        if entities is not None and isinstance(entities, list):
            ints = [int(x) for x in entities]
            self.lines.append(f"{var}.set(jpype.JArray(jpype.JInt, 1)({ints!r}))")

    def record_material(
        self,
        tag: str,
        label: str,
        properties: dict[str, Any],
        selection_mode: str,
        selection_name: str | None = None,
        entities: list[int] | None = None,
        *,
        entity_dim: int | None = None,
    ) -> None:
        mvar = safe_ident("mat", tag)
        gvar = safe_ident("grp", tag)
        self.lines.append(f"{mvar} = comp.material().create({tag!r}, 'Common')")
        self.lines.append(f"{mvar}.label({label!r})")
        if entity_dim is not None:
            self.lines.append(f"{mvar}.selection().geom({self.geom_tag!r}, {int(entity_dim)})")
        self._append_selection_lines(mvar, selection_mode, selection_name, entities)
        for group, values in material_property_groups(properties).items():
            if group != "def":
                group_label = MATERIAL_PROPERTY_GROUP_LABELS.get(group, group)
                self.lines.append(
                    f"if {group!r} not in map(str, {mvar}.propertyGroup().tags()):"
                )
                self.lines.append(
                    f"    {mvar}.propertyGroup().create({group!r}, {group_label!r})"
                )
            self.lines.append(f"{gvar} = {mvar}.propertyGroup({group!r})")
            for key, val in values.items():
                self.lines.append(f"{gvar}.set({key!r}, {_format_java_value(val)})")

    def record_physics(
        self,
        tag: str,
        interface: str,
        geom_tag: str,
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        properties: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        pvar = safe_ident("phys", tag)
        self.lines.append(
            f"{pvar} = comp.physics().create({tag!r}, {interface!r}, {geom_tag!r})"
        )
        if selection_mode != "all" or selection_name is not None or entities is not None:
            self._append_selection_lines(pvar, selection_mode, selection_name, entities)
        for prop_group, group_vals in (properties or {}).items():
            for key, val in group_vals.items():
                self.lines.append(
                    f"{pvar}.prop({prop_group!r}).set({key!r}, {_format_java_value(val)})"
                )

    def record_boundary(
        self,
        physics_tag: str,
        feature_tag: str,
        feature_type: str,
        dim: int,
        properties: dict[str, Any],
        selection_mode: str | None,
        selection_name: str | None = None,
        entities: list[int] | None = None,
        parent_feature: str | None = None,
        mode: str = "upsert",
    ) -> None:
        pvar = f"comp.physics({physics_tag!r})" if self.loaded_from else safe_ident("phys", physics_tag)
        if parent_feature:
            container_expr = pvar
            for seg in parent_feature.split("/"):
                container_expr += f".feature({seg!r})"
            cvar = safe_ident("parent", physics_tag, parent_feature)
            self.lines.append(f"{cvar} = {container_expr}")
            var = safe_ident("bc", physics_tag, parent_feature, feature_tag)
        else:
            cvar = pvar
            var = safe_ident("bc", physics_tag, feature_tag)

        if mode == "create":
            self.lines.append(
                f"{var} = {cvar}.create({feature_tag!r}, {feature_type!r}, {dim})"
            )
        elif mode == "update":
            self.lines.append(f"{var} = {cvar}.feature({feature_tag!r})")
        else:
            self.lines.extend(
                [
                    f"if {feature_tag!r} in map(str, {cvar}.feature().tags()):",
                    f"    {var} = {cvar}.feature({feature_tag!r})",
                    "else:",
                    f"    {var} = {cvar}.create({feature_tag!r}, {feature_type!r}, {dim})",
                ]
            )
        if selection_mode is not None and feature_type != "GlobalEquations":
            self._append_selection_lines(var, selection_mode, selection_name, entities)
        for key, val in properties.items():
            child, prop = boundary_property_target(feature_type, key)
            target = f"{var}.feature({child!r})" if child else var
            self.lines.append(f"{target}.set({prop!r}, {_format_java_value(val)})")

    def record_coupling(
        self,
        tag: str,
        java_type: str,
        properties: dict[str, Any],
        *,
        entities: list[int] | None = None,
        selection_all: bool = False,
    ) -> None:
        var = safe_ident("mp", tag)
        self.lines.append(
            f"{var} = comp.multiphysics().create({tag!r}, {java_type!r}, {self.geom_tag!r})"
        )
        for key, val in properties.items():
            self.lines.append(f"{var}.set({key!r}, {_format_java_value(val)})")
        if entities:
            ints = [int(x) for x in entities]
            self.lines.append(f"{var}.selection().set(jpype.JArray(jpype.JInt, 1)({ints!r}))")
        elif selection_all:
            self.lines.append(f"{var}.selection().all()")

    def record_coord_system(
        self,
        tag: str,
        java_type: str,
        *,
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        properties: dict[str, Any] | None = None,
    ) -> None:
        var = safe_ident("cs", tag)
        self.lines.append(
            f"{var} = (comp.coordSystem({tag!r}) if {tag!r} in map(str, comp.coordSystem().tags()) "
            f"else comp.coordSystem().create({tag!r}, {self.geom_tag!r}, {java_type!r}))"
        )
        if selection_mode != "all" or selection_name is not None or entities is not None:
            self._append_selection_lines(var, selection_mode, selection_name, entities)
        for key, val in (properties or {}).items():
            self.lines.append(f"{var}.set({key!r}, {_format_java_value(val)})")

    def record_common_feature(
        self,
        tag: str,
        java_type: str,
        *,
        selection_mode: str = "all",
        selection_name: str | None = None,
        entities: list[int] | None = None,
        properties: dict[str, Any] | None = None,
    ) -> None:
        var = safe_ident("cf", tag)
        self.lines.append("comp.defineAllFrames(True)")
        self.lines.append(
            f"{var} = (comp.common({tag!r}) if {tag!r} in map(str, comp.common().tags()) "
            f"else comp.common().create({tag!r}, {java_type!r}))"
        )
        self._append_selection_lines(var, selection_mode, selection_name, entities)
        for key, val in (properties or {}).items():
            self.lines.append(f"{var}.set({key!r}, {_format_java_value(val)})")

    def record_component_coupling(
        self,
        tag: str,
        kind: str,
        *,
        entity_dim: int = 0,
        selection_mode: str = "entities",
        entities: list[int] | None = None,
    ) -> None:
        var = safe_ident("cpl", tag)
        self.lines.append(
            f"{var} = (comp.cpl({tag!r}) if {tag!r} in map(str, comp.cpl().tags()) "
            f"else comp.cpl().create({tag!r}, {kind!r}, {self.geom_tag!r}))"
        )
        self.lines.append(f"{var}.selection().geom({self.geom_tag!r}, {int(entity_dim)})")
        self._append_selection_lines(var, selection_mode, None, entities)

    def record_thermal_expansion(
        self,
        solid_tag: str,
        tag: str = "tef1",
        dim: int = 3,
        tref: str = "293.15 [K]",
        temp_expr: str = "T",
        alpha: str | None = None,
    ) -> None:
        pvar = f"comp.physics({solid_tag!r})" if self.loaded_from else safe_ident("phys", solid_tag)
        lvar = safe_ident("lemm", solid_tag)
        tvar = safe_ident("tef", tag)
        self.lines.extend(
            [
                f"{lvar} = {pvar}.feature('lemm1')",
                f"{tvar} = {lvar}.create({tag!r}, 'ThermalExpansion', {dim})",
                f"{tvar}.set('editModelInputs', jpype.JBoolean(True))",
                f"{tvar}.set('minput_temperature_src', 'userdef')",
                f"{tvar}.set('minput_temperature', {temp_expr!r})",
                f"{tvar}.set('minput_strainreferencetemperature_src', 'userdef')",
                f"{tvar}.set('minput_strainreferencetemperature', {tref!r})",
            ]
        )
        if alpha is not None:
            self.lines.append(f"{tvar}.set('alpha_mat', 'userdef')")
            self.lines.append(f"{tvar}.set('alpha', {alpha!r})")

    def record_mesh(
        self,
        mesh_tag: str,
        hmax: str | None = None,
        hmin: str | None = None,
        preset_hauto: int | None = None,
        element_type: str = "FreeTet",
        local_refinements: list[dict[str, Any]] | None = None,
        method: str = "free",
        source_faces: list[int] | None = None,
        sweep_layers: int | None = None,
    ) -> None:
        self.lines.append(
            f"mesh = (comp.mesh({mesh_tag!r}) if {mesh_tag!r} in map(str, comp.mesh().tags()) "
            f"else comp.mesh().create({mesh_tag!r}))"
        )
        if preset_hauto is not None:
            self.lines.append(f"mesh.feature('size').set('hauto', jpype.JInt({preset_hauto}))")
        if hmax is not None:
            self.lines.append(f"mesh.feature('size').set('hmax', {hmax!r})")
        if hmin is not None:
            self.lines.append(f"mesh.feature('size').set('hmin', {hmin!r})")
        for spec in local_refinements or []:
            ltag = str(spec["tag"])
            lvar = safe_ident("loc", ltag)
            self.lines.append(f"{lvar} = mesh.create({ltag!r}, 'Size')")
            self.lines.append(f"{lvar}.set('hmax', {spec['hmax']!r})")
            if spec.get("selection_name"):
                self.lines.append(f"{lvar}.selection().named({spec['selection_name']!r})")
            elif spec.get("entities"):
                ints = [int(x) for x in spec["entities"]]
                edim = int(spec.get("entity_dim", self.dim))
                self.lines.append(f"{lvar}.selection().geom({self.geom_tag!r}, {edim})")
                self.lines.append(
                    f"{lvar}.selection().set(jpype.JArray(jpype.JInt, 1)({ints!r}))"
                )
        if method == "swept" and self.dim == 3:
            self.lines.append("mesh_tags = list(map(str, mesh.feature().tags()))")
            if source_faces:
                ints = [int(x) for x in source_faces]
                self.lines.extend(
                    [
                        "fq1 = mesh.feature('fq1') if 'fq1' in mesh_tags else mesh.create('fq1', 'FreeQuad')",
                        f"fq1.selection().geom({self.geom_tag!r}, 2)",
                        f"fq1.selection().set(jpype.JArray(jpype.JInt, 1)({ints!r}))",
                    ]
                )
            self.lines.append(
                "swe1 = mesh.feature('swe1') if 'swe1' in mesh_tags else mesh.create('swe1', 'Sweep')"
            )
            if sweep_layers is not None:
                self.lines.extend(
                    [
                        "dis1 = (swe1.feature('dis1') if 'dis1' in map(str, swe1.feature().tags()) "
                        "else swe1.create('dis1', 'Distribution'))",
                        f"dis1.set('numelem', jpype.JInt({int(sweep_layers)}))",
                    ]
                )
        elif method == "mapped" and self.dim == 2:
            self.lines.extend(
                [
                    "mesh_tags = list(map(str, mesh.feature().tags()))",
                    "if 'map1' not in mesh_tags:",
                    "    mesh.create('map1', 'Map')",
                ]
            )
        else:
            self.lines.extend(
                [
                    "mesh_tags = list(map(str, mesh.feature().tags()))",
                    f"if 'el1' not in mesh_tags and not any(str(mesh.feature(t).getType()) == "
                    f"{element_type!r} for t in mesh_tags):",
                    f"    mesh.create('el1', {element_type!r})",
                ]
            )
        self.lines.append("mesh.run()")

    @staticmethod
    def study_step_type(study_type: str) -> str:
        """Translate the public MCP study name to its COMSOL Java step type."""
        return "Frequency" if study_type == "FrequencyDomain" else study_type

    @staticmethod
    def _format_auxiliary_sweep_lines(step_var: str, sweep: dict[str, Any]) -> list[str]:
        values_str = " ".join(f"{float(v):g}" for v in sweep["values"])
        lines = [
            f"{step_var}.set('useparam', 'on')",
            f"{step_var}.set('pname', {_format_java_value([str(sweep['param'])])})",
            f"{step_var}.set('plistarr', {_format_java_value([values_str])})",
        ]
        if sweep.get("unit"):
            lines.append(f"{step_var}.set('punit', {_format_java_value([str(sweep['unit'])])})")
        continuation = str(sweep.get("continuation", "last"))
        lines.append(f"{step_var}.set('pcontinuationmode', {continuation!r})")
        return lines

    def record_study_solve(
        self,
        study_tag: str,
        study_type: str,
        step_params: dict[str, Any] | None = None,
        steps: list[dict[str, Any]] | None = None,
        auxiliary_sweep: dict[str, Any] | None = None,
    ) -> None:
        if not steps:
            java_type = self.study_step_type(study_type)
            self.lines.extend(
                [
                    f"if {study_tag!r} in map(str, j.study().tags()):",
                    f"    std = j.study({study_tag!r})",
                    "else:",
                    f"    std = j.study().create({study_tag!r})",
                    f"    std.label({study_tag!r})",
                    "step_tags = list(map(str, std.feature().tags()))",
                    "if len(step_tags) > 1:",
                    "    raise ValueError('Study has multiple steps. Use a new study_tag.')",
                    "if step_tags:",
                    "    step = std.feature(step_tags[0])",
                    f"    if str(step.getType()) != {java_type!r} or not step.isActive():",
                    f"        raise ValueError('Expected an active {java_type} step. Use a new study_tag.')",
                    f"study_node = next((node for node in pymodel / 'studies' if node.tag() == {study_tag!r}), None)",
                    "if study_node is None:",
                    "    raise ValueError('Cannot resolve study in MPh.')",
                    "if not step_tags:",
                    f"    step = std.create('step1', {java_type!r})",
                ]
            )
            for key, val in (step_params or {}).items():
                if key == "fully_coupled":
                    continue
                self.lines.append(f"step.set({key!r}, {_format_java_value(val)})")
            if auxiliary_sweep is not None:
                self.lines.extend(self._format_auxiliary_sweep_lines("step", auxiliary_sweep))
            if (step_params or {}).get("fully_coupled"):
                self.lines.extend(
                    [
                        "std.createAutoSequences('all')",
                        "for _st in map(str, j.sol().tags()):",
                        "    _sol = j.sol(_st)",
                        f"    if str(_sol.study()) == {study_tag!r}:",
                        "        for _ft in map(str, _sol.feature().tags()):",
                        "            _sf = _sol.feature(_ft)",
                        "            if str(_sf.getType()) == 'Stationary':",
                        "                _subs = set(map(str, _sf.feature().tags()))",
                        "                _fc = _sf.feature('fc1') if 'fc1' in _subs else _sf.create('fc1', 'FullyCoupled')",
                        "                _fc.active(True)",
                        "                if 'se1' in _subs: _sf.feature('se1').active(False)",
                        "std.run()",
                    ]
                )
            else:
                self.lines.append("pymodel.solve(study_node)")
            return

        self.lines.extend(
            [
                f"if {study_tag!r} in map(str, j.study().tags()):",
                f"    std = j.study({study_tag!r})",
                "else:",
                f"    std = j.study().create({study_tag!r})",
                f"    std.label({study_tag!r})",
                f"study_node = next((node for node in pymodel / 'studies' if node.tag() == {study_tag!r}), None)",
                "if study_node is None:",
                "    raise ValueError('Cannot resolve study in MPh.')",
            ]
        )
        last_stat_idx = max(
            (i for i, s in enumerate(steps) if str(s.get("type", study_type)) == "Stationary"),
            default=-1,
        )
        for idx, spec in enumerate(steps, start=1):
            stag = str(spec.get("tag") or f"step{idx}")
            java_type = self.study_step_type(str(spec["type"]))
            svar = safe_ident("step", study_tag, stag)
            self.lines.append(
                f"{svar} = (std.feature({stag!r}) if {stag!r} in map(str, std.feature().tags()) "
                f"else std.create({stag!r}, {java_type!r}))"
            )
            for key, val in (spec.get("params") or {}).items():
                self.lines.append(f"{svar}.set({key!r}, {_format_java_value(val)})")
            step_sweep = spec.get("auxiliary_sweep")
            if step_sweep is None and auxiliary_sweep is not None and (idx - 1) == last_stat_idx:
                step_sweep = auxiliary_sweep
            if step_sweep is not None:
                self.lines.extend(self._format_auxiliary_sweep_lines(svar, step_sweep))
        self.lines.append("pymodel.solve(study_node)")

    def _append_selection_lines(
        self,
        target_var: str,
        mode: str,
        name: str | None,
        entities: list[int] | None,
    ) -> None:
        if mode == "all":
            self.lines.append(f"{target_var}.selection().all()")
        elif mode == "named" and name:
            self.lines.append(f"{target_var}.selection().named({name!r})")
        elif mode == "entities" and entities:
            ints = [int(x) for x in entities]
            self.lines.append(
                f"{target_var}.selection().set(jpype.JArray(jpype.JInt, 1)({ints!r}))"
            )

    def render(self) -> str:
        """Render the complete standalone Python script."""
        footer = [
            "",
            "# Example post-processing:",
            "# values = pymodel.evaluate('T', 'K')",
            "# print('min/max:', float(np.min(values)), float(np.max(values)))",
            "# client.disconnect()",
        ]
        return "\n".join([*self.lines, *footer]) + "\n"
