"""Zero-license offline `.mph` archive inspector (ZIP/XML metadata and model discovery)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from comsol_mcp.checksum import file_sha256
from comsol_mcp.models import err_response, ok_response
from comsol_mcp.security import validate_file_path

_MAX_XML_BYTES = 64 * 1024 * 1024
_PARAM_RE = re.compile(
    r"""<param[^>]*\bname=["']([A-Za-z_][A-Za-z0-9_]*)["']""",
    re.IGNORECASE,
)
_PHYSICS_RE = re.compile(
    r"""<(?:physics|interface)[^>]*\b(?:tag|id)=["']([A-Za-z_][A-Za-z0-9_]*)["'][^>]*\b(?:type|name)=["']([A-Za-z0-9_]+)["']""",
    re.IGNORECASE,
)
_STUDY_RE = re.compile(
    r"""<study[^>]*\b(?:tag|id)=["']([A-Za-z_][A-Za-z0-9_]*)["']""",
    re.IGNORECASE,
)
_MESH_RE = re.compile(
    r"""<mesh[^>]*\b(?:tag|id)=["']([A-Za-z_][A-Za-z0-9_]*)["']""",
    re.IGNORECASE,
)
_MOCK_PARAM_RE = re.compile(r"""^\s*#\s*param\s+([A-Za-z_][A-Za-z0-9_]*)\s*=""", re.MULTILINE)

_UI_NOISE_EXACT = {
    "showPhysicsSymbols",
    "derivedInformationMessage",
    "pairContrib",
    "toBeCreatedElement",
    "toBeReferencedElectricalCircuitTag",
    "circuitConnectionStatus",
}
_UI_NOISE_PREFIXES = ("hiddenButton", "btn", "constraint")
_UI_MATERIAL_NOISE = {
    "sys",
    "family",
    "specular",
    "customspecular",
    "diffuse",
    "customdiffuse",
    "ambient",
    "customambient",
    "noise",
    "noisefreq",
    "colornoisefrequency",
    "noisecolor",
    "noisecolorblend",
    "lighting",
    "fresnel",
    "roughness",
    "diffusewrap",
}
_DEFAULT_PASSIVE_FEATURE_OPS = {
    "FreeSpace",
    "ZeroCharge",
    "ChargeConservation",
    "ChargeConservationSolid",
    "DebyeDispersion",
    "Solid",
    "ThermalInsulation",
    "Insulation",
    "ZeroFlux",
    "ZeroFluxBoundary",
    "Symmetry",
    "SoundHard",
    "Free",
    "Wall",
    "init",
}
_EXCITATION_OP_HINTS = (
    "potential",
    "ground",
    "terminal",
    "port",
    "temperature",
    "heat",
    "flux",
    "source",
    "load",
    "pressure",
    "inlet",
    "outlet",
    "velocity",
    "current",
    "voltage",
    "electrode",
    "scattering",
    "concentration",
    "reaction",
    "prescribed",
    "fixed",
    "force",
    "charge",
)


def _read_zip_text(zf: zipfile.ZipFile, member: str, max_bytes: int = _MAX_XML_BYTES) -> tuple[str, bool]:
    with zf.open(member, "r") as fh:
        raw = fh.read(max_bytes + 1)
    truncated = len(raw) > max_bytes
    if truncated:
        raw = raw[:max_bytes]
    return raw.decode("utf-8", errors="replace"), truncated


def _split_comsol_quoted_items(text: str) -> list[str]:
    """Extract single-quoted string tokens from COMSOL's pipe-encoded XML strings."""
    items: list[str] = []
    idx = 0
    n = len(text)
    while idx < n:
        if text[idx] == "'":
            idx += 1
            buf: list[str] = []
            while idx < n:
                ch = text[idx]
                if ch == "\\" and idx + 1 < n:
                    nxt = text[idx + 1]
                    if nxt in ("'", "\\", ","):
                        buf.append(nxt)
                        idx += 2
                        continue
                if ch == "'":
                    if idx + 1 < n and text[idx + 1] == "'":
                        buf.append("'")
                        idx += 2
                        continue
                    idx += 1
                    break
                buf.append(ch)
                idx += 1
            items.append("".join(buf))
        else:
            idx += 1
    return items


def decode_comsol_encoded_value(raw: str | None) -> Any:
    """Decode COMSOL dmodel.xml encoded parameter strings into readable Python values."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return ""
    if "'" not in text and "|" not in text:
        return text

    # Example tensor: "9|1,'0.26[W/(m*K)]'|1,'0'|..."
    # Example vector: "1|3,'0','1[V/m]','0'"
    # Example scalar: "1|1,'2[cm]'"
    # Example ValueRows: "1,'range(2\\,2\\,28)'"
    items = _split_comsol_quoted_items(text)
    if not items:
        if re.fullmatch(r"\d+\|0(?:\|\d+\|0)*", text):
            return []
        return text
    if len(items) == 1:
        return items[0]
    if len(items) == 9:
        diag = (items[0], items[4], items[8])
        off_diag = (items[1], items[2], items[3], items[5], items[6], items[7])
        if all(v in {"0", "0.0", ""} for v in off_diag) and diag[0] == diag[1] == diag[2]:
            return diag[0]
    return items


def _decode_param_element(elem: ET.Element) -> tuple[str, Any] | None:
    name = elem.attrib.get("param") or elem.attrib.get("name")
    if not name:
        return None
    if name.startswith("p:"):
        name = name[2:]
    for attr in ("value", "ValueRows", "valueMatrix"):
        if attr in elem.attrib and elem.attrib[attr] != "":
            decoded = decode_comsol_encoded_value(elem.attrib[attr])
            if decoded not in (None, "", []):
                return name, decoded
    if "value" in elem.attrib:
        return name, decode_comsol_encoded_value(elem.attrib["value"])
    if (elem.text or "").strip():
        return name, decode_comsol_encoded_value(elem.text)
    return None


def _parse_selection_element(sel: ET.Element | None) -> dict[str, Any] | None:
    if sel is None:
        return None
    info: dict[str, Any] = {}
    if sel.attrib.get("selType"):
        info["sel_type"] = sel.attrib["selType"]
    explicit = sel.find("explicit")
    if explicit is not None:
        dim_raw = explicit.attrib.get("dim")
        if dim_raw and dim_raw.isdigit():
            info["dim"] = int(dim_raw)
        if explicit.attrib.get("geom"):
            info["geom"] = explicit.attrib["geom"].rsplit("/", 1)[-1]
        ent_raw = explicit.attrib.get("entities")
        if ent_raw:
            info["entities_raw"] = [x.strip() for x in ent_raw.split(",") if x.strip()]
        else:
            info["mode"] = "all_or_empty"
    named = sel.find("named")
    if named is not None and named.attrib.get("tag"):
        info["named"] = named.attrib["tag"]
    return info or None


def _is_ui_noise(name: str) -> bool:
    if name in _UI_NOISE_EXACT:
        return True
    return any(name.startswith(prefix) for prefix in _UI_NOISE_PREFIXES)


def _is_excitation_feature(op: str, tag: str, params: dict[str, Any]) -> bool:
    low_op = op.lower()
    if op in _DEFAULT_PASSIVE_FEATURE_OPS or low_op.startswith("init"):
        return False
    if any(hint in low_op for hint in _EXCITATION_OP_HINTS):
        return True
    return bool(params) and not low_op.endswith("conservation")


def _parse_modelinfo_xml(xml_text: str) -> dict[str, Any]:
    info: dict[str, Any] = {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return info

    for attr in (
        "version",
        "title",
        "label",
        "author",
        "created",
        "modified",
        "comsolVersion",
        "description",
        "lastComputationTime",
        "lastComputationVersion",
        "solvedFileSize",
    ):
        val = root.attrib.get(attr)
        if val:
            info[attr] = val

    geometries: list[dict[str, Any]] = []
    used_products: set[str] = set()
    physics_names: list[str] = []

    for child in root.iter():
        tag = child.tag.split("}")[-1].lower()
        text = (child.text or "").strip()
        if tag in {"title", "label", "author", "version", "comsolversion", "created", "modified"}:
            if text and tag not in info:
                info[tag] = text
        elif tag == "historyinfo":
            if child.attrib.get("createdIn"):
                info["created_in"] = child.attrib["createdIn"]
            if child.attrib.get("author") and "author" not in info:
                info["author"] = child.attrib["author"]
        elif tag == "licenseinfo":
            prods = child.attrib.get("products", "")
            for p in re.split(r"[|,;\s]+", prods):
                if p.strip():
                    used_products.add(p.strip())
        elif tag == "physicsinfo":
            phys = child.attrib.get("physics", "")
            for p in re.split(r"[|,;]+", phys):
                if p.strip() and p.strip() not in physics_names:
                    physics_names.append(p.strip())
        elif tag == "geom":
            gtag = child.attrib.get("tag")
            dim_s = child.attrib.get("dimension")
            if gtag:
                entry: dict[str, Any] = {"tag": gtag}
                if dim_s and dim_s.isdigit():
                    entry["dimension"] = int(dim_s)
                geometries.append(entry)
        elif tag in {"usedproducts", "products", "physics"}:
            products = [p.strip() for p in re.split(r"[|,;\s]+", text) if p.strip()]
            used_products.update(products)
            for key in ("name", "tag", "type", "id"):
                attr_val = child.attrib.get(key)
                if attr_val:
                    used_products.add(attr_val)

    if used_products:
        info["used_products"] = sorted(used_products)
    if physics_names:
        info["physics_products"] = physics_names
    if geometries:
        info["geometries"] = geometries
    return info


def _walk_physics_features(
    parent_el: ET.Element,
    features_out: list[dict[str, Any]],
    excitations_out: list[dict[str, Any]],
    parent_tag: str | None = None,
) -> None:
    for pf in parent_el.findall("./PhysicsFeatureList/PhysicsFeature"):
        ftag = pf.attrib.get("tag", "").strip()
        fop = pf.attrib.get("op", "").strip()
        if not ftag:
            continue
        fparams: dict[str, Any] = {}
        for p_el in pf.findall("./param"):
            decoded = _decode_param_element(p_el)
            if decoded is None:
                continue
            k, v = decoded
            if not _is_ui_noise(k):
                fparams[k] = v
        for pv_el in pf.findall("./propertyValue"):
            decoded = _decode_param_element(pv_el)
            if decoded is None:
                continue
            k, v = decoded
            if not _is_ui_noise(k):
                fparams[k] = v
        edim_txt = (pf.findtext("edim") or "").strip()
        fentry: dict[str, Any] = {
            "tag": ftag,
            "op": fop,
            "name": pf.attrib.get("name", ftag),
            "params": fparams,
        }
        if edim_txt.isdigit():
            fentry["edim"] = int(edim_txt)
        if parent_tag:
            fentry["parent_feature"] = parent_tag
        sel_info = _parse_selection_element(pf.find("selection"))
        if sel_info:
            fentry["selection"] = sel_info
        features_out.append(fentry)
        if _is_excitation_feature(fop, ftag, fparams):
            excitations_out.append(fentry)
        _walk_physics_features(
            pf,
            features_out,
            excitations_out,
            ftag if parent_tag is None else f"{parent_tag}/{ftag}",
        )


def _parse_dmodel_xml(xml_text: str) -> dict[str, Any] | None:
    """Parse real COMSOL `dmodel.xml` into structured parameters, materials, physics, and studies."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None

    has_real_nodes = any(
        root.find(node) is not None
        for node in ("ModelParam", "PhysicsList", "MaterialList", "GeomList", "StudyList", "MeshList")
    )
    if not has_real_nodes:
        return None

    components: set[str] = set()
    for sp in root.findall(".//storedParent"):
        txt = (sp.text or "").strip()
        if txt.startswith("/modelNode/"):
            comp = txt.split("/")[2]
            if comp:
                components.add(comp)

    # Parameters
    param_details: list[dict[str, str]] = []
    param_names: set[str] = set()
    seen_params: set[str] = set()
    for expr_el in root.findall(".//ModelParam//expressions"):
        pname = expr_el.attrib.get("name", "").strip()
        if not pname or pname in seen_params:
            continue
        seen_params.add(pname)
        param_names.add(pname)
        param_details.append(
            {
                "name": pname,
                "expr": expr_el.attrib.get("expr", ""),
                "description": expr_el.attrib.get("descr", ""),
            }
        )

    # Geometries
    geometries: list[dict[str, Any]] = []
    for geom_el in root.findall(".//GeomList/GeomSequence"):
        gtag = geom_el.attrib.get("tag", "").strip()
        if not gtag:
            continue
        sdim_el = geom_el.find("sdim")
        sdim = None
        if sdim_el is not None and (sdim_el.text or "").strip().isdigit():
            sdim = int((sdim_el.text or "").strip())
        geom_features = [
            {"tag": gf.attrib.get("tag", ""), "op": gf.attrib.get("op", ""), "name": gf.attrib.get("name", "")}
            for gf in geom_el.findall("./GeomFeatureList/GeomFeature")
            if gf.attrib.get("tag")
        ]
        geometries.append(
            {
                "tag": gtag,
                "name": geom_el.attrib.get("name", gtag),
                "sdim": sdim,
                "features": geom_features[:32],
            }
        )

    # Selections
    selections: list[dict[str, Any]] = []
    for sel_el in root.findall(".//SelectionList/SelectionFeature"):
        stag = sel_el.attrib.get("tag", "").strip()
        if not stag:
            continue
        entry: dict[str, Any] = {
            "tag": stag,
            "name": sel_el.attrib.get("name", stag),
        }
        parsed_sel = _parse_selection_element(sel_el.find("selection"))
        if parsed_sel:
            entry["selection"] = parsed_sel
        selections.append(entry)

    # Materials
    materials: list[dict[str, Any]] = []
    for mat_el in root.findall(".//MaterialList/Material"):
        mtag = mat_el.attrib.get("tag", "").strip()
        if not mtag:
            continue
        groups: dict[str, dict[str, Any]] = {}
        for mm in mat_el.findall(".//MaterialModel"):
            gtag = mm.attrib.get("tag") or mm.attrib.get("op") or "def"
            gprops: dict[str, Any] = {}
            for p_el in mm.findall("./param"):
                decoded = _decode_param_element(p_el)
                if decoded is not None:
                    k, v = decoded
                    if k not in _UI_MATERIAL_NOISE:
                        gprops[k] = v
            if gprops:
                groups[gtag] = gprops
        mat_entry: dict[str, Any] = {
            "tag": mtag,
            "name": mat_el.attrib.get("name", mtag),
            "op": mat_el.attrib.get("op", "Common"),
            "property_groups": groups,
        }
        sel_info = _parse_selection_element(mat_el.find("selection"))
        if sel_info:
            mat_entry["selection"] = sel_info
        materials.append(mat_entry)

    # Physics & Excitations
    physics_short: list[dict[str, str]] = []
    physics_details: list[dict[str, Any]] = []
    for phys_el in root.findall(".//PhysicsList/Physics"):
        ptag = phys_el.attrib.get("tag", "").strip()
        pop = phys_el.attrib.get("op", "").strip() or phys_el.attrib.get("name", "")
        if not ptag:
            continue
        physics_short.append({"tag": ptag, "type": pop})
        geom_ref = (phys_el.findtext("geom") or "").strip().rsplit("/", 1)[-1]
        features: list[dict[str, Any]] = []
        excitations: list[dict[str, Any]] = []
        _walk_physics_features(phys_el, features, excitations)
        physics_details.append(
            {
                "tag": ptag,
                "type": pop,
                "name": phys_el.attrib.get("name", ptag),
                "geom": geom_ref or None,
                "features": features,
                "excitations": excitations,
            }
        )

    # Multiphysics (COMSOL 6.x uses MultiphysicsCouplingList/MultiphysicsCoupling; older files may use MultiphysicsList)
    multiphysics: list[dict[str, Any]] = []
    seen_mp_tags: set[str] = set()
    for xpath in (".//MultiphysicsList/*", ".//MultiphysicsCouplingList/*"):
        for mp_el in root.findall(xpath):
            mtag = mp_el.attrib.get("tag", "").strip()
            if not mtag or mtag in seen_mp_tags:
                continue
            seen_mp_tags.add(mtag)
            entry_mp: dict[str, Any] = {
                "tag": mtag,
                "type": mp_el.attrib.get("op", mp_el.tag),
                "name": mp_el.attrib.get("name", mtag),
            }
            mp_sel = _parse_selection_element(mp_el.find("selection"))
            if mp_sel:
                entry_mp["selection"] = mp_sel
            multiphysics.append(entry_mp)

    # Common features (Moving Mesh DeformingDomain / Symmetry / FixedBoundary, etc.)
    common_features: list[dict[str, Any]] = []
    for cf_el in root.findall(".//CommonList/CommonFeature"):
        ctag = cf_el.attrib.get("tag", "").strip()
        cop = cf_el.attrib.get("op", "").strip()
        if not ctag or not cop or cop == "CommonInputDefault":
            continue
        entry_cf: dict[str, Any] = {
            "tag": ctag,
            "type": cop,
            "name": cf_el.attrib.get("name", ctag),
        }
        cf_sel = _parse_selection_element(cf_el.find("selection"))
        if cf_sel:
            entry_cf["selection"] = cf_sel
        common_features.append(entry_cf)

    # Meshes
    mesh_tags: set[str] = set()
    mesh_details: list[dict[str, Any]] = []
    for mesh_el in root.findall(".//MeshList/MeshSequence"):
        mtag = mesh_el.attrib.get("tag", "").strip()
        if not mtag:
            continue
        mesh_tags.add(mtag)
        built = (mesh_el.findtext("built") or "").strip().lower() == "true"
        bo_raw = (mesh_el.findtext("buildOutput") or "").strip()
        mesh_details.append(
            {
                "tag": mtag,
                "name": mesh_el.attrib.get("name", mtag),
                "built": built,
                "build_output_items": _split_comsol_quoted_items(bo_raw)[:20] if bo_raw else [],
            }
        )

    # Studies
    study_tags: set[str] = set()
    study_details: list[dict[str, Any]] = []
    for std_el in root.findall(".//StudyList/Study"):
        stag = std_el.attrib.get("tag", "").strip()
        if not stag:
            continue
        study_tags.add(stag)
        steps: list[dict[str, Any]] = []
        for sf in std_el.findall("./StudyFeatureList/StudyFeature"):
            ftag = sf.attrib.get("tag", "").strip()
            if not ftag:
                continue
            sparams: dict[str, Any] = {}
            for pv in sf.findall("./propertyValue"):
                decoded = _decode_param_element(pv)
                if decoded is not None:
                    k, v = decoded
                    if not _is_ui_noise(k) and not k.startswith("plotgroup"):
                        sparams[k] = v
            steps.append(
                {
                    "tag": ftag,
                    "type": sf.attrib.get("op", ""),
                    "name": sf.attrib.get("name", ftag),
                    "params": sparams,
                }
            )
        study_details.append(
            {
                "tag": stag,
                "name": std_el.attrib.get("name", stag),
                "steps": steps,
            }
        )

    # Solutions
    solutions: list[dict[str, Any]] = []
    for sol_el in root.findall(".//SolutionData/SolutionNative"):
        sol_tag = sol_el.attrib.get("tag", "").strip()
        if not sol_tag:
            continue
        pnames = _split_comsol_quoted_items(sol_el.findtext("pName") or "")
        sol_descs = _split_comsol_quoted_items(sol_el.findtext("solnumDescriptions") or "")
        solutions.append(
            {
                "tag": sol_tag,
                "analysis_type": (sol_el.findtext("analysisType") or "").strip(),
                "p_names": pnames,
                "num_solutions": len(sol_descs),
            }
        )

    return {
        "components": sorted(components) or ["comp1"],
        "geometries": geometries,
        "parameters": sorted(param_names),
        "parameter_details": param_details,
        "selections": selections,
        "materials": materials,
        "physics": physics_short,
        "physics_details": physics_details,
        "multiphysics": multiphysics,
        "common_features": common_features,
        "mesh_tags": sorted(mesh_tags),
        "mesh_details": mesh_details,
        "study_tags": sorted(study_tags),
        "study_details": study_details,
        "solutions": solutions,
    }


def inspect_mph_xml_payload(
    *,
    path: str,
    size_bytes: int,
    sha256: str,
    modelinfo_xml: str | None = None,
    dmodel_xml: str | None = None,
    extra_xml_bodies: list[str] | None = None,
    inventory: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble structured `.mph` inspection report from extracted XML payloads."""
    warn_list = list(warnings or [])
    metadata = _parse_modelinfo_xml(modelinfo_xml) if modelinfo_xml else {}
    if modelinfo_xml and not metadata:
        try:
            ET.fromstring(modelinfo_xml)
        except ET.ParseError:
            warn_list.append("modelinfo.xml could not be parsed.")
    parsed_dmodel = _parse_dmodel_xml(dmodel_xml) if dmodel_xml else None

    if parsed_dmodel is not None:
        discovered: dict[str, Any] = parsed_dmodel
    else:
        if dmodel_xml:
            warn_list.append(
                "dmodel.xml could not be parsed as full COMSOL XML (truncated or non-standard); "
                "falling back to lightweight tag regex scan."
            )
        params: set[str] = set()
        physics: list[dict[str, str]] = []
        studies: set[str] = set()
        meshes: set[str] = set()
        seen_phys: set[tuple[str, str]] = set()
        for xml_body in [*( [dmodel_xml] if dmodel_xml else [] ), *(extra_xml_bodies or [])]:
            params.update(_PARAM_RE.findall(xml_body))
            for ptag, ptype in _PHYSICS_RE.findall(xml_body):
                pair = (ptag, ptype)
                if pair not in seen_phys:
                    seen_phys.add(pair)
                    physics.append({"tag": ptag, "type": ptype})
            studies.update(_STUDY_RE.findall(xml_body))
            meshes.update(_MESH_RE.findall(xml_body))
        discovered = {
            "parameters": sorted(params),
            "physics": physics,
            "study_tags": sorted(studies),
            "mesh_tags": sorted(meshes),
        }

    return ok_response(
        {
            "path": path,
            "archive_type": "comsol_mph_zip",
            "size_bytes": size_bytes,
            "sha256": sha256,
            "metadata": metadata,
            "inventory": inventory or {},
            "discovered": discovered,
        },
        warnings=warn_list,
    )


def inspect_mph_file(path: str, workspace_dir: Path | None = None) -> dict[str, Any]:
    """Inspect a saved `.mph` file offline without launching COMSOL or a JVM."""
    try:
        target = validate_file_path(
            path,
            workspace_dir=workspace_dir,
            allowed_suffixes={".mph"},
            must_exist=True,
        )
    except (ValueError, PermissionError, FileNotFoundError) as exc:
        return err_response(str(exc))

    size_bytes = target.stat().st_size
    sha256 = file_sha256(target)

    if zipfile.is_zipfile(target):
        try:
            with zipfile.ZipFile(target, "r") as zf:
                names = zf.namelist()
                xml_entries = [n for n in names if n.lower().endswith(".xml")]
                mesh_bins = [n for n in names if n.lower().endswith(".mphbin")]
                sol_bins = [n for n in names if n.lower().endswith(".mphphb")]
                has_thumbnail = any(n.lower().endswith("modelimage.png") for n in names)

                info_member = next(
                    (n for n in names if n.lower().endswith("modelinfo.xml")),
                    None,
                )
                modelinfo_xml: str | None = None
                if info_member is not None:
                    modelinfo_xml, info_truncated = _read_zip_text(zf, info_member)
                dmodel_member = next(
                    (n for n in names if n.lower().endswith("dmodel.xml")),
                    None,
                )
                dmodel_xml: str | None = None
                dmodel_truncated = False
                if dmodel_member is not None:
                    dmodel_xml, dmodel_truncated = _read_zip_text(zf, dmodel_member)
                extra_xml_bodies = [
                    _read_zip_text(zf, member)[0]
                    for member in xml_entries
                    if member.lower().endswith("model.xml") and member != dmodel_member
                ]
                inspect_warnings: list[str] = []
                if info_member is not None and info_truncated:
                    inspect_warnings.append("modelinfo.xml exceeded 64 MiB and was truncated.")
                if dmodel_truncated:
                    inspect_warnings.append(
                        f"dmodel.xml exceeded {_MAX_XML_BYTES // (1024 * 1024)} MiB and was truncated."
                    )
                return inspect_mph_xml_payload(
                    path=str(target),
                    size_bytes=size_bytes,
                    sha256=sha256,
                    modelinfo_xml=modelinfo_xml,
                    dmodel_xml=dmodel_xml,
                    extra_xml_bodies=extra_xml_bodies,
                    inventory={
                        "total_entries": len(names),
                        "xml_files": xml_entries[:30],
                        "mesh_binaries": len(mesh_bins),
                        "solution_binaries": len(sol_bins),
                        "has_thumbnail": has_thumbnail,
                    },
                    warnings=inspect_warnings,
                )
        except zipfile.BadZipFile as exc:
            return err_response(f"Corrupted .mph archive '{target.name}': {exc}")

    # Fallback for MockBackend text placeholders or non-ZIP files
    preview = target.read_bytes()[:32768].decode("utf-8", errors="replace")
    is_mock = "Mock COMSOL model placeholder" in preview
    first_line = preview.splitlines()[0].strip() if preview.splitlines() else ""
    mock_params = sorted(set(_MOCK_PARAM_RE.findall(preview)))
    return ok_response(
        {
            "path": str(target),
            "archive_type": "text_or_mock_placeholder" if is_mock else "unknown_binary",
            "size_bytes": size_bytes,
            "sha256": sha256,
            "metadata": {"header": first_line} if is_mock else {},
            "discovered": {"parameters": mock_params},
        },
        warnings=["File is not a binary COMSOL .mph ZIP archive; inspected header only."],
    )
