"""Zero-license offline `.mph` archive inspector (ZIP/XML metadata and model discovery)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from comsol_mcp.backends.postprocess import file_sha256
from comsol_mcp.models import err_response, ok_response
from comsol_mcp.security import validate_file_path

_MAX_XML_BYTES = 2 * 1024 * 1024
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


def _read_zip_text(zf: zipfile.ZipFile, member: str, max_bytes: int = _MAX_XML_BYTES) -> str:
    with zf.open(member, "r") as fh:
        raw = fh.read(max_bytes)
    return raw.decode("utf-8", errors="replace")


def _parse_modelinfo_xml(xml_text: str) -> dict[str, Any]:
    info: dict[str, Any] = {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return info

    for attr in ("version", "title", "label", "author", "created", "modified", "comsolVersion"):
        val = root.attrib.get(attr)
        if val:
            info[attr] = val

    for child in root.iter():
        tag = child.tag.split("}")[-1].lower()
        text = (child.text or "").strip()
        if tag in {"title", "label", "author", "version", "comsolversion", "created", "modified"}:
            if text and tag not in info:
                info[tag] = text
        elif tag in {"usedproducts", "products", "physics"}:
            products = [p.strip() for p in re.split(r"[,;\s]+", text) if p.strip()]
            if products:
                info.setdefault("used_products", []).extend(products)
            for key in ("name", "tag", "type", "id"):
                attr_val = child.attrib.get(key)
                if attr_val:
                    info.setdefault("used_products", []).append(attr_val)

    if "used_products" in info:
        info["used_products"] = sorted(set(info["used_products"]))
    return info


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

                metadata: dict[str, Any] = {}
                info_member = next(
                    (n for n in names if n.lower().endswith("modelinfo.xml")),
                    None,
                )
                if info_member is not None:
                    metadata = _parse_modelinfo_xml(_read_zip_text(zf, info_member, 262144))

                params: set[str] = set()
                physics: list[dict[str, str]] = []
                studies: set[str] = set()
                meshes: set[str] = set()
                seen_phys: set[tuple[str, str]] = set()

                for member in xml_entries:
                    low = member.lower()
                    if low.endswith(("model.xml", "dmodel.xml")):
                        xml_body = _read_zip_text(zf, member)
                        params.update(_PARAM_RE.findall(xml_body))
                        for ptag, ptype in _PHYSICS_RE.findall(xml_body):
                            pair = (ptag, ptype)
                            if pair not in seen_phys:
                                seen_phys.add(pair)
                                physics.append({"tag": ptag, "type": ptype})
                        studies.update(_STUDY_RE.findall(xml_body))
                        meshes.update(_MESH_RE.findall(xml_body))

                return ok_response(
                    {
                        "path": str(target),
                        "archive_type": "comsol_mph_zip",
                        "size_bytes": size_bytes,
                        "sha256": sha256,
                        "metadata": metadata,
                        "inventory": {
                            "total_entries": len(names),
                            "xml_files": xml_entries[:30],
                            "mesh_binaries": len(mesh_bins),
                            "solution_binaries": len(sol_bins),
                            "has_thumbnail": has_thumbnail,
                        },
                        "discovered": {
                            "parameters": sorted(params),
                            "physics": physics,
                            "study_tags": sorted(studies),
                            "mesh_tags": sorted(meshes),
                        },
                    }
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
