"""COMSOL 6.4 Java API code generator for standalone export and batch/client-server jobs."""

from __future__ import annotations

from typing import Any

from comsol_mcp.guardrails.registry import (
    MATERIAL_PROPERTY_GROUP_LABELS,
    boundary_property_target,
    material_property_groups,
)
from comsol_mcp.security import safe_ident

BATCH_OK_SENTINEL = "COMSOL_MCP_BATCH_OK"


def java_string(value: str) -> str:
    """Escape a Python string into a safe ASCII Java string literal."""
    out: list[str] = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 32 or code > 126:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def java_value(value: Any) -> str:
    """Format a Python value into a typed COMSOL Java API literal."""
    if isinstance(value, list):
        if value and all(isinstance(v, list) for v in value):
            row_lits = [
                "{" + ", ".join(java_string(str(item)) for item in row) + "}"
                for row in value
            ]
            return f"new String[][]{{{', '.join(row_lits)}}}"
        if value and all(isinstance(v, bool) for v in value):
            items = ", ".join("true" if v else "false" for v in value)
            return f"new boolean[]{{{items}}}"
        if value and all(isinstance(v, int) for v in value):
            items = ", ".join(str(int(v)) for v in value)
            return f"new int[]{{{items}}}"
        if value and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            if any(isinstance(v, float) for v in value):
                items = ", ".join(repr(float(v)) for v in value)
                return f"new double[]{{{items}}}"
            items = ", ".join(str(int(v)) for v in value)
            return f"new int[]{{{items}}}"
        items = ", ".join(java_string(str(v)) for v in value)
        return f"new String[]{{{items}}}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, float):
        return repr(float(value))
    return java_string(str(value))


def _study_step_type(study_type: str) -> str:
    return "Frequency" if study_type == "FrequencyDomain" else study_type


def _selection_lines(
    target_var: str,
    mode: str | None,
    name: str | None = None,
    entities: list[int] | None = None,
    indent: str = "        ",
) -> list[str]:
    if mode == "all":
        return [f"{indent}{target_var}.selection().all();"]
    if mode == "named" and name:
        return [f"{indent}{target_var}.selection().named({java_string(name)});"]
    if mode == "entities" and entities:
        ints = ", ".join(str(int(x)) for x in entities)
        return [f"{indent}{target_var}.selection().set(new int[]{{{ints}}});"]
    return []


def _render_ops_lines(
    ops: list[dict[str, Any]],
    *,
    dim: int,
    component_tag: str,
    geom_tag: str,
    indent: str = "        ",
    for_batch_runner: bool = False,
) -> list[str]:
    lines: list[str] = []
    idx = 0
    for op in ops:
        idx += 1
        kind = op["op"]
        if kind == "param_set":
            for k, v in op["params"].items():
                lines.append(f"{indent}model.param().set({java_string(str(k))}, {java_string(str(v))});")
        elif kind == "geom_primitive":
            tag = str(op["tag"])
            shape = str(op["shape"])
            gt = str(op.get("geom_tag", geom_tag))
            gvar = safe_ident("gf", tag, str(idx))
            lines.append(
                f"{indent}GeomFeature {gvar} = Arrays.asList(comp.geom({java_string(gt)}).feature().tags()).contains({java_string(tag)}) "
                f"? comp.geom({java_string(gt)}).feature({java_string(tag)}) "
                f": comp.geom({java_string(gt)}).create({java_string(tag)}, {java_string(shape)});"
            )
            for k, v in op.get("properties", {}).items():
                lines.append(f"{indent}{gvar}.set({java_string(str(k))}, {java_value(v)});")
        elif kind == "geom_operation":
            tag = str(op["tag"])
            op_name = str(op["geom_op"])
            gt = str(op.get("geom_tag", geom_tag))
            gvar = safe_ident("gop", tag, str(idx))
            lines.append(
                f"{indent}GeomFeature {gvar} = Arrays.asList(comp.geom({java_string(gt)}).feature().tags()).contains({java_string(tag)}) "
                f"? comp.geom({java_string(gt)}).feature({java_string(tag)}) "
                f": comp.geom({java_string(gt)}).create({java_string(tag)}, {java_string(op_name)});"
            )
            inputs = op.get("inputs") or []
            if inputs:
                lines.append(
                    f"{indent}{gvar}.selection(\"input\").set({java_value([str(x) for x in inputs])});"
                )
            for k, v in op.get("properties", {}).items():
                lines.append(f"{indent}{gvar}.set({java_string(str(k))}, {java_value(v)});")
        elif kind == "geom_build":
            gt = str(op.get("geom_tag", geom_tag))
            lines.append(f"{indent}comp.geom({java_string(gt)}).run(\"fin\");")
        elif kind == "selection_create":
            tag = str(op["tag"])
            skind = str(op["kind"])
            svar = safe_ident("sel", tag, str(idx))
            lines.append(
                f"{indent}SelectionFeature {svar} = Arrays.asList(comp.selection().tags()).contains({java_string(tag)}) "
                f"? comp.selection({java_string(tag)}) "
                f": comp.selection().create({java_string(tag)}, {java_string(skind)});"
            )
            ordered = dict(op.get("params") or {})
            entities = ordered.pop("entities", None)
            if "entitydim" in ordered:
                lines.append(
                    f"{indent}{svar}.set(\"entitydim\", {java_string(str(ordered.pop('entitydim')))});"
                )
            for k, v in ordered.items():
                lines.append(f"{indent}{svar}.set({java_string(str(k))}, {java_value(v)});")
            if isinstance(entities, list) and entities:
                ints = ", ".join(str(int(x)) for x in entities)
                lines.append(f"{indent}{svar}.set(new int[]{{{ints}}});")
        elif kind == "material_define":
            tag = str(op["tag"])
            label = str(op.get("label", tag))
            mvar = safe_ident("mat", tag, str(idx))
            lines.append(
                f"{indent}Material {mvar} = Arrays.asList(comp.material().tags()).contains({java_string(tag)}) "
                f"? comp.material({java_string(tag)}) "
                f": comp.material().create({java_string(tag)}, \"Common\");"
            )
            lines.append(f"{indent}{mvar}.label({java_string(label)});")
            if op.get("entity_dim") is not None:
                lines.append(
                    f"{indent}{mvar}.selection().geom({java_string(geom_tag)}, {int(op['entity_dim'])});"
                )
            lines.extend(
                _selection_lines(
                    mvar,
                    op.get("selection_mode", "all"),
                    op.get("selection_name"),
                    op.get("entities"),
                    indent=indent,
                )
            )
            for group, values in material_property_groups(op.get("properties") or {}).items():
                if group != "def":
                    glabel = MATERIAL_PROPERTY_GROUP_LABELS.get(group, group)
                    lines.append(
                        f"{indent}if (!Arrays.asList({mvar}.propertyGroup().tags()).contains({java_string(group)})) {{"
                    )
                    lines.append(
                        f"{indent}    {mvar}.propertyGroup().create({java_string(group)}, {java_string(glabel)});"
                    )
                    lines.append(f"{indent}}}")
                gvar = safe_ident("grp", tag, group, str(idx))
                lines.append(f"{indent}MaterialModel {gvar} = {mvar}.propertyGroup({java_string(group)});")
                for k, v in values.items():
                    lines.append(f"{indent}{gvar}.set({java_string(str(k))}, {java_value(v)});")
        elif kind == "physics_add":
            tag = str(op["tag"])
            iface = str(op["interface"])
            gt = str(op.get("geom_tag", geom_tag))
            pvar = safe_ident("phys", tag, str(idx))
            lines.append(
                f"{indent}Physics {pvar} = Arrays.asList(comp.physics().tags()).contains({java_string(tag)}) "
                f"? comp.physics({java_string(tag)}) "
                f": comp.physics().create({java_string(tag)}, {java_string(iface)}, {java_string(gt)});"
            )
            sel_mode = op.get("selection_mode", "all")
            sel_name = op.get("selection_name")
            sel_ents = op.get("entities")
            if sel_mode != "all" or sel_name is not None or sel_ents is not None:
                lines.extend(_selection_lines(pvar, sel_mode, sel_name, sel_ents, indent=indent))
            for pg_name, pg_vals in (op.get("properties") or {}).items():
                for k, v in pg_vals.items():
                    lines.append(
                        f"{indent}{pvar}.prop({java_string(str(pg_name))}).set({java_string(str(k))}, {java_value(v)});"
                    )
        elif kind == "boundary_add":
            ptag = str(op["physics_tag"])
            ftag = str(op["feature_tag"])
            ftype = str(op["feature_type"])
            fdim = -1 if ftype == "GlobalEquations" else int(op["dim"])
            mode = str(op.get("mode", "upsert"))
            parent = op.get("parent_feature")
            cvar = safe_ident("bcont", ptag, ftag, str(idx))
            bvar = safe_ident("bc", ptag, ftag, str(idx))
            if parent:
                segs = "".join(f".feature({java_string(s)})" for s in str(parent).split("/"))
                lines.append(f"{indent}PhysicsFeature {cvar} = comp.physics({java_string(ptag)}){segs};")
            else:
                lines.append(f"{indent}Physics {cvar} = comp.physics({java_string(ptag)});")
            if mode == "create":
                lines.append(
                    f"{indent}PhysicsFeature {bvar} = {cvar}.create({java_string(ftag)}, {java_string(ftype)}, {fdim});"
                )
            elif mode == "update":
                lines.append(f"{indent}PhysicsFeature {bvar} = {cvar}.feature({java_string(ftag)});")
            else:
                lines.append(
                    f"{indent}PhysicsFeature {bvar} = Arrays.asList({cvar}.feature().tags()).contains({java_string(ftag)}) "
                    f"? {cvar}.feature({java_string(ftag)}) "
                    f": {cvar}.create({java_string(ftag)}, {java_string(ftype)}, {fdim});"
                )
            sel_mode = op.get("selection_mode")
            sel_name = op.get("selection_name")
            sel_ents = op.get("entities")
            if sel_mode is not None and ftype != "GlobalEquations":
                lines.extend(_selection_lines(bvar, sel_mode, sel_name, sel_ents, indent=indent))
            for k, v in (op.get("properties") or {}).items():
                child, prop = boundary_property_target(ftype, str(k))
                target_expr = f"{bvar}.feature({java_string(child)})" if child else bvar
                lines.append(f"{indent}{target_expr}.set({java_string(prop)}, {java_value(v)});")
            if (
                for_batch_runner
                and not parent
                and fdim == dim - 1
                and sel_mode is not None
                and sel_mode != "all"
            ):
                lines.append(f"{indent}int[] {bvar}_obs = {bvar}.selection().entities({fdim});")
                lines.append(
                    f"{indent}if ({bvar}_obs.length == 0) {{ throw new IllegalStateException("
                    + java_string(f"Boundary '{ftag}' resolved to 0 entities.")
                    + "); }"
                )
        elif kind == "multiphysics_add":
            coupling = str(op["coupling"])
            tag = str(op["tag"])
            if coupling == "ThermalExpansion":
                solid_tag = str(op.get("solid_tag", "solid"))
                tref = str(op.get("tref", "293.15 [K]"))
                temp_expr = str(op.get("temp_expr", "T"))
                alpha = op.get("alpha")
                tvar = safe_ident("tef", tag, str(idx))
                lines.append(
                    f"{indent}PhysicsFeature {tvar} = Arrays.asList(comp.physics({java_string(solid_tag)}).feature(\"lemm1\").feature().tags()).contains({java_string(tag)}) "
                    f"? comp.physics({java_string(solid_tag)}).feature(\"lemm1\").feature({java_string(tag)}) "
                    f": comp.physics({java_string(solid_tag)}).feature(\"lemm1\").create({java_string(tag)}, \"ThermalExpansion\", {dim});"
                )
                lines.append(f"{indent}{tvar}.set(\"editModelInputs\", true);")
                lines.append(f"{indent}{tvar}.set(\"minput_temperature_src\", \"userdef\");")
                lines.append(f"{indent}{tvar}.set(\"minput_temperature\", {java_string(temp_expr)});")
                lines.append(f"{indent}{tvar}.set(\"minput_strainreferencetemperature_src\", \"userdef\");")
                lines.append(f"{indent}{tvar}.set(\"minput_strainreferencetemperature\", {java_string(tref)});")
                if alpha is not None:
                    lines.append(f"{indent}{tvar}.set(\"alpha_mat\", \"userdef\");")
                    lines.append(f"{indent}{tvar}.set(\"alpha\", {java_string(str(alpha))});")
            else:
                java_type = str(op["java_type"])
                mvar = safe_ident("mp", tag, str(idx))
                lines.append(
                    f"{indent}MultiphysicsCoupling {mvar} = Arrays.asList(comp.multiphysics().tags()).contains({java_string(tag)}) "
                    f"? comp.multiphysics({java_string(tag)}) "
                    f": comp.multiphysics().create({java_string(tag)}, {java_string(java_type)}, {java_string(geom_tag)});"
                )
                for k, v in (op.get("properties") or {}).items():
                    lines.append(f"{indent}{mvar}.set({java_string(str(k))}, {java_value(v)});")
                mp_entities = op.get("entities")
                if str(op.get("coupling")) not in {
                    "ElectromechanicalForces",
                    "PiezoelectricEffect",
                    "PiezoelectricEffectTimeExplicit",
                    "DeformingElectrodeSurface",
                    "NonDeformingBoundary",
                }:
                    if isinstance(mp_entities, list) and mp_entities:
                        ints = ", ".join(str(int(x)) for x in mp_entities)
                        lines.append(f"{indent}{mvar}.selection().set(new int[]{{{ints}}});")
                    else:
                        lines.append(f"{indent}{mvar}.selection().all();")
                elif str(op.get("coupling")) in {"DeformingElectrodeSurface", "NonDeformingBoundary"}:
                    if isinstance(mp_entities, list) and mp_entities:
                        ints = ", ".join(str(int(x)) for x in mp_entities)
                        lines.append(f"{indent}{mvar}.selection().set(new int[]{{{ints}}});")
        elif kind == "coord_system":
            tag = str(op["tag"])
            java_type = str(op["java_type"])
            csvar = safe_ident("cs", tag, str(idx))
            lines.append(
                f"{indent}Coordsys {csvar} = Arrays.asList(comp.coordSystem().tags()).contains({java_string(tag)}) "
                f"? comp.coordSystem({java_string(tag)}) "
                f": comp.coordSystem().create({java_string(tag)}, {java_string(geom_tag)}, {java_string(java_type)});"
            )
            sel_mode = op.get("selection_mode", "all")
            if sel_mode != "all" or op.get("selection_name") or op.get("entities"):
                lines.extend(
                    _selection_lines(
                        csvar,
                        sel_mode,
                        op.get("selection_name"),
                        op.get("entities"),
                        indent=indent,
                    )
                )
            for k, v in (op.get("properties") or {}).items():
                lines.append(f"{indent}{csvar}.set({java_string(str(k))}, {java_value(v)});")
        elif kind == "common_feature":
            tag = str(op["tag"])
            java_type = str(op["java_type"])
            cvar = safe_ident("cf", tag, str(idx))
            lines.append(f"{indent}comp.defineAllFrames(true);")
            lines.append(
                f"{indent}CommonFeature {cvar} = Arrays.asList(comp.common().tags()).contains({java_string(tag)}) "
                f"? comp.common({java_string(tag)}) "
                f": comp.common().create({java_string(tag)}, {java_string(java_type)});"
            )
            lines.extend(
                _selection_lines(
                    cvar,
                    op.get("selection_mode", "all"),
                    op.get("selection_name"),
                    op.get("entities"),
                    indent=indent,
                )
            )
            for k, v in (op.get("properties") or {}).items():
                lines.append(f"{indent}{cvar}.set({java_string(str(k))}, {java_value(v)});")
        elif kind == "component_coupling":
            tag = str(op["tag"])
            ckind = str(op["kind"])
            edim = int(op.get("entity_dim", 0))
            cpvar = safe_ident("cpl", tag, str(idx))
            lines.append(
                f"{indent}ComponentCoupling {cpvar} = Arrays.asList(comp.cpl().tags()).contains({java_string(tag)}) "
                f"? comp.cpl({java_string(tag)}) "
                f": comp.cpl().create({java_string(tag)}, {java_string(ckind)}, {java_string(geom_tag)});"
            )
            lines.append(f"{indent}{cpvar}.selection().geom({java_string(geom_tag)}, {edim});")
            lines.extend(
                _selection_lines(
                    cpvar,
                    op.get("selection_mode", "entities"),
                    op.get("selection_name"),
                    op.get("entities"),
                    indent=indent,
                )
            )
        elif kind == "mesh_build":
            mtag = str(op.get("mesh_tag", "mesh1"))
            msvar = safe_ident("mesh", mtag, str(idx))
            lines.append(
                f"{indent}MeshSequence {msvar} = Arrays.asList(comp.mesh().tags()).contains({java_string(mtag)}) "
                f"? comp.mesh({java_string(mtag)}) : comp.mesh().create({java_string(mtag)});"
            )
            if op.get("preset_hauto") is not None:
                lines.append(f"{indent}{msvar}.feature(\"size\").set(\"hauto\", {int(op['preset_hauto'])});")
            if op.get("hmax") is not None:
                lines.append(f"{indent}{msvar}.feature(\"size\").set(\"hmax\", {java_string(str(op['hmax']))});")
            if op.get("hmin") is not None:
                lines.append(f"{indent}{msvar}.feature(\"size\").set(\"hmin\", {java_string(str(op['hmin']))});")
            for lidx, spec in enumerate(op.get("local_refinements") or [], start=1):
                ltag = str(spec["tag"])
                lvar = safe_ident("loc", ltag, str(idx), str(lidx))
                lines.append(
                    f"{indent}MeshFeature {lvar} = Arrays.asList({msvar}.feature().tags()).contains({java_string(ltag)}) "
                    f"? {msvar}.feature({java_string(ltag)}) : {msvar}.create({java_string(ltag)}, \"Size\");"
                )
                lines.append(f"{indent}{lvar}.set(\"hmax\", {java_string(str(spec['hmax']))});")
                if spec.get("selection_name"):
                    lines.append(f"{indent}{lvar}.selection().named({java_string(str(spec['selection_name']))});")
                elif spec.get("entities"):
                    ints = ", ".join(str(int(x)) for x in spec["entities"])
                    edim = int(spec.get("entity_dim", dim))
                    lines.append(f"{indent}{lvar}.selection().geom({java_string(geom_tag)}, {edim});")
                    lines.append(f"{indent}{lvar}.selection().set(new int[]{{{ints}}});")
            el_type = str(op.get("element_type", "FreeTet"))
            method = str(op.get("method", "free"))
            source_faces = op.get("source_faces")
            sweep_layers = op.get("sweep_layers")
            if method == "swept" and dim == 3:
                if source_faces:
                    ints = ", ".join(str(int(x)) for x in source_faces)
                    lines.extend(
                        [
                            f"{indent}MeshFeature {msvar}_fq = Arrays.asList({msvar}.feature().tags()).contains(\"fq1\") "
                            f"? {msvar}.feature(\"fq1\") : {msvar}.create(\"fq1\", \"FreeQuad\");",
                            f"{indent}{msvar}_fq.selection().geom({java_string(geom_tag)}, 2);",
                            f"{indent}{msvar}_fq.selection().set(new int[]{{{ints}}});",
                        ]
                    )
                lines.append(
                    f"{indent}MeshFeature {msvar}_swe = Arrays.asList({msvar}.feature().tags()).contains(\"swe1\") "
                    f"? {msvar}.feature(\"swe1\") : {msvar}.create(\"swe1\", \"Sweep\");"
                )
                if sweep_layers is not None:
                    lines.extend(
                        [
                            f"{indent}MeshFeature {msvar}_dis = Arrays.asList({msvar}_swe.feature().tags()).contains(\"dis1\") "
                            f"? {msvar}_swe.feature(\"dis1\") : {msvar}_swe.create(\"dis1\", \"Distribution\");",
                            f"{indent}{msvar}_dis.set(\"numelem\", {int(sweep_layers)});",
                        ]
                    )
                lines.append(f"{indent}{msvar}.run();")
            elif method == "mapped" and dim == 2:
                lines.extend(
                    [
                        f"{indent}if (!Arrays.asList({msvar}.feature().tags()).contains(\"map1\")) {{ {msvar}.create(\"map1\", \"Map\"); }}",
                        f"{indent}{msvar}.run();",
                    ]
                )
            else:
                lines.extend(
                    [
                        f"{indent}boolean {msvar}_hasEl = false;",
                        f"{indent}for (String mt : {msvar}.feature().tags()) {{",
                        f"{indent}    if (\"el1\".equals(mt) || {java_string(el_type)}.equals({msvar}.feature(mt).getType())) {{",
                        f"{indent}        {msvar}_hasEl = true; break;",
                        f"{indent}    }}",
                        f"{indent}}}",
                        f"{indent}if (!{msvar}_hasEl) {{ {msvar}.create(\"el1\", {java_string(el_type)}); }}",
                        f"{indent}{msvar}.run();",
                    ]
                )
        elif kind == "study_solve":
            stag = str(op.get("study_tag", "std1"))
            stype = str(op.get("study_type", "Stationary"))
            std_var = safe_ident("std", stag, str(idx))
            lines.append(
                f"{indent}Study {std_var} = Arrays.asList(model.study().tags()).contains({java_string(stag)}) "
                f"? model.study({java_string(stag)}) : model.study().create({java_string(stag)});"
            )
            lines.append(f"{indent}{std_var}.label({java_string(stag)});")
            raw_steps = op.get("steps")
            top_sweep = op.get("auxiliary_sweep")
            if not raw_steps:
                jtype = _study_step_type(stype)
                step_var = safe_ident("step", stag, str(idx))
                lines.extend(
                    [
                        f"{indent}String[] {std_var}_tags = {std_var}.feature().tags();",
                        f"{indent}if ({std_var}_tags.length > 1) {{ throw new IllegalStateException(\"Study has multiple steps. Use a new study_tag.\"); }}",
                        f"{indent}StudyFeature {step_var};",
                        f"{indent}if ({std_var}_tags.length == 1) {{",
                        f"{indent}    {step_var} = {std_var}.feature({std_var}_tags[0]);",
                        f"{indent}    if (!{java_string(jtype)}.equals({step_var}.getType()) || !{step_var}.isActive()) {{",
                        f"{indent}        throw new IllegalStateException(\"Existing step type mismatch in study.\");",
                        f"{indent}    }}",
                        f"{indent}}} else {{",
                        f"{indent}    {step_var} = {std_var}.create(\"step1\", {java_string(jtype)});",
                        f"{indent}}}",
                    ]
                )
                for k, v in (op.get("step_params") or {}).items():
                    lines.append(f"{indent}{step_var}.set({java_string(str(k))}, {java_value(v)});")
                if top_sweep is not None:
                    lines.extend(_sweep_lines(step_var, top_sweep, indent=indent))
                elif "useparam" not in (op.get("step_params") or {}):
                    lines.append(f"{indent}try {{ {step_var}.set(\"useparam\", \"off\"); }} catch (Exception ignored) {{}}")
            else:
                desired_tags = [str(s.get("tag") or f"step{i}") for i, s in enumerate(raw_steps, start=1)]
                desired_types = [_study_step_type(str(s["type"])) for s in raw_steps]
                lines.extend(
                    [
                        f"{indent}String[] {std_var}_ex = {std_var}.feature().tags();",
                        f"{indent}String[] {std_var}_wantT = {java_value(desired_tags)};",
                        f"{indent}String[] {std_var}_wantY = {java_value(desired_types)};",
                        f"{indent}boolean {std_var}_mismatch = ({std_var}_ex.length > 0 && {std_var}_ex.length != {std_var}_wantT.length);",
                        f"{indent}if (!{std_var}_mismatch && {std_var}_ex.length == {std_var}_wantT.length) {{",
                        f"{indent}    for (int k = 0; k < {std_var}_ex.length; k++) {{",
                        f"{indent}        if (!{std_var}_ex[k].equals({std_var}_wantT[k]) || !{std_var}_wantY[k].equals({std_var}.feature({std_var}_ex[k]).getType())) {{",
                        f"{indent}            {std_var}_mismatch = true; break;",
                        f"{indent}        }}",
                        f"{indent}    }}",
                        f"{indent}}}",
                        f"{indent}if ({std_var}_mismatch) {{",
                        f"{indent}    for (String et : {std_var}_ex) {{ {std_var}.feature().remove(et); }}",
                        f"{indent}}}",
                    ]
                )
                last_stat = max(
                    (i for i, s in enumerate(raw_steps) if str(s.get("type", stype)) == "Stationary"),
                    default=-1,
                )
                for sidx, spec in enumerate(raw_steps):
                    ftag = str(spec.get("tag") or f"step{sidx + 1}")
                    jtype = _study_step_type(str(spec["type"]))
                    svar = safe_ident("sstep", stag, ftag, str(idx), str(sidx))
                    lines.append(
                        f"{indent}StudyFeature {svar} = Arrays.asList({std_var}.feature().tags()).contains({java_string(ftag)}) "
                        f"? {std_var}.feature({java_string(ftag)}) : {std_var}.create({java_string(ftag)}, {java_string(jtype)});"
                    )
                    for k, v in (spec.get("params") or {}).items():
                        lines.append(f"{indent}{svar}.set({java_string(str(k))}, {java_value(v)});")
                    sw = spec.get("auxiliary_sweep")
                    if sw is None and top_sweep is not None and sidx == last_stat:
                        sw = top_sweep
                    if sw is not None:
                        lines.extend(_sweep_lines(svar, sw, indent=indent))
            lines.append(f"{indent}{std_var}.run();")
    return lines


def _sweep_lines(step_var: str, sweep: dict[str, Any], *, indent: str) -> list[str]:
    values_str = " ".join(f"{float(v):g}" for v in sweep["values"])
    lines = [
        f"{indent}{step_var}.set(\"useparam\", \"on\");",
        f"{indent}{step_var}.set(\"pname\", {java_value([str(sweep['param'])])});",
        f"{indent}{step_var}.set(\"plistarr\", {java_value([values_str])});",
    ]
    if sweep.get("unit"):
        lines.append(f"{indent}{step_var}.set(\"punit\", {java_value([str(sweep['unit'])])});")
    continuation = str(sweep.get("continuation", "last"))
    lines.append(f"{indent}{step_var}.set(\"pcontinuationmode\", {java_string(continuation)});")
    return lines


def _java_helper_methods(*, include_connect: bool = False) -> str:
    connect_block = (
        """
    private static String envOrNull(String key) {
        String v = System.getenv(key);
        return (v != null && !v.trim().isEmpty()) ? v.trim() : null;
    }

    private static void connectClientServer() throws Exception {
        String host = envOrNull("COMSOL_HOST");
        if (host == null) host = "127.0.0.1";
        String portStr = envOrNull("COMSOL_PORT");
        if (portStr == null) {
            String portFile = envOrNull("COMSOL_PORTFILE");
            if (portFile != null) {
                portStr = new String(Files.readAllBytes(Paths.get(portFile)), StandardCharsets.UTF_8).trim();
            }
        }
        if (portStr == null) throw new IllegalStateException("COMSOL_PORT or COMSOL_PORTFILE is required.");
        int port = Integer.parseInt(portStr);
        String user = envOrNull("COMSOL_USER");
        String password = envOrNull("COMSOL_PASSWORD");
        if (user != null && password != null) {
            ModelUtil.connect(host, port, user, password);
        } else {
            ModelUtil.connect(host, port);
        }
    }"""
        if include_connect
        else ""
    )
    return """    private static String jsonEscape(String s) {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder("\\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '\\\\': sb.append("\\\\\\\\"); break;
                case '"': sb.append("\\\\\\""); break;
                case '\\n': sb.append("\\\\n"); break;
                case '\\r': sb.append("\\\\r"); break;
                case '\\t': sb.append("\\\\t"); break;
                default:
                    if (c < 32 || c > 126) {
                        sb.append(String.format(Locale.ROOT, "\\\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        sb.append('"');
        return sb.toString();
    }

    private static String jsonDouble(double v) {
        if (!Double.isFinite(v)) return "0.0";
        return Double.toString(v);
    }

    private static void writeTextFile(String path, String content) throws IOException {
        File f = new File(path);
        if (f.getParentFile() != null) f.getParentFile().mkdirs();
        try (Writer w = new OutputStreamWriter(new FileOutputStream(f), StandardCharsets.UTF_8)) {
            w.write(content);
        }
    }

    private static void writeFloat64Binary(String path, double[] flat) throws IOException {
        File f = new File(path);
        if (f.getParentFile() != null) f.getParentFile().mkdirs();
        ByteBuffer buf = ByteBuffer.allocate(flat.length * 8).order(ByteOrder.LITTLE_ENDIAN);
        for (double v : flat) buf.putDouble(v);
        try (FileOutputStream fos = new FileOutputStream(f)) {
            fos.write(buf.array());
        }
    }
__CONNECT_BLOCK__

    private static List<String> listSolutionDatasetsJson(Model m) {
        List<String> stored = new ArrayList<>();
        for (String stag : m.sol().tags()) {
            try {
                SolverSequence sol = m.sol(stag);
                for (String ftag : sol.feature().tags()) {
                    try {
                        if ("StoreSolution".equals(sol.feature(ftag).getType())) {
                            String target = sol.feature(ftag).getString("sol");
                            if (target != null && !target.trim().isEmpty()) stored.add(target.trim());
                        }
                    } catch (Exception ignored) {}
                }
            } catch (Exception ignored) {}
        }
        List<String> out = new ArrayList<>();
        Set<String> solTags = new HashSet<>(Arrays.asList(m.sol().tags()));
        for (String dtag : m.result().dataset().tags()) {
            try {
                DatasetFeature df = m.result().dataset(dtag);
                if (!"Solution".equals(df.getType())) continue;
                String stag = df.getString("solution");
                if (stag == null || !solTags.contains(stag)) continue;
                SolverSequence sol = m.sol(stag);
                if (sol.isEmpty()) continue;
                String study = sol.study();
                boolean isStored = stored.contains(stag);
                StringBuilder sb = new StringBuilder("{");
                sb.append("\\"dataset_tag\\":").append(jsonEscape(dtag)).append(",");
                sb.append("\\"solution_tag\\":").append(jsonEscape(stag)).append(",");
                sb.append("\\"study_tag\\":").append(jsonEscape(study));
                if (isStored) sb.append(",\\"stored\\":true");
                sb.append("}");
                out.add(sb.toString());
            } catch (Exception ignored) {}
        }
        return out;
    }

    private static String[] resolveDataset(Model m, String requestedDataset, String latestStudy) {
        List<String[]> candidates = new ArrayList<>();
        Set<String> stored = new HashSet<>();
        for (String stag : m.sol().tags()) {
            try {
                SolverSequence sol = m.sol(stag);
                for (String ftag : sol.feature().tags()) {
                    try {
                        if ("StoreSolution".equals(sol.feature(ftag).getType())) {
                            String target = sol.feature(ftag).getString("sol");
                            if (target != null && !target.trim().isEmpty()) stored.add(target.trim());
                        }
                    } catch (Exception ignored) {}
                }
            } catch (Exception ignored) {}
        }
        Set<String> solTags = new HashSet<>(Arrays.asList(m.sol().tags()));
        for (String dtag : m.result().dataset().tags()) {
            try {
                DatasetFeature df = m.result().dataset(dtag);
                if (!"Solution".equals(df.getType())) continue;
                String stag = df.getString("solution");
                if (stag == null || !solTags.contains(stag)) continue;
                SolverSequence sol = m.sol(stag);
                if (sol.isEmpty()) continue;
                String study = sol.study();
                String isStored = stored.contains(stag) ? "1" : "0";
                candidates.add(new String[]{dtag, stag, study, isStored});
            } catch (Exception ignored) {}
        }
        List<String[]> matches = new ArrayList<>();
        if (requestedDataset != null && !requestedDataset.isEmpty()) {
            for (String[] c : candidates) if (c[0].equals(requestedDataset)) matches.add(c);
        } else if (latestStudy != null && !latestStudy.isEmpty()) {
            for (String[] c : candidates) if (c[2].equals(latestStudy)) matches.add(c);
            if (matches.size() > 1) {
                List<String[]> primary = new ArrayList<>();
                for (String[] c : matches) if ("0".equals(c[3])) primary.add(c);
                if (primary.size() == 1) matches = primary;
            }
        } else {
            matches = candidates;
        }
        if (matches.size() != 1) {
            throw new IllegalStateException("Expected one solved dataset, found " + matches.size() + " (available=" + candidates.size() + ").");
        }
        return matches.get(0);
    }""".replace("__CONNECT_BLOCK__", connect_block)


def render_standalone_java(
    class_name: str,
    *,
    model_name: str = "Model",
    dim: int = 3,
    axisymmetric: bool = False,
    component_tag: str = "comp1",
    geom_tag: str = "geom1",
    loaded_from: str | None = None,
    ops: list[dict[str, Any]] | None = None,
    connect_mode: str = "batch",
    output_mph: str | None = None,
    verify_reload: bool = False,
) -> str:
    """Render a clean, standalone compilable COMSOL 6.4 Java class."""
    op_lines = _render_ops_lines(
        ops or [],
        dim=dim,
        component_tag=component_tag,
        geom_tag=geom_tag,
        indent="        ",
        for_batch_runner=False,
    )
    lines: list[str] = [
        "import com.comsol.model.*;",
        "import com.comsol.model.physics.*;",
        "import com.comsol.model.util.*;",
        "import java.nio.charset.StandardCharsets;",
        "import java.nio.file.Files;",
        "import java.nio.file.Paths;",
        "import java.util.Arrays;",
        "",
        f"public class {class_name} {{",
        "    public static void main(String[] args) throws Exception {",
    ]
    if connect_mode == "client-server":
        lines.extend(
            [
                "        String host = System.getenv(\"COMSOL_HOST\");",
                "        if (host == null || host.trim().isEmpty()) host = \"127.0.0.1\";",
                "        String portStr = System.getenv(\"COMSOL_PORT\");",
                "        if ((portStr == null || portStr.trim().isEmpty()) && System.getenv(\"COMSOL_PORTFILE\") != null) {",
                "            portStr = new String(Files.readAllBytes(Paths.get(System.getenv(\"COMSOL_PORTFILE\"))), StandardCharsets.UTF_8).trim();",
                "        }",
                "        int port = Integer.parseInt(portStr.trim());",
                "        String user = System.getenv(\"COMSOL_USER\");",
                "        String password = System.getenv(\"COMSOL_PASSWORD\");",
                "        if (user != null && !user.isEmpty() && password != null && !password.isEmpty()) {",
                "            ModelUtil.connect(host, port, user, password);",
                "        } else {",
                "            ModelUtil.connect(host, port);",
                "        }",
                "        try {",
                "            run();",
                "        } finally {",
                "            try { ModelUtil.disconnect(); } catch (Exception ignored) {}",
                "        }",
                "        System.exit(0);",
            ]
        )
    else:
        lines.append("        run();")
    lines.extend(["    }", "", "    public static Model run() throws Exception {"])
    if loaded_from:
        lines.extend(
            [
                f"        Model model = ModelUtil.load({java_string(model_name)}, {java_string(loaded_from)});",
                f"        ModelNode comp = model.component({java_string(component_tag)});",
            ]
        )
    else:
        lines.extend(
            [
                f"        Model model = ModelUtil.create({java_string(model_name)});",
                f"        ModelNode comp = model.component().create({java_string(component_tag)}, true);",
                f"        comp.geom().create({java_string(geom_tag)}, {dim});",
            ]
        )
        if axisymmetric and dim in (1, 2):
            lines.append(f"        comp.geom({java_string(geom_tag)}).axisymmetric(true);")
    lines.extend(op_lines)
    if output_mph:
        lines.append(f"        model.save({java_string(output_mph)});")
        if verify_reload:
            lines.extend(
                [
                    f"        ModelUtil.remove({java_string(model_name)});",
                    f"        Model verified = ModelUtil.load({java_string(model_name + '_Verify')}, {java_string(output_mph)});",
                    "        return verified;",
                ]
            )
            lines.extend(["    }", "}"])
            return "\n".join(lines) + "\n"
    lines.extend(["        return model;", "    }", "}"])
    return "\n".join(lines) + "\n"


def render_batch_job_java(
    class_name: str,
    *,
    mode: str,
    model_name: str = "Model",
    dim: int = 3,
    axisymmetric: bool = False,
    component_tag: str = "comp1",
    geom_tag: str = "geom1",
    loaded_from: str | None = None,
    ops: list[dict[str, Any]] | None = None,
    manifest_path: str = "manifest.json",
    output_mph: str | None = None,
    verify_reload: bool = True,
    connect_mode: str = "batch",
    inspect_range: tuple[int, int] | None = None,
    eval_spec: dict[str, Any] | None = None,
    integrate_spec: dict[str, Any] | None = None,
    batch_post_spec: dict[str, Any] | None = None,
) -> str:
    """Render a self-reporting COMSOL 6.4 Java batch/client job emitting JSON manifest + sentinel."""
    if mode not in {
        "inspect_geom",
        "apply_and_save",
        "solve",
        "evaluate_field",
        "integrate_field",
        "batch_postprocess",
        "connect_probe",
    }:
        raise ValueError(f"Unsupported Java batch job mode {mode!r}.")

    body: list[str] = []
    if connect_mode == "client-server":
        body.append("            connectClientServer();")
        if mode != "connect_probe" or loaded_from or ops:
            body.append(f"            try {{ ModelUtil.remove({java_string(model_name)}); }} catch (Exception ignored) {{}}")

    if mode == "connect_probe" and not loaded_from and not ops:
        body.extend(
            [
                "            String ver = ModelUtil.getComsolVersion();",
                "            StringBuilder sb = new StringBuilder();",
                "            sb.append(\"{\");",
                f"            sb.append(\"\\\"ok\\\":true,\\\"sentinel\\\":\\\"{BATCH_OK_SENTINEL}\\\",\");",
                "            sb.append(\"\\\"comsol_version\\\":\").append(jsonEscape(ver));",
                "            sb.append(\"}\\n\");",
                f"            writeTextFile({java_string(manifest_path)}, sb.toString());",
                f"            System.out.println({java_string(BATCH_OK_SENTINEL)});",
            ]
        )
    else:
        if loaded_from:
            body.extend(
                [
                    f"            Model model = ModelUtil.load({java_string(model_name)}, {java_string(loaded_from)});",
                    f"            String compTag = {java_string(component_tag)};",
                    "            if (!Arrays.asList(model.component().tags()).contains(compTag) && model.component().tags().length > 0) {",
                    "                compTag = model.component().tags()[0];",
                    "            }",
                    "            ModelNode comp = model.component(compTag);",
                ]
            )
        else:
            body.extend(
                [
                    f"            Model model = ModelUtil.create({java_string(model_name)});",
                    f"            ModelNode comp = model.component().create({java_string(component_tag)}, true);",
                    f"            comp.geom().create({java_string(geom_tag)}, {dim});",
                ]
            )
            if axisymmetric and dim in (1, 2):
                body.append(f"            comp.geom({java_string(geom_tag)}).axisymmetric(true);")

        body.extend(
            _render_ops_lines(
                ops or [],
                dim=dim,
                component_tag=component_tag,
                geom_tag=geom_tag,
                indent="            ",
                for_batch_runner=True,
            )
        )

        if mode == "inspect_geom":
            start_b = int(inspect_range[0]) if inspect_range else 0
            stop_b = int(inspect_range[1]) if inspect_range else -1
            body.extend(
                [
                    f"            GeomSequence geom = comp.geom({java_string(geom_tag)});",
                    "            geom.run(\"fin\");",
                    "            int nDom = geom.getNDomains();",
                    "            int nBnd = geom.getNBoundaries();",
                    "            int nEdg = geom.getNEdges();",
                    "            int nVtx = geom.getNVertices();",
                    "            double[] gbbox = geom.getBoundingBox();",
                    "            List<String> domJson = new ArrayList<>();",
                    f"            if (nDom > 0 && nDom <= 64 && {dim} >= 1 && {dim} <= 3) {{",
                    "                GeomMeasureFinal mfd = geom.measureFinal();",
                    f"                mfd.selection().geom({java_string(geom_tag)}, {dim});",
                    "                for (int d = 1; d <= nDom; d++) {",
                    "                    mfd.selection().set(new int[]{d});",
                    "                    double[] db = mfd.getBoundingBox();",
                    "                    double meas = mfd.getVolume();",
                    "                    StringBuilder dbJson = new StringBuilder(\"[\");",
                    "                    for (int k = 0; k < db.length; k++) { if (k > 0) dbJson.append(\",\"); dbJson.append(jsonDouble(db[k])); }",
                    "                    dbJson.append(\"]\");",
                    "                    domJson.add(\"{\\\"id\\\":\" + d + \",\\\"bbox\\\":\" + dbJson + \",\\\"measure\\\":\" + jsonDouble(meas) + \"}\");",
                    "                }",
                    "            }",
                    f"            int startB = {start_b};",
                    f"            int stopB = {stop_b} < 0 ? (nBnd <= 64 ? nBnd : 0) : Math.min(nBnd, {stop_b});",
                    "            List<String> bndJson = new ArrayList<>();",
                    f"            int bdim = {dim} - 1;",
                    "            if (stopB > startB && nBnd > 0) {",
                    "                GeomMeasureFinal mfb = geom.measureFinal();",
                    f"                mfb.selection().geom({java_string(geom_tag)}, bdim);",
                    "                for (int b = startB + 1; b <= stopB; b++) {",
                    "                    mfb.selection().set(new int[]{b});",
                    "                    double[] bb = mfb.getBoundingBox();",
                    "                    double meas = (bdim == 0) ? 0.0 : mfb.getVolume();",
                    "                    StringBuilder bbJson = new StringBuilder(\"[\");",
                    "                    for (int k = 0; k < bb.length; k++) { if (k > 0) bbJson.append(\",\"); bbJson.append(jsonDouble(bb[k])); }",
                    "                    bbJson.append(\"]\");",
                    "                    bndJson.add(\"{\\\"id\\\":\" + b + \",\\\"bbox\\\":\" + bbJson + \",\\\"measure\\\":\" + jsonDouble(meas) + \"}\");",
                    "                }",
                    "            }",
                    "            List<String> selEntries = new ArrayList<>();",
                    "            for (String stag : comp.selection().tags()) {",
                    "                int[] chosen = new int[0];",
                    f"                for (int d = {dim}; d >= 0; d--) {{",
                    "                    try {",
                    "                        int[] cand = comp.selection(stag).entities(d);",
                    "                        if (cand != null && cand.length > 0) { chosen = cand; break; }",
                    "                    } catch (Exception ignored) {}",
                    "                }",
                    "                StringBuilder sbE = new StringBuilder(\"[\");",
                    "                for (int k = 0; k < chosen.length; k++) { if (k > 0) sbE.append(\",\"); sbE.append(chosen[k]); }",
                    "                sbE.append(\"]\");",
                    "                selEntries.add(jsonEscape(stag) + \":\" + sbE);",
                    "            }",
                    "            StringBuilder gbJson = new StringBuilder(\"[\");",
                    "            for (int k = 0; k < gbbox.length; k++) { if (k > 0) gbJson.append(\",\"); gbJson.append(jsonDouble(gbbox[k])); }",
                    "            gbJson.append(\"]\");",
                    "            StringBuilder sb = new StringBuilder();",
                    "            sb.append(\"{\");",
                    f"            sb.append(\"\\\"ok\\\":true,\\\"sentinel\\\":\\\"{BATCH_OK_SENTINEL}\\\",\");",
                    "            sb.append(\"\\\"comsol_version\\\":\").append(jsonEscape(ModelUtil.getComsolVersion())).append(\",\");",
                    "            sb.append(\"\\\"entities\\\":{\\\"domains\\\":\").append(nDom).append(\",\\\"boundaries\\\":\").append(nBnd).append(\",\\\"edges\\\":\").append(nEdg).append(\",\\\"vertices\\\":\").append(nVtx).append(\"},\");",
                    "            sb.append(\"\\\"bounding_box\\\":\").append(gbJson).append(\",\");",
                    "            sb.append(\"\\\"domains\\\":[\").append(String.join(\",\", domJson)).append(\"],\");",
                    "            sb.append(\"\\\"boundaries\\\":[\").append(String.join(\",\", bndJson)).append(\"],\");",
                    "            sb.append(\"\\\"selections\\\":{\").append(String.join(\",\", selEntries)).append(\"}\");",
                    "            sb.append(\"}\\n\");",
                    f"            writeTextFile({java_string(manifest_path)}, sb.toString());",
                    f"            System.out.println({java_string(BATCH_OK_SENTINEL)});",
                ]
            )
        elif mode in {"apply_and_save", "solve", "connect_probe"}:
            if not output_mph:
                raise ValueError(f"output_mph is required for mode {mode!r}.")
            body.append(f"            model.save({java_string(output_mph)});")
            target_model_var = "model"
            if verify_reload:
                body.extend(
                    [
                        f"            ModelUtil.remove({java_string(model_name)});",
                        f"            Model verified = ModelUtil.load({java_string(model_name + '_Verify')}, {java_string(output_mph)});",
                    ]
                )
                target_model_var = "verified"
            body.extend(
                [
                    f"            ModelNode vcomp = {target_model_var}.component().tags().length > 0 ? {target_model_var}.component({target_model_var}.component().tags()[0]) : null;",
                    f"            int paramCount = {target_model_var}.param().varnames().length;",
                    "            int matCount = vcomp != null ? vcomp.material().tags().length : 0;",
                    "            int physCount = vcomp != null ? vcomp.physics().tags().length : 0;",
                    "            int mpCount = vcomp != null ? vcomp.multiphysics().tags().length : 0;",
                    "            int meshElems = 0;",
                    "            if (vcomp != null && vcomp.mesh().tags().length > 0) {",
                    "                try { meshElems = vcomp.mesh(vcomp.mesh().tags()[0]).getNumElem(); } catch (Exception ignored) {}",
                    "            }",
                    f"            List<String> datasets = listSolutionDatasetsJson({target_model_var});",
                    "            boolean hasSol = !datasets.isEmpty();",
                    "            StringBuilder sb = new StringBuilder();",
                    "            sb.append(\"{\");",
                    f"            sb.append(\"\\\"ok\\\":true,\\\"sentinel\\\":\\\"{BATCH_OK_SENTINEL}\\\",\");",
                    "            sb.append(\"\\\"comsol_version\\\":\").append(jsonEscape(ModelUtil.getComsolVersion())).append(\",\");",
                    f"            sb.append(\"\\\"output_mph\\\":\").append(jsonEscape({java_string(output_mph)})).append(\",\");",
                    f"            sb.append(\"\\\"reload_verified\\\":{'true' if verify_reload else 'false'},\");",
                    "            sb.append(\"\\\"param_count\\\":\").append(paramCount).append(\",\");",
                    "            sb.append(\"\\\"material_count\\\":\").append(matCount).append(\",\");",
                    "            sb.append(\"\\\"physics_count\\\":\").append(physCount).append(\",\");",
                    "            sb.append(\"\\\"multiphysics_count\\\":\").append(mpCount).append(\",\");",
                    "            sb.append(\"\\\"mesh_elements\\\":\").append(meshElems).append(\",\");",
                    "            sb.append(\"\\\"solved\\\":\").append(hasSol ? \"true\" : \"false\").append(\",\");",
                    "            sb.append(\"\\\"solution_datasets\\\":[\").append(String.join(\",\", datasets)).append(\"]\");",
                    "            sb.append(\"}\\n\");",
                    f"            writeTextFile({java_string(manifest_path)}, sb.toString());",
                    f"            System.out.println({java_string(BATCH_OK_SENTINEL)});",
                ]
            )
        elif mode == "evaluate_field":
            spec = eval_spec or {}
            expr = str(spec["expr"])
            unit = spec.get("unit")
            dataset_tag = str(spec.get("dataset_tag") or "")
            latest_study = str(spec.get("latest_study") or "")
            sol_idx = spec.get("solution_index")
            coords_bin = str(spec["coords_bin"])
            values_bin = str(spec["values_bin"])
            axes = list("xyz"[:dim])
            expr_list = [expr, *axes]
            unit_list = [str(unit), *(["m"] * dim)] if unit else None
            body.extend(
                [
                    f"            String[] ds = resolveDataset(model, {java_string(dataset_tag)}, {java_string(latest_study)});",
                    "            String dsetTag = ds[0]; String solTag = ds[1]; String studyTag = ds[2];",
                    "            SolutionInfo sinfo = model.sol(solTag).getSolutioninfo();",
                    "            if (sinfo.getOuterSolnum().length > 1) {",
                    "                throw new IllegalStateException(\"Multiple outer solutions detected. Select a single sweep case or solve independently.\");",
                    "            }",
                    "            int[] availSolnums = sinfo.getSolnum(1, true);",
                    "            int totalFrames = availSolnums.length > 0 ? availSolnums.length : 1;",
                    f"            int reqIdx = {int(sol_idx) if sol_idx is not None else 0};",
                    "            if (reqIdx > totalFrames) {",
                    "                throw new IllegalStateException(\"solution_index \" + reqIdx + \" is out of range (1..\" + totalFrames + \").\");",
                    "            }",
                    "            NumericalFeature ev = model.result().numerical().create(\"_mcp_eval\", \"Eval\");",
                    "            ev.set(\"data\", dsetTag);",
                    f"            ev.set(\"expr\", {java_value(expr_list)});",
                ]
            )
            if unit_list is not None:
                body.append(f"            ev.set(\"unit\", {java_value(unit_list)});")
            body.extend(
                [
                    "            double[][][] realData = ev.getData();",
                    "            boolean isComplex = ev.isComplex();",
                    "            if (isComplex) {",
                    "                double[][][] imagData = ev.getImagData();",
                    "                for (double[] frameRow : imagData[0]) {",
                    "                    for (double iv : frameRow) {",
                    "                        if (iv != 0.0) {",
                    f"                            throw new IllegalStateException({java_string(expr)} + \" is complex. Select abs(), real() or imag() explicitly.\");",
                    "                        }",
                    "                    }",
                    "                }",
                    "            }",
                    "            int numAllFrames = realData[0].length;",
                    "            int nNodes = numAllFrames > 0 ? realData[0][0].length : 0;",
                    "            int startF = (reqIdx > 0) ? (reqIdx - 1) : 0;",
                    "            int endF = (reqIdx > 0) ? reqIdx : numAllFrames;",
                    "            int outFrames = endF - startF;",
                    "            double[] flatVals = new double[outFrames * nNodes];",
                    "            for (int f = 0; f < outFrames; f++) {",
                    "                System.arraycopy(realData[0][startF + f], 0, flatVals, f * nNodes, nNodes);",
                    "            }",
                    f"            int nAxes = {dim};",
                    "            double[] flatCoords = new double[nNodes * nAxes];",
                    "            int coordFrame = Math.max(0, endF - 1);",
                    "            for (int a = 0; a < nAxes; a++) {",
                    "                double[] col = realData[1 + a][Math.min(coordFrame, realData[1 + a].length - 1)];",
                    "                for (int n = 0; n < nNodes; n++) flatCoords[n * nAxes + a] = col[n];",
                    "            }",
                    f"            writeFloat64Binary({java_string(values_bin)}, flatVals);",
                    f"            writeFloat64Binary({java_string(coords_bin)}, flatCoords);",
                    "            int outSolIdx = (reqIdx > 0) ? reqIdx : numAllFrames;",
                    "            StringBuilder sb = new StringBuilder();",
                    "            sb.append(\"{\");",
                    f"            sb.append(\"\\\"ok\\\":true,\\\"sentinel\\\":\\\"{BATCH_OK_SENTINEL}\\\",\");",
                    "            sb.append(\"\\\"dataset_tag\\\":\").append(jsonEscape(dsetTag)).append(\",\");",
                    "            sb.append(\"\\\"solution_tag\\\":\").append(jsonEscape(solTag)).append(\",\");",
                    "            sb.append(\"\\\"study_tag\\\":\").append(jsonEscape(studyTag)).append(\",\");",
                    "            sb.append(\"\\\"solution_index\\\":\").append(outSolIdx).append(\",\");",
                    "            sb.append(\"\\\"frames\\\":\").append(outFrames).append(\",\");",
                    "            sb.append(\"\\\"nodes\\\":\").append(nNodes).append(\",\");",
                    "            sb.append(\"\\\"dim\\\":\").append(nAxes);",
                    "            sb.append(\"}\\n\");",
                    f"            writeTextFile({java_string(manifest_path)}, sb.toString());",
                    f"            System.out.println({java_string(BATCH_OK_SENTINEL)});",
                ]
            )
        elif mode == "integrate_field":
            spec = integrate_spec or {}
            expr = str(spec["expr"])
            num_type = str(spec["num_type"])
            unit = spec.get("unit")
            dataset_tag = str(spec.get("dataset_tag") or "")
            latest_study = str(spec.get("latest_study") or "")
            sol_idx = spec.get("solution_index")
            sel_mode = spec.get("selection_mode", "all")
            sel_name = spec.get("selection_name")
            sel_ents = spec.get("entities")
            op = str(spec.get("operation", "integral"))
            body.extend(
                [
                    f"            String[] ds = resolveDataset(model, {java_string(dataset_tag)}, {java_string(latest_study)});",
                    "            String dsetTag = ds[0]; String solTag = ds[1]; String studyTag = ds[2];",
                    f"            int reqIdx = {int(sol_idx) if sol_idx is not None else 0};",
                    "            if (reqIdx > 0) {",
                    "                int[] solnums = model.sol(solTag).getSolutioninfo().getSolnum(1, true);",
                    "                if (solnums.length > 0 && reqIdx > solnums.length) {",
                    "                    throw new IllegalStateException(\"solution_index \" + reqIdx + \" is out of range (1..\" + solnums.length + \").\");",
                    "                }",
                    "            }",
                    f"            NumericalFeature nf = model.result().numerical().create(\"_mcp_num\", {java_string(num_type)});",
                    "            nf.set(\"data\", dsetTag);",
                    "            if (reqIdx > 0) {",
                    "                try { nf.set(\"innerinput\", \"manual\"); nf.set(\"solnum\", new int[]{reqIdx}); } catch (Exception ignored) {}",
                    "            }",
                ]
            )
            if op != "global":
                body.extend(_selection_lines("nf", sel_mode, sel_name, sel_ents, indent="            "))
            body.append(f"            nf.set(\"expr\", new String[]{{{java_string(expr)}}});")
            if unit:
                body.append(f"            nf.set(\"unit\", new String[]{{{java_string(str(unit))}}});")
            body.extend(
                [
                    "            double[][] rawReal = nf.getReal();",
                    "            List<String> valJson = new ArrayList<>();",
                    "            for (double[] row : rawReal) {",
                    "                for (double v : row) valJson.add(jsonDouble(v));",
                    "            }",
                    "            if (valJson.isEmpty()) throw new IllegalStateException(\"Numerical evaluation returned no values.\");",
                    "            int outSolIdx = (reqIdx > 0) ? reqIdx : valJson.size();",
                    "            StringBuilder sb = new StringBuilder();",
                    "            sb.append(\"{\");",
                    f"            sb.append(\"\\\"ok\\\":true,\\\"sentinel\\\":\\\"{BATCH_OK_SENTINEL}\\\",\");",
                    "            sb.append(\"\\\"dataset_tag\\\":\").append(jsonEscape(dsetTag)).append(\",\");",
                    "            sb.append(\"\\\"solution_tag\\\":\").append(jsonEscape(solTag)).append(\",\");",
                    "            sb.append(\"\\\"study_tag\\\":\").append(jsonEscape(studyTag)).append(\",\");",
                    "            sb.append(\"\\\"solution_index\\\":\").append(outSolIdx).append(\",\");",
                    "            sb.append(\"\\\"values\\\":[\").append(String.join(\",\", valJson)).append(\"]\");",
                    "            sb.append(\"}\\n\");",
                    f"            writeTextFile({java_string(manifest_path)}, sb.toString());",
                    f"            System.out.println({java_string(BATCH_OK_SENTINEL)});",
                ]
            )
        elif mode == "batch_postprocess":
            spec = batch_post_spec or {}
            latest_study = str(spec.get("latest_study") or "")
            evals = list(spec.get("evaluations") or [])
            integs = list(spec.get("integrations") or [])
            body.extend(
                [
                    "            List<String> evalResultsJson = new ArrayList<>();",
                    "            List<String> integResultsJson = new ArrayList<>();",
                ]
            )
            for ev_idx, ev_item in enumerate(evals):
                ev_key = str(ev_item.get("key") or f"eval_{ev_idx}")
                ev_expr = str(ev_item["expr"])
                ev_unit = ev_item.get("unit")
                ev_dset = str(ev_item.get("dataset_tag") or "")
                ev_sol_idx = ev_item.get("solution_index")
                ev_coords_bin = str(ev_item["coords_bin"])
                ev_values_bin = str(ev_item["values_bin"])
                ev_ftag = f"_mcp_eval_{ev_idx}"
                axes = list("xyz"[:dim])
                expr_list = [ev_expr, *axes]
                unit_list = [str(ev_unit), *(["m"] * dim)] if ev_unit else None
                body.extend(
                    [
                        "            {",
                        f"                String[] ds = resolveDataset(model, {java_string(ev_dset)}, {java_string(latest_study)});",
                        "                String dsetTag = ds[0]; String solTag = ds[1]; String studyTag = ds[2];",
                        "                SolutionInfo sinfo = model.sol(solTag).getSolutioninfo();",
                        "                if (sinfo.getOuterSolnum().length > 1) {",
                        "                    throw new IllegalStateException(\"Multiple outer solutions detected. Select a single sweep case or solve independently.\");",
                        "                }",
                        "                int[] availSolnums = sinfo.getSolnum(1, true);",
                        "                int totalFrames = availSolnums.length > 0 ? availSolnums.length : 1;",
                        f"                int reqIdx = {int(ev_sol_idx) if ev_sol_idx is not None else 0};",
                        "                if (reqIdx > totalFrames) {",
                        "                    throw new IllegalStateException(\"solution_index \" + reqIdx + \" is out of range (1..\" + totalFrames + \").\");",
                        "                }",
                        f"                NumericalFeature ev = model.result().numerical().create({java_string(ev_ftag)}, \"Eval\");",
                        "                try {",
                        "                    ev.set(\"data\", dsetTag);",
                        f"                    ev.set(\"expr\", {java_value(expr_list)});",
                    ]
                )
                if unit_list is not None:
                    body.append(f"                    ev.set(\"unit\", {java_value(unit_list)});")
                body.extend(
                    [
                        "                    double[][][] realData = ev.getData();",
                        "                    if (ev.isComplex()) {",
                        "                        double[][][] imagData = ev.getImagData();",
                        "                        for (double[] frameRow : imagData[0]) {",
                        "                            for (double iv : frameRow) {",
                        "                                if (iv != 0.0) {",
                        f"                                    throw new IllegalStateException({java_string(ev_expr)} + \" is complex. Select abs(), real() or imag() explicitly.\");",
                        "                                }",
                        "                            }",
                        "                        }",
                        "                    }",
                        "                    int numAllFrames = realData[0].length;",
                        "                    int nNodes = numAllFrames > 0 ? realData[0][0].length : 0;",
                        "                    int startF = (reqIdx > 0) ? (reqIdx - 1) : 0;",
                        "                    int endF = (reqIdx > 0) ? reqIdx : numAllFrames;",
                        "                    int outFrames = endF - startF;",
                        "                    double[] flatVals = new double[outFrames * nNodes];",
                        "                    for (int f = 0; f < outFrames; f++) {",
                        "                        System.arraycopy(realData[0][startF + f], 0, flatVals, f * nNodes, nNodes);",
                        "                    }",
                        f"                    int nAxes = {dim};",
                        "                    double[] flatCoords = new double[nNodes * nAxes];",
                        "                    int coordFrame = Math.max(0, endF - 1);",
                        "                    for (int a = 0; a < nAxes; a++) {",
                        "                        double[] col = realData[1 + a][Math.min(coordFrame, realData[1 + a].length - 1)];",
                        "                        for (int n = 0; n < nNodes; n++) flatCoords[n * nAxes + a] = col[n];",
                        "                    }",
                        f"                    writeFloat64Binary({java_string(ev_values_bin)}, flatVals);",
                        f"                    writeFloat64Binary({java_string(ev_coords_bin)}, flatCoords);",
                        "                    int outSolIdx = (reqIdx > 0) ? reqIdx : numAllFrames;",
                        "                    StringBuilder esb = new StringBuilder(\"{\");",
                        f"                    esb.append(\"\\\"key\\\":\").append(jsonEscape({java_string(ev_key)})).append(\",\");",
                        "                    esb.append(\"\\\"dataset_tag\\\":\").append(jsonEscape(dsetTag)).append(\",\");",
                        "                    esb.append(\"\\\"solution_tag\\\":\").append(jsonEscape(solTag)).append(\",\");",
                        "                    esb.append(\"\\\"study_tag\\\":\").append(jsonEscape(studyTag)).append(\",\");",
                        "                    esb.append(\"\\\"solution_index\\\":\").append(outSolIdx).append(\",\");",
                        "                    esb.append(\"\\\"frames\\\":\").append(outFrames).append(\",\");",
                        "                    esb.append(\"\\\"nodes\\\":\").append(nNodes).append(\",\");",
                        "                    esb.append(\"\\\"dim\\\":\").append(nAxes).append(\"}\");",
                        "                    evalResultsJson.add(esb.toString());",
                        "                } finally {",
                        f"                    try {{ model.result().numerical().remove({java_string(ev_ftag)}); }} catch (Exception ignored) {{}}",
                        "                }",
                        "            }",
                    ]
                )
            for int_idx, int_item in enumerate(integs):
                int_key = str(int_item.get("key") or f"integ_{int_idx}")
                int_expr = str(int_item["expr"])
                int_op = str(int_item.get("operation", "integral"))
                int_num_type = str(int_item["num_type"])
                int_unit = int_item.get("unit")
                int_dset = str(int_item.get("dataset_tag") or "")
                int_sol_idx = int_item.get("solution_index")
                sel_mode = int_item.get("selection_mode", "all")
                sel_name = int_item.get("selection_name")
                sel_ents = int_item.get("entities")
                int_ftag = f"_mcp_num_{int_idx}"
                body.extend(
                    [
                        "            {",
                        f"                String[] ds = resolveDataset(model, {java_string(int_dset)}, {java_string(latest_study)});",
                        "                String dsetTag = ds[0]; String solTag = ds[1]; String studyTag = ds[2];",
                        f"                int reqIdx = {int(int_sol_idx) if int_sol_idx is not None else 0};",
                        "                if (reqIdx > 0) {",
                        "                    int[] solnums = model.sol(solTag).getSolutioninfo().getSolnum(1, true);",
                        "                    if (solnums.length > 0 && reqIdx > solnums.length) {",
                        "                        throw new IllegalStateException(\"solution_index \" + reqIdx + \" is out of range (1..\" + solnums.length + \").\");",
                        "                    }",
                        "                }",
                        f"                NumericalFeature nf = model.result().numerical().create({java_string(int_ftag)}, {java_string(int_num_type)});",
                        "                try {",
                        "                    nf.set(\"data\", dsetTag);",
                        "                    if (reqIdx > 0) {",
                        "                        try { nf.set(\"innerinput\", \"manual\"); nf.set(\"solnum\", new int[]{reqIdx}); } catch (Exception ignored) {}",
                        "                    }",
                    ]
                )
                if int_op != "global":
                    body.extend(_selection_lines("nf", sel_mode, sel_name, sel_ents, indent="                    "))
                body.append(f"                    nf.set(\"expr\", new String[]{{{java_string(int_expr)}}});")
                if int_unit:
                    body.append(f"                    nf.set(\"unit\", new String[]{{{java_string(str(int_unit))}}});")
                body.extend(
                    [
                        "                    double[][] rawReal = nf.getReal();",
                        "                    List<String> valJson = new ArrayList<>();",
                        "                    for (double[] row : rawReal) {",
                        "                        for (double v : row) valJson.add(jsonDouble(v));",
                        "                    }",
                        "                    if (valJson.isEmpty()) throw new IllegalStateException(\"Numerical evaluation returned no values.\");",
                        "                    int outSolIdx = (reqIdx > 0) ? reqIdx : valJson.size();",
                        "                    StringBuilder isb = new StringBuilder(\"{\");",
                        f"                    isb.append(\"\\\"key\\\":\").append(jsonEscape({java_string(int_key)})).append(\",\");",
                        "                    isb.append(\"\\\"dataset_tag\\\":\").append(jsonEscape(dsetTag)).append(\",\");",
                        "                    isb.append(\"\\\"solution_tag\\\":\").append(jsonEscape(solTag)).append(\",\");",
                        "                    isb.append(\"\\\"study_tag\\\":\").append(jsonEscape(studyTag)).append(\",\");",
                        "                    isb.append(\"\\\"solution_index\\\":\").append(outSolIdx).append(\",\");",
                        "                    isb.append(\"\\\"values\\\":[\").append(String.join(\",\", valJson)).append(\"]}\");",
                        "                    integResultsJson.add(isb.toString());",
                        "                } finally {",
                        f"                    try {{ model.result().numerical().remove({java_string(int_ftag)}); }} catch (Exception ignored) {{}}",
                        "                }",
                        "            }",
                    ]
                )
            body.extend(
                [
                    "            StringBuilder sb = new StringBuilder();",
                    "            sb.append(\"{\");",
                    f"            sb.append(\"\\\"ok\\\":true,\\\"sentinel\\\":\\\"{BATCH_OK_SENTINEL}\\\",\");",
                    "            sb.append(\"\\\"evaluations\\\":[\").append(String.join(\",\", evalResultsJson)).append(\"],\");",
                    "            sb.append(\"\\\"integrations\\\":[\").append(String.join(\",\", integResultsJson)).append(\"]\");",
                    "            sb.append(\"}\\n\");",
                    f"            writeTextFile({java_string(manifest_path)}, sb.toString());",
                    f"            System.out.println({java_string(BATCH_OK_SENTINEL)});",
                ]
            )

    if connect_mode == "client-server":
        try_block = [
            "        int exitCode = 0;",
            "        try {",
            *body,
            "        } catch (Throwable t) {",
            "            exitCode = 1;",
            "            String msg = t.getClass().getName() + \": \" + String.valueOf(t.getMessage());",
            f"            try {{ writeTextFile({java_string(manifest_path)}, \"{{\\\"ok\\\":false,\\\"error\\\":\" + jsonEscape(msg) + \"}}\\n\"); }} catch (Exception ignored) {{}}",
            "            t.printStackTrace();",
            "        } finally {",
            "            try { ModelUtil.disconnect(); } catch (Exception ignored) {}",
            "        }",
            "        System.exit(exitCode);",
        ]
    else:
        try_block = [
            "        try {",
            *body,
            "        } catch (Throwable t) {",
            "            String msg = t.getClass().getName() + \": \" + String.valueOf(t.getMessage());",
            f"            try {{ writeTextFile({java_string(manifest_path)}, \"{{\\\"ok\\\":false,\\\"error\\\":\" + jsonEscape(msg) + \"}}\\n\"); }} catch (Exception ignored) {{}}",
            "            t.printStackTrace();",
            "            if (t instanceof Exception) throw (Exception) t;",
            "            throw new RuntimeException(t);",
            "        }",
        ]

    lines: list[str] = [
        "import com.comsol.model.*;",
        "import com.comsol.model.physics.*;",
        "import com.comsol.model.util.*;",
        "import java.io.*;",
        "import java.nio.ByteBuffer;",
        "import java.nio.ByteOrder;",
        "import java.nio.charset.StandardCharsets;",
        "import java.nio.file.Files;",
        "import java.nio.file.Paths;",
        "import java.util.*;",
        "",
        f"public class {class_name} {{",
        "    public static void main(String[] args) throws Exception {",
        *try_block,
        "    }",
        "",
        _java_helper_methods(include_connect=(connect_mode == "client-server")),
        "}",
    ]
    return "\n".join(lines) + "\n"
