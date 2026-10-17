"""Build the licensed DOIT 30-pin Micro-USB assembly from pinned CAD sources."""
from __future__ import annotations

import hashlib
import re
import subprocess
import uuid
from math import radians
from pathlib import Path
from urllib.parse import quote

from server.domain.serialization import to_payload
from server.importers.kicad_footprint import parse_footprint

REVISION = "e84c10c9491734bed2a19f77f78623b51d31aa94"
BASE = f"https://gitlab.com/VictorLamoine/kicad/-/raw/{REVISION}/"
LICENSE = "BSD-3-Clause-Attribution"
ACKNOWLEDGMENT = "This product includes software developed by Victor Lamoine."


def build_esp32_package(*, assets: Path, client: Path, namespace: uuid.UUID, model_revision: str, download: bool, acquire_url):
    folder = assets / "sources/esp32-doit-v1"
    folder.mkdir(parents=True, exist_ok=True)
    def original(remote: str, name: str):
        return acquire_url(BASE + quote(remote), REVISION, folder / name, download)
    notice = original("LICENSE", "LICENSE")
    footprint_source = original("footprints/esp32_devkit_v1_doit.pretty/esp32_devkit_v1_doit.kicad_mod", "esp32.kicad_mod")
    symbol_source = original("symbols/esp32_devkit_v1_doit.lib", "esp32.lib")
    board_source = original("packages3d/esp32_devkit_v1_doit.3dshapes/esp32_devkit_v1_doit.step", "carrier.step")
    documentation = original("documentation/esp32_devkit_v1_doit/README.md", "README.md")
    board_wrl = folder / "carrier.wrl"
    if download:
        subprocess.run(["uv", "run", "--no-project", "--python", "3.11", "--with", "cadquery-ocp==7.8.1.1", "python",
                        str(client / "scripts/step_to_vrml.py"), str(folder / "carrier.step"), str(board_wrl)], check=True)
    board_source["converted_path"] = str(board_wrl.relative_to(assets)).replace("\\", "/")
    board_source["converted_sha256"] = hashlib.sha256(board_wrl.read_bytes()).hexdigest()
    layers = {"F.Cu": uuid.uuid5(namespace, "top"), "B.Cu": uuid.uuid5(namespace, "bottom")}
    package_id = "esp32-doit-30pin-micro-usb-v1"
    parsed = parse_footprint((folder / "esp32.kicad_mod").read_bytes(), uuid.uuid5(namespace, package_id + ":geometry-v3"), layers)
    payload = to_payload(parsed.footprint)
    payload["version"] = 3
    for pad in payload["pads"]:
        ids = pad.pop("copper_layer_ids")
        pad["copper_sides"] = [side for side, layer in (("top", layers["F.Cu"]), ("bottom", layers["B.Cu"])) if str(layer) in ids]
        # Source's 0.762 mm holes cannot accept the selected 0.64 mm square
        # header pins (0.905 mm diagonal). Use KiCad's 1.0 mm header drill.
        pad["drill_nm"] = 1_000_000

    sources = {"carrier": {**board_source, "license": LICENSE, "attribution": "Victor Lamoine"}}
    parts = ["#VRML V2.0 utf8", "# Adapted assembly: " + ACKNOWLEDGMENT]
    for index, model in enumerate(parsed.model_references):
        if model.path == "${VL_PACKAGES3D}/esp32_devkit_v1_doit.3dshapes/esp32_devkit_v1_doit.step":
            source, key = board_wrl, "carrier"
        else:
            path = model.path.removeprefix("${KISYS3DMOD}/")
            if path == model.path or ".." in path or not path.endswith(".wrl"):
                raise ValueError("Unexpected ESP32 assembly model reference")
            key = path
            source = folder / path
            if key not in sources:
                url = f"https://gitlab.com/kicad/libraries/kicad-packages3D/-/raw/{model_revision}/{quote(path)}"
                sources[key] = {**acquire_url(url, model_revision, source, download),
                                "license": "CC-BY-SA-4.0 WITH KiCad-libraries-exception", "attribution": "KiCad library contributors"}
        text = source.read_text(encoding="utf-8")
        text = re.sub(r"^#VRML[^\r\n]*", "", text)
        text = re.sub(r"\b(DEF|USE)\s+([^\s{}\[\],]+)", lambda match: f"{match[1]} part{index}_{match[2]}", text)
        # KiCad 9's modelMatrix is T * Rz(-z) * Ry(-y) * Rx(-x) * S.
        # Keep this in source WRL coordinates; the existing GLB converter then
        # changes 0.1 inch units to mm and reflects the downward board Y axis.
        for axis, angle in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), model.rotation_deg):
            text = f"Transform {{ rotation {' '.join(map(str, axis))} {-radians(angle):.12f} children [\n{text}\n] }}"
        # Scale is inside all rotations, while translation remains outside.
        # All upstream assembly scales are unit scales; reject future changes
        # until their effect has been reviewed rather than approximating them.
        if model.scale != (1.0, 1.0, 1.0):
            raise ValueError("ESP32 assembly scale changed; review required")
        offset = " ".join(f"{value / 2.54:.12f}" for value in model.translation_mm)
        parts.append(f"DEF ESP32_PART_{index} Transform {{ translation {offset} children [\n{text}\n] }}")
    assembly = folder / "assembly.wrl"
    assembly.write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")
    pin_names, pin_types = {}, {}
    aliases = {"SENSOR_VP": "GPIO36/VP", "SENSOR_VN": "GPIO39/VN", "RXD0/IO3": "GPIO3/RX0", "TXD0/IO1": "GPIO1/TX0"}
    for line in (folder / "esp32.lib").read_text(encoding="utf-8").splitlines():
        if not line.startswith("X "):
            continue
        _, name, number, *fields = line.split()
        pin_names[number] = aliases.get(name, re.sub(r"^IO(?=\d)", "GPIO", name))
        pin_types[number] = {"I": "input", "B": "bidirectional", "W": "power_in"}[fields[-1]]
    if set(pin_names) != {str(number) for number in range(1, 31)}:
        raise ValueError("ESP32 source pin map changed; review required")
    model_source = {**board_source, "converted_path": str(assembly.relative_to(assets)).replace("\\", "/"),
                    "converted_sha256": hashlib.sha256(assembly.read_bytes()).hexdigest()}
    return {"id": package_id, "generic_type": "esp32_devkit_v1", "library_id": "esp32_devkit_v1_doit:esp32_devkit_v1_doit",
            "footprint": payload, "footprint_source": footprint_source, "symbol_source": symbol_source,
            "models": [{"id": package_id + "-0", "source": model_source, "translation_mm": [0, 0, 0], "rotation_deg": [0, 0, 0], "scale": [1, 1, 1],
                        "license": "BSD-3-Clause-Attribution AND (CC-BY-SA-4.0 WITH KiCad-libraries-exception)",
                        "attribution": "Victor Lamoine; KiCad library contributors. " + ACKNOWLEDGMENT}],
            "assembly_sources": list(sources.values()), "documentation_source": documentation,
            "assembly_notes": "Thirty source model placements retained. Carrier STEP tessellated at 0.02 mm with explicit black PCB material. Micro-USB; 25.4 mm row spacing; 2.54 mm pitch. Host drills enlarged from 0.762 to 1.0 mm to fit the 0.64 mm square header pins; original 1.524 mm pads retained. Module mounting holes are graphics, not holes in the host PCB.",
            "pin_names": pin_names, "pin_types": pin_types, "license": LICENSE, "attribution": "Victor Lamoine. " + ACKNOWLEDGMENT,
            "component_metadata": {"manufacturer": "DOIT", "name": "ESP32 DOIT DevKit V1 (30-pin Micro-USB)", "model": "ESP32 DOIT DevKit V1 (30-pin Micro-USB)", "default_value": "ESP32 DevKit V1 (30-pin Micro-USB)"}}, notice
