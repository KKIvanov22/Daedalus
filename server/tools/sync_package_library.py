"""Acquire pinned KiCad 9 sources, then normalize with the application parser.

Run from server: uv run python tools/sync_package_library.py [--download]
Network access is explicit. Normalization otherwise uses only vendored sources.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from server.domain.serialization import to_payload
from server.importers.kicad_footprint import parse_footprint
from server.importers.kicad_sexpr import _entries, _one, _parse

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "server/src/server/assets/packages"
SOURCES = ASSETS / "sources"
CLIENT = ROOT / "client"
NAMESPACE = uuid.UUID("1f2f62a7-51a7-4aad-82dd-6dcfb8523bf5")
FOOTPRINT_REV = "e515f1c3213317d436e492c8c06620ef4caca84e"
MODEL_REV = "d5db5cea003fe2b4b1c9b145f5fcbd5fdb48f8ca"
SYMBOL_REV = "a9012d8971ef2ea3243ffc9f19a5b4f153d8b334"
LICENSE = "CC-BY-SA-4.0 WITH KiCad-libraries-exception"

PACKAGES = {
    "resistor": "Resistor_THT/R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal",
    "capacitor": "Capacitor_THT/C_Disc_D5.0mm_W2.5mm_P5.00mm",
    "led": "LED_THT/LED_D5.0mm",
    "diode": "Diode_THT/D_DO-35_SOD27_P10.16mm_Horizontal",
    "transistor_to92": "Package_TO_SOT_THT/TO-92_Inline",
    "pushbutton": "Button_Switch_THT/SW_PUSH_6mm",
    "potentiometer": "Potentiometer_THT/Potentiometer_Bourns_3296W_Vertical",
    **{f"header_{n}": f"Connector_PinHeader_2.54mm/PinHeader_1x{n:02}_P2.54mm_Vertical" for n in (2, 3, 4, 5, 6, 8)},
    "screw_terminal_2": "TerminalBlock_Phoenix/TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
    "dip8": "Package_DIP/DIP-8_W7.62mm",
    "regulator_to220": "Package_TO_SOT_THT/TO-220-3_Vertical",
    "raspberry_pi_pico": "Module/RaspberryPi_Pico_Common_THT",
    "arduino_nano": "Module/Arduino_Nano",
}


def acquire(repo: str, revision: str, source_path: str, local_path: Path, download: bool) -> dict:
    url = f"https://gitlab.com/kicad/libraries/{repo}/-/raw/{revision}/{quote(source_path)}"
    return acquire_url(url, revision, local_path, download)


def acquire_url(url: str, revision: str, local_path: Path, download: bool) -> dict:
    if download:
        with urlopen(url, timeout=60) as response:
            data = response.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("Asset exceeds acquisition limit")
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(data)
    return {"url": url, "revision": revision, "path": str(local_path.relative_to(ASSETS)).replace("\\", "/"), "sha256": hashlib.sha256(local_path.read_bytes()).hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    ASSETS.mkdir(parents=True, exist_ok=True)
    notices = [acquire(repo, revision, "LICENSE.md", SOURCES / repo / "LICENSE.md", args.download)
               for repo, revision in (("kicad-footprints", FOOTPRINT_REV), ("kicad-packages3D", MODEL_REV), ("kicad-symbols", SYMBOL_REV))]
    notices.append(acquire_url("https://raw.githubusercontent.com/spdx/license-list-data/31ba1a50e5397e00a304dbadc76531740e89ee48/text/CC-BY-SA-4.0.txt", "31ba1a50e5397e00a304dbadc76531740e89ee48", SOURCES / "CC-BY-SA-4.0.txt", args.download))
    symbol_source = acquire("kicad-symbols", SYMBOL_REV, "MCU_Module.kicad_sym", SOURCES / "MCU_Module.kicad_sym", args.download)
    symbols = _entries(_parse((SOURCES / "MCU_Module.kicad_sym").read_text(encoding="utf-8")), "symbol")
    symbol_pins = {}
    symbol_types = {}
    for kind, name in (("raspberry_pi_pico", "RaspberryPi_Pico"), ("arduino_nano", "Arduino_Nano_v3.x")):
        symbol = next(node for node in symbols if node[1] == name)
        pins = [pin for unit in _entries(symbol, "symbol") for pin in _entries(unit, "pin")]
        seen = {name}
        while parent := _one(symbol, "extends"):
            if parent[1] in seen:
                raise ValueError("Cyclic symbol inheritance")
            seen.add(parent[1])
            symbol = next(node for node in symbols if node[1] == parent[1])
            pins.extend(pin for unit in _entries(symbol, "symbol") for pin in _entries(unit, "pin"))
        symbol_pins[kind] = {str(_one(pin, "number")[1]): str(_one(pin, "name")[1]) for pin in pins}
        symbol_types[kind] = {str(_one(pin, "number")[1]): str(pin[1]) for pin in pins}
    packages = []
    layers = {"F.Cu": uuid.uuid5(NAMESPACE, "top"), "B.Cu": uuid.uuid5(NAMESPACE, "bottom")}
    for kind, package in PACKAGES.items():
        library, name = package.split("/")
        package_id = kind.replace("_", "-") + "-kicad9-v1"
        footprint_source = acquire("kicad-footprints", FOOTPRINT_REV, f"{library}.pretty/{name}.kicad_mod", SOURCES / f"{package_id}.kicad_mod", args.download)
        package_version = 4 if kind == "screw_terminal_2" else 3
        parsed = parse_footprint((SOURCES / f"{package_id}.kicad_mod").read_bytes(), uuid.uuid5(NAMESPACE, package_id + f":geometry-v{package_version}"), layers)
        payload = to_payload(parsed.footprint)
        payload["version"] = package_version
        for pad in payload["pads"]:
            copper_ids = pad.pop("copper_layer_ids")
            pad["copper_sides"] = [side for side, layer in (("top", layers["F.Cu"]), ("bottom", layers["B.Cu"])) if str(layer) in copper_ids]
            # Existing logical LED pin 1 is anode; KiCad physical pad 1 is cathode.
            if kind == "led":
                pad["terminal_number"] = {"1": "2", "2": "1"}[pad["number"]]
        models = []
        for index, model in enumerate(reference for reference in parsed.model_references if not reference.hidden):
            path = model.path.split("/", 1)[1]
            model_license, attribution = LICENSE, "KiCad library contributors"
            if kind == "raspberry_pi_pico":
                revision = "8d2de3385abb9fd5e2dd63bdc6e58025e37927c2"
                base = f"https://raw.githubusercontent.com/recursivenomad/ki-lime-pi-to-go/{revision}/"
                model_source = acquire_url(base + "Module_RaspberryPi_Pico.3dshapes/RaspberryPi_Pico_H.wrl", revision, SOURCES / f"{package_id}-{index}.wrl", args.download)
                notice = acquire_url(base + "LICENSE.txt", revision, SOURCES / "pico-LICENSE.txt", args.download)
                if notice not in notices:
                    notices.append(notice)
                model_license, attribution = "MIT-0 OR CC0-1.0", "Peter S. Hollander / Ki-Lime Pi Pico"
            elif kind == "arduino_nano":
                revision = "bbae574b9f01445f94c4b670fe42c8b0b0312928"
                base = f"https://raw.githubusercontent.com/g200kg/kicad-lib-arduino/{revision}/"
                x3d = SOURCES / f"{package_id}-{index}.x3d"
                model_source = acquire_url(base + "Arduino.3dshapes/arduino_nano.x3d", revision, x3d, args.download)
                subprocess.run([sys.executable, str(CLIENT / "scripts/x3d_to_vrml.py"), str(x3d), str(SOURCES / f"{package_id}-{index}.wrl")], check=True)
                model_source["converted_path"] = f"sources/{package_id}-{index}.wrl"
                model_source["converted_sha256"] = hashlib.sha256((SOURCES / f"{package_id}-{index}.wrl").read_bytes()).hexdigest()
                notice = acquire_url(base + "LICENSE", revision, SOURCES / "nano-LICENSE", args.download)
                if notice not in notices:
                    notices.append(notice)
                model_license, attribution = "CC0-1.0", "g200kg / kicad-lib-arduino"
            else:
                model_source = acquire("kicad-packages3D", MODEL_REV, path, SOURCES / f"{package_id}-{index}.wrl", args.download)
            models.append({"id": f"{package_id}-{index}", "source": model_source,
                           "translation_mm": model.translation_mm, "rotation_deg": model.rotation_deg, "scale": model.scale,
                           "license": model_license, "attribution": attribution})
            if kind == "screw_terminal_2":
                models[-1].update(id=f"{package_id}-model-v2-{index}", version=2, normalization="phoenix-mkds-pin-section",
                    attribution="KiCad library contributors; pin section normalized to Phoenix Contact 1715721 published dimensions",
                    dimension_reference={"url": "https://www.phoenixcontact.com/en-us/products/printed-circuit-board-terminal-mkds-15-2-508-1715721", "pin_mm": [0.9, 0.9], "drill_mm": 1.3, "verified_on": "2026-10-17"})
        if not models:
            raise ValueError(f"{kind}: no visible upstream model")
        packages.append({"id": package_id, "generic_type": kind, "library_id": f"{library}:{name}", "footprint": payload,
                         "footprint_source": footprint_source, "models": models, "pin_names": symbol_pins.get(kind, {}), "pin_types": symbol_types.get(kind, {}),
                         "license": LICENSE, "attribution": "KiCad library contributors", "symbol_source": symbol_source if kind in symbol_pins else None})
        print(f"Normalized {kind}: {len(payload['pads'])} pads, {len(payload['graphics'])} graphics, {len(models)} models")
    from esp32_package import build_esp32_package
    esp32, esp32_notice = build_esp32_package(assets=ASSETS, client=CLIENT, namespace=NAMESPACE,
        model_revision=MODEL_REV, download=args.download, acquire_url=acquire_url)
    packages.append(esp32)
    notices.append(esp32_notice)
    (ASSETS / "manifest.json").write_text(json.dumps({"version": 1, "catalog_version": 4, "license_notices": notices, "packages": packages}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
