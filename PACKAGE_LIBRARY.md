# PCB package library

Application code remains GPLv3. Bundled library data retains its own license.
KiCad footprints/models use CC BY-SA 4.0 with the KiCad libraries exception;
Pico geometry by Peter S. Hollander uses MIT-0 OR CC0-1.0; the Nano model by
g200kg uses CC0-1.0. Full upstream notices are vendored with their source data
and served from `/models/packages/LICENSE-*.txt`. Source attribution and URLs
remain attached to every normalized package and model.

The authoritative manifest and original sources live under
`server/src/server/assets/packages/`. The manifest pins KiCad library release
9.0.0 and exact third-party commits. Source hashes are checked by backend tests.
Converted models and a copy of the manifest live in
`client/public/models/packages/`; the small client asset index restricts runtime
model loading. Production builds validate model hashes, bounds, license notices,
self-contained buffers, and asset size/triangle budgets.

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
