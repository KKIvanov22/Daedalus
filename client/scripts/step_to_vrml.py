"""Tessellate a vetted STEP solid in millimetres to KiCad VRML units.

Build tool only: uv run --no-project --python 3.11 --with cadquery-ocp==7.8.1.1
python step_to_vrml.py INPUT.step OUTPUT.wrl
The carrier PCB uses an explicit black material; source geometry is unchanged.
"""
from __future__ import annotations

import sys
from pathlib import Path

from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS


def convert(source: Path, output: Path) -> None:
    if source.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("STEP source exceeds build limit")
    reader = STEPControl_Reader()
    if reader.ReadFile(str(source)) != IFSelect_RetDone or reader.TransferRoots() < 1:
        raise ValueError("STEP source cannot be transferred")
    shape = reader.OneShape()
    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("STEP source is not a valid solid")
    mesher = BRepMesh_IncrementalMesh(shape, 0.02, False, 0.2, False)
    if not mesher.IsDone():
        raise ValueError("STEP tessellation failed")
    parts = ["#VRML V2.0 utf8", "# Tessellated at 0.02 mm linear / 0.2 rad angular deflection; units 0.1 inch."]
    explorer, triangles = TopExp_Explorer(shape, TopAbs_FACE), 0
    while explorer.More():
        face, location = TopoDS.Face_s(explorer.Current()), TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, location)
        if mesh is None:
            raise ValueError("STEP face has no mesh")
        triangles += mesh.NbTriangles()
        if triangles > 250_000:
            raise ValueError("STEP mesh exceeds build triangle limit")
        coordinates = []
        for index in range(1, mesh.NbNodes() + 1):
            point = mesh.Node(index).Transformed(location.Transformation())
            coordinates.append(" ".join(f"{value / 2.54:.9f}" for value in (point.X(), point.Y(), point.Z())))
        indices = []
        for index in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(index).Get()
            if face.Orientation() == TopAbs_REVERSED:
                b, c = c, b
            indices.append(f"{a - 1} {b - 1} {c - 1} -1")
        parts.append("Shape { appearance Appearance { material Material { diffuseColor 0.025 0.028 0.025 } } geometry IndexedFaceSet { solid TRUE creaseAngle 0.5 coord Coordinate { point [" + ",".join(coordinates) + "] } coordIndex [" + ",".join(indices) + "] } }")
        explorer.Next()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")
    print(f"Tessellated {triangles} STEP triangles to {output.name}")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
