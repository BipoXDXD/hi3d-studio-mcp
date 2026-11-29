"""Pure-Python 3MF (3D Manufacturing Format) reader & multicolor writer.

Implements 3MF Core Specification 1.2.3 + Materials Extension (<basematerials>)
so exported `.3mf` files open with exact millimetre dimensions and per-triangle
filament colors in Bambu Studio, OrcaSlicer, PrusaSlicer, and Cura.
Zero external dependencies — safe to import inside Blender's Python 3.13 or stdlib Python.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

NS_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    f'<Types xmlns="{NS_CT}">\n'
    '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    '  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    "</Types>\n"
)

RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    f'<Relationships xmlns="{NS_RELS}">\n'
    '  <Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    "</Relationships>\n"
)


@dataclass(frozen=True)
class ThreeMFMaterial:
    """One filament/color entry inside <basematerials>."""

    name: str
    hex_color: str  # "#RRGGBB" or "#RRGGBBAA"

    def normalized_hex(self) -> str:
        raw = self.hex_color.strip().lstrip("#").upper()
        if len(raw) == 6:
            return f"#{raw}FF"
        if len(raw) == 8:
            return f"#{raw}"
        return "#CCCCCCFF"


@dataclass
class ThreeMFMeshObject:
    """One triangulated 3D mesh object in millimetres."""

    name: str
    vertices_mm: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    triangle_material_indices: list[int] = field(default_factory=list)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def write_3mf(
    path: str | Path,
    objects: list[ThreeMFMeshObject],
    materials: list[ThreeMFMaterial] | None = None,
    *,
    unit: str = "millimeter",
    title: str = "Hi3D Studio Export",
) -> dict[str, int | str]:
    """Write one or more meshes (optionally multicolor) into a valid `.3mf` archive."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mats = materials or [ThreeMFMaterial("Default", "#CCCCCC")]

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<model unit="{_xml_escape(unit)}" xml:lang="en-US" xmlns="{NS_CORE}">',
        f'  <metadata name="Title">{_xml_escape(title)}</metadata>',
        '  <metadata name="Application">Hi3D Studio MCP</metadata>',
        "  <resources>",
        '    <basematerials id="1">',
    ]
    for mat in mats:
        lines.append(
            f'      <base name="{_xml_escape(mat.name)}" displaycolor="{mat.normalized_hex()}"/>'
        )
    lines.append("    </basematerials>")

    next_id = 2
    build_ids: list[int] = []
    total_verts = 0
    total_tris = 0

    for obj in objects:
        if not obj.vertices_mm or not obj.triangles:
            continue
        obj_id = next_id
        next_id += 1
        build_ids.append(obj_id)
        total_verts += len(obj.vertices_mm)
        total_tris += len(obj.triangles)

        lines.append(
            f'    <object id="{obj_id}" name="{_xml_escape(obj.name)}" type="model" pid="1" pindex="0">'
        )
        lines.append("      <mesh>")
        lines.append("        <vertices>")
        for x, y, z in obj.vertices_mm:
            lines.append(f'          <vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>')
        lines.append("        </vertices>")
        lines.append("        <triangles>")
        has_per_tri = len(obj.triangle_material_indices) == len(obj.triangles)
        max_mat = len(mats) - 1
        if has_per_tri:
            for (v1, v2, v3), mid in zip(obj.triangles, obj.triangle_material_indices):
                clamped = max(0, min(int(mid), max_mat))
                lines.append(f'          <triangle v1="{v1}" v2="{v2}" v3="{v3}" pid="1" p1="{clamped}"/>')
        else:
            for v1, v2, v3 in obj.triangles:
                lines.append(f'          <triangle v1="{v1}" v2="{v2}" v3="{v3}"/>')
        lines.append("        </triangles>")
        lines.append("      </mesh>")
        lines.append("    </object>")

    lines.append("  </resources>")
    lines.append("  <build>")
    for obj_id in build_ids:
        lines.append(f'    <item objectid="{obj_id}"/>')
    lines.append("  </build>")
    lines.append("</model>")
    model_xml = "\n".join(lines) + "\n"

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", RELS_XML)
        zf.writestr("3D/3dmodel.model", model_xml)

    return {
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "objects": len(build_ids),
        "materials": len(mats),
        "vertices": total_verts,
        "triangles": total_tris,
    }


UNIT_TO_METRES = {
    "micron": 1e-6,
    "millimeter": 1e-3,
    "centimeter": 1e-2,
    "inch": 0.0254,
    "foot": 0.3048,
    "meter": 1.0,
}


def read_3mf(path: str | Path) -> tuple[list[ThreeMFMeshObject], list[ThreeMFMaterial], float]:
    """Read meshes and base materials from a `.3mf` file.

    Returns (objects_in_mm, materials, unit_scale_to_metres).
    """
    in_path = Path(path)
    with zipfile.ZipFile(in_path, "r") as zf:
        model_member = next(
            (n for n in zf.namelist() if n.lower().endswith(".model")),
            None,
        )
        if not model_member:
            raise ValueError(f"No .model file inside 3MF archive: {in_path}")
        raw_xml = zf.read(model_member)

    root = ET.fromstring(raw_xml)
    unit = (root.attrib.get("unit") or "millimeter").lower()
    scale_to_m = UNIT_TO_METRES.get(unit, 1e-3)
    scale_to_mm = scale_to_m * 1000.0

    def _local(tag: str) -> str:
        return tag.split("}", 1)[-1] if "}" in tag else tag

    materials: list[ThreeMFMaterial] = []
    objects: list[ThreeMFMeshObject] = []

    for elem in root.iter():
        tag = _local(elem.tag)
        if tag == "basematerials":
            for child in elem:
                if _local(child.tag) == "base":
                    materials.append(
                        ThreeMFMaterial(
                            name=child.attrib.get("name", f"Mat_{len(materials)}"),
                            hex_color=child.attrib.get("displaycolor", "#CCCCCC"),
                        )
                    )
        elif tag == "object":
            mesh_el = next((c for c in elem if _local(c.tag) == "mesh"), None)
            if mesh_el is None:
                continue
            verts: list[tuple[float, float, float]] = []
            tris: list[tuple[int, int, int]] = []
            tri_mats: list[int] = []
            default_mat = int(elem.attrib.get("pindex", "0") or 0)
            for child in mesh_el:
                ctag = _local(child.tag)
                if ctag == "vertices":
                    for v in child:
                        if _local(v.tag) == "vertex":
                            verts.append(
                                (
                                    float(v.attrib["x"]) * scale_to_mm,
                                    float(v.attrib["y"]) * scale_to_mm,
                                    float(v.attrib["z"]) * scale_to_mm,
                                )
                            )
                elif ctag == "triangles":
                    for t in child:
                        if _local(t.tag) == "triangle":
                            tris.append(
                                (
                                    int(t.attrib["v1"]),
                                    int(t.attrib["v2"]),
                                    int(t.attrib["v3"]),
                                )
                            )
                            p1 = t.attrib.get("p1")
                            tri_mats.append(int(p1) if p1 is not None else default_mat)
            if verts and tris:
                objects.append(
                    ThreeMFMeshObject(
                        name=elem.attrib.get("name", f"Object_{len(objects) + 1}"),
                        vertices_mm=verts,
                        triangles=tris,
                        triangle_material_indices=tri_mats,
                    )
                )

    return objects, materials, scale_to_m
