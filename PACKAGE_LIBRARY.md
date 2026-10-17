# PCB package library

Application code remains GPLv3. Bundled library data retains its own license.
KiCad footprints/models use CC BY-SA 4.0 with the KiCad libraries exception;
Pico geometry by Peter S. Hollander uses MIT-0 OR CC0-1.0; the Nano model by
g200kg uses CC0-1.0. Full upstream notices are vendored with their source data
and served from `/models/packages/LICENSE-*.txt`. Source attribution and URLs
remain attached to every normalized package and model.

The traditional DOIT ESP32 DevKit V1 (30-pin Micro-USB) uses Victor Lamoine's
BSD-3-Clause-Attribution footprint, symbol, carrier STEP and assembly placements
from commit `e84c10c9491734bed2a19f77f78623b51d31aa94`, together with pinned
KiCad component models. This product includes software developed by Victor Lamoine.
The original sources and complete license are included and the converted model
retains that acknowledgment. The model contains all 30 declared assembly parts;
it is not the USB-C CH340 or 38-pin variant. All 19 physical starter packages now
have bundled footprints and models. Voltage-source and ground simulation symbols
remain abstract electrical objects.

The ESP32 package preserves 25.4 mm row spacing and 2.54 mm pitch. The original
0.762 mm host drill would not fit the model's 0.64 mm square header pins, so the
normalized package uses 1.0 mm drills with the source's 1.524 mm pads. Build
validation measures all 30 model leads against their pad centers and drills.
The module's own mounting holes are graphics in the host footprint, not extra
drills in the host board. The original pin map includes GPIO13 and GPIO15;
the earlier placeholder's GPIO0 and extra ground pin were incorrect. Existing
boards require an explicit terminal mapping review to adopt this package.

The authoritative manifest and original sources live under
`server/src/server/assets/packages/`. The manifest pins KiCad library release
9.0.0 and exact third-party commits. Source hashes are checked by backend tests.
Converted models and a copy of the manifest live in
`client/public/models/packages/`; the small client asset index restricts runtime
model loading. Production builds validate model hashes, bounds, license notices,
self-contained buffers, and asset size/triangle budgets.

The 3D runtime batches equivalent opaque CAD faces once before caching them.
Component clones share immutable geometry and materials; transparent faces stay
separate for depth sorting. Tests compare triangle counts and bounds across all
19 source models and verify reflected triangle winding. The ESP32 drops from
3,495 render meshes to 13, and Pico from 912 to 41. Solder mask is rendered as the
board's cap material, with camera depth precision adjusted to orbit distance,
to avoid overlapping surface artifacts. Source GLB bytes and versioned URLs are
unchanged by runtime batching.

Rebuild from vendored sources, without network access:

```powershell
cd server
uv run python tools/sync_package_library.py
cd ../client
npm run normalize:package-assets
npm run validate:package-assets
```

Only an intentional upstream refresh uses `--download` on the Python command.
Review pin mappings, source licenses, dimensions, and rendered alignment before
committing regenerated sources and binaries. The Python normalization and GLB
conversion steps must both run: conversion adds runtime descriptors to both
manifest copies. KiCad WRL coordinates are normalized from 0.1 inch units to
millimetres and reflected into the editor's downward Y axis. Model attachments
retain the corresponding transformed offsets and rotations.

The ESP32 assembly builder retains KiCad's model transform order and negative
source rotation angles. Its carrier STEP is tessellated with Open CASCADE at
0.02 mm linear and 0.2 rad angular deflection, with an explicit black PCB
material. The original STEP has two unresolved presentation references; its
transferred solid passes Open CASCADE's topology check. The vendored carrier
WRL permits ordinary offline normalization without a CAD runtime. To rebuild
that intermediate from STEP, run the following from the repository root:

```powershell
uv run --no-project --python 3.11 --with cadquery-ocp==7.8.1.1 python client/scripts/step_to_vrml.py server/src/server/assets/packages/sources/esp32-doit-v1/carrier.step server/src/server/assets/packages/sources/esp32-doit-v1/carrier.wrl
```

Then run the ordinary Python and JavaScript normalization commands above.

New native boards receive immutable version 3 definitions. Version 3 corrects
KiCad's counterclockwise pad/text angles into the editor's coordinate convention;
version 2 boards retain their saved geometry and can use the explicit package
upgrade review. An archived version 2 manifest keeps already-created upgrade
operations replayable across deployment updates. Deserializing a saved
board never substitutes its definitions. Standard packages use the KiCad origin,
which is often pad 1. LED logical pin 1 remains anode and maps explicitly to
physical pad 2. Pico/Nano electrical labels follow the pinned KiCad symbols;
the earlier placeholder pin numbering must be reviewed when upgrading a board.
The TO-92 and TO-220 packages are generic mechanical packages: users must verify
the selected device's pinout before fabrication.

KiCad board imports use the same bounded footprint parser and retain embedded
geometry rather than replacing it by library name. Pad and text angles are
converted from KiCad's absolute board orientation; bottom geometry is unmirrored
before the canonical component transform. Declared 3D references resolve only
against actual bundled source paths. Unknown models and nonzero model rotations
produce import warnings and a footprint fallback; paths never trigger filesystem
reads or network requests. Unsupported copper shapes and slotted/offset drills
are rejected. Explicit board thickness is retained for 3D mounting alignment.

The source distributions include the original editable footprint and WRL/X3D
files. Converted GLBs are modified distributions of those assets; preserving
them separately from application code does not remove their license obligations.
