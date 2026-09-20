"""Minimal deterministic X3D-to-VRML converter for vetted static MCU assets."""
from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path

LIST_FIELDS = {"coordIndex", "texCoordIndex", "normalIndex", "colorIndex", "point", "vector"}
SKIP = {"X3D", "Scene", "head", "meta", "NavigationInfo", "Background"}
NUMBER_LIST = re.compile(r"^[+\-0-9.eE,\s]+$")


def name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def field_value(key: str, value: str) -> str:
    if key in LIST_FIELDS:
        return f"[ {value.replace(',', ' ')} ]"
    if key in {"DEF", "USE"}:
        return value
    if value in {"true", "false"}:
        return value.upper()
    if NUMBER_LIST.fullmatch(value):
        return value.replace(",", " ")
    return f'"{value}"'


FIELD_NAMES = {("Shape", "Appearance"): "appearance", ("Shape", "IndexedFaceSet"): "geometry", ("Appearance", "Material"): "material", ("IndexedFaceSet", "Coordinate"): "coord", ("IndexedFaceSet", "TextureCoordinate"): "texCoord"}


def emit(element: ET.Element, depth: int = 0, field_prefix: str = "") -> list[str]:
    kind = name(element)
    children = list(element)
    if kind in SKIP:
        return [line for child in children for line in emit(child, depth)]
    indent = "  " * depth
    attributes = element.attrib
    prefix = f"DEF {attributes['DEF']} " if "DEF" in attributes else ""
    if "USE" in attributes:
        return [f"{indent}{field_prefix + ' ' if field_prefix else ''}USE {attributes['USE']}"]
    lines = [f"{indent}{field_prefix + ' ' if field_prefix else ''}{prefix}{kind} {{"]
    for key, value in attributes.items():
        if key != "DEF":
            lines.append(f"{indent}  {key} {field_value(key, value)}")
    if children:
        if kind in {"Transform", "Group"}:
            lines.append(f"{indent}  children [")
            for child in children:
                lines.extend(emit(child, depth + 2))
            lines.append(f"{indent}  ]")
        else:
            for child in children:
                lines.extend(emit(child, depth + 1, FIELD_NAMES.get((kind, name(child)), "")))
    lines.append(f"{indent}}}")
    return lines


parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path)
parser.add_argument("destination", type=Path)
args = parser.parse_args()
root = ET.parse(args.source).getroot()
args.destination.write_text("#VRML V2.0 utf8\n" + "\n".join(emit(root)) + "\n", encoding="utf-8")
