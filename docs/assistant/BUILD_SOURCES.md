# UI stylesheet source boundary

The global stylesheet explicitly registers production TS/TSX in `app`, `components` and `lib` as Tailwind sources. Test files are excluded. CAD meshes, manifests, browser traces, scripts and generated output are data/build artifacts, not UI class definitions. All existing custom styles, asset validation and runtime assets remain part of the normal application build.

This uses Tailwind's documented [explicit source registration](https://tailwindcss.com/docs/detecting-classes-in-source-files#disabling-automatic-detection). Register another production source directory when introducing UI classes outside these directories; keep class names statically detectable. Do not add model data, user document text or generated output as stylesheet sources.

`lib/css-sources.test.mts` runs the actual installed PostCSS/Tailwind compiler against the actual stylesheet. It checks the emitted dependency paths, rejects non-UI/test/generated sources, verifies every production TS/TSX file in the registered UI directories is covered and confirms used utilities are generated. It is included in `npm test`; no mock compiler or duplicated stylesheet parser is used.

## Investigation and verification — 2026-11-03

The deployed build-stage snapshot with Tailwind 4.3.3 was examined in a network-disabled, read-only Docker container. Its default `/app/**/*` scanner selected 232 files, including 37 files under `public` (19,978,173 bytes) and two raw VRML meshes under `assets` (3,063,590 bytes). GLB models and asset manifests were being treated as candidate text. Generated `.next` files were not selected in that snapshot.

Compiling the original stylesheet with the installed PostCSS plugin, optimization enabled, two CPUs and a 1 GiB memory limit was OOM-killed after about 14.7 seconds. Docker independently reported `OOMKilled: true` and exit code 137. The bounded diagnostic container was removed after inspection. This was a declared resource comparison, not a successful application test.

The same compiler/image with only the stylesheet source registration changed completed in 185 ms, peaked at 97,248 KiB RSS and produced 45,335 bytes of CSS with 118 dependency messages. The production build then compiled successfully in 2.3 seconds and completed its full build step in 13.9 seconds, including asset validation and TypeScript. No bundler fallback, dependency change, deadline increase, class safelist or asset removal was used.

All 134 frontend tests, full lint and TypeScript passed. Production Docker/browser verification is recorded in `TICKETS.md`. Earlier 510.6-second PostCSS IPC and overlapping browser timeouts remain historical failures, not passing evidence. The reproduced excessive source scanning explains the pathological CSS resource use; this does not assert that unrelated future build failures are impossible.

Recheck from `client`:

```powershell
node --experimental-strip-types --test lib/css-sources.test.mts
npm.cmd run lint
npx.cmd tsc --noEmit
npm.cmd test
```

Build/deploy from the repository root and run real browser workflows after the build finishes:

```powershell
docker compose build client
docker compose up -d --no-deps client
```
