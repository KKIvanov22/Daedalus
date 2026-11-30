# Dependency security verification

The PDF parser requires `pypdf>=6.21.4,<7`, frozen to 6.21.4 in `server/uv.lock`. This includes the publisher's [EOF/trailer-loop fix](https://github.com/py-pdf/pypdf/security/advisories/GHSA-5849-834g-hvw5) (patched in 6.21.4) and [strict-mode exception-memory fix](https://github.com/py-pdf/pypdf/security/advisories/GHSA-4vqv-7265-gm2w) (patched in 6.21.3). Kernel/resource isolation remains enforced as described in PARSING.md. Adding this dependency changed no existing locked dependency version.

Client lockfile reviewed on 2026-11-27. This section records the client lockfile findings. The broader implementation/deployment audit remains open; the server Python project-environment release audit is documented below.

The client pins Next.js and `eslint-config-next` to `16.4.6`, retaining React/React DOM `19.2.8` and ESLint 9. The matching patch update addresses the new findings affecting `16.4.4`: [root params through unstable_cache](https://github.com/vercel/next.js/security/advisories/GHSA-mfr8-8qww-v76h), [nested cache stream metadata](https://github.com/vercel/next.js/security/advisories/GHSA-vc7v-qv4w-wrv8), [SVG rejection bypass](https://github.com/vercel/next.js/security/advisories/GHSA-7qx7-33qx-rqx2), [Edge HttpOnly-cookie exposure](https://github.com/vercel/next.js/security/advisories/GHSA-f3mh-rxg3-f5g2), [cross-client forwarded responses](https://github.com/vercel/next.js/security/advisories/GHSA-pc58-hwjq-p385), [binary cache arguments](https://github.com/vercel/next.js/security/advisories/GHSA-rhh4-g77r-r9qj), and [placeholder route params in cached shells](https://github.com/vercel/next.js/security/advisories/GHSA-vvgp-ww4w-46vf). See the publisher's [16.4.6 release](https://github.com/vercel/next.js/releases/tag/v16.4.6). The patch retains the existing Next.js 16 build and React APIs.

The development-only Zod dependency is updated from `4.5.4` to `4.6.7`, within its consumers' declared `^3.25.0 || ^4.0.0` range, addressing the [collection-validation advisory](https://github.com/advisories/GHSA-mrhx-c7xc-m3w5). No major-version override or audit suppression is used.

Both the production audit and full development audit report zero advisories against the reviewed lockfile. The fresh pre-update scan reported eight moderate package entries, including the framework findings and the TypeScript ESLint chain to [minimatch's glob-part amplification advisory](https://github.com/isaacs/minimatch/security/advisories/GHSA-g3hv-75wg-m249). A compatible update within the existing `typescript-eslint` range resolves to `8.74.0`; its parser explicitly declares `minimatch ^11.0.1` and locks `11.0.9`. Existing consumers of the distinct minimatch 3 API remain on that supported range. There is no cross-major override, audit suppression, forced dependency resolution or framework/linter downgrade.

Reproduce from `client`:

```powershell
npm.cmd audit --omit=dev
npm.cmd audit
npm.cmd run lint
npm.cmd test
node node_modules/typescript/bin/tsc --noEmit
```

Full lint, TypeScript, all 165 client tests and the production Docker build pass with 16.4.6. The running image is `c477b7346fa29b892ecda677adcd38b6633907676a89cdfa3df4ecdf4ee9cb88`; its ordinary `npm ci` build/runtime installation also reports no advisories. All ten real Chrome cases pass: five review/recovery/logout/dirty-state cases (2.1 minutes), three source-turn cancellation/delayed-delivery/commit-after-erasure cases (57.7 seconds), one calculation review/reuse/undo case (55.0 seconds), and one actual PDF retrieval/private-archive/download gateway case (7.0 seconds). No inference ran. The [release verification record](evaluations/client-release-20261127.json) binds both clean audits, test reports and the actual running framework to the exact manifest/lockfile hashes. See `TICKETS.md` for workflow identities. Audit databases change over time; release verification must check the exact lockfile again.


## Server production environments

On 2026-11-30, the frozen production lock was rechecked with the installed project virtual environment in every one of the eight Compose services built from `server/`. Each runtime matched all 54 registry packages selected from the exact marker-aware `uv export`; the local editable `server` project was verified separately. A hash-required PyPA `pip-audit` scan with dependency resolution disabled reported zero known vulnerabilities. The run rechecked container identities, installed inventories, manifests and locks after scanning so a concurrent deployment could not produce a mixed snapshot. Its [retained report, exact inventories, hashed audit input and raw scanner result](evaluations/python-release-20261130/report.json) record the evidence (report SHA-256 `4313aca7552e41af70dc4bebd941dc578b3cf9890c7c72852fe103c9781528e7`). The service image digests match the images used by the Nov 27 sealed build and env-exclusion probe.

The scan found two high-severity `dnspython` advisories in the prior deployed `2.8.0`: [CVE-2026-114605](https://github.com/rthalley/dnspython/security/advisories/GHSA-45c3-73f7-pv4m) and [CVE-2026-128089](https://github.com/rthalley/dnspython/security/advisories/GHSA-vvf4-9x63-8xvv). The frozen production floor now selects `2.9.2`, which includes both fixes. The audit implementation uses only the Python standard library inside inspected containers; its pinned, hash-locked `pip-audit`, `packaging` and YAML tooling run in an isolated `uv` script environment. It rejects incomplete runtime discovery, marker/export drift, changed source bytes, direct/unhashed registry inputs, scanner skips and partial output instead of reporting a partial scan as clean.

The Nov 27 sealed build has `.env.*` excluded from all eight server Git/Docker build contexts while `.env.example` remains available. A nonsecret sentinel probe confirmed that neither an actual environment file nor its variant entered the build and that the example remained present. The result, bound to the exact image and ignore-policy hashes and reconfirmed on Nov 30, is retained in [build-context-exclusion.json](evaluations/python-release-20261130/build-context-exclusion.json). On Nov 30, the isolated networkless/read-only ngspice engine checks (including truthful non-convergence, budgets and process cancellation), API operating-point/DC/AC/transient jobs and the real document parsing and proposal-calculation browser workflows passed against those same release images; workflow identities and outcomes are in [production-workflows.json](evaluations/python-release-20261130/production-workflows.json). One conditional parser-browser case was skipped in each invocation and is recorded as such.

Reproduce the host-orchestrated production audit from the repository root into a fresh output directory:

```powershell
uv run --frozen --script server/tools/verify_python_dependencies.py --output-dir client/test-results/python-release-audit
```

The scan covers installed project-venv registry distributions only. It does not audit the base OS packages, Python interpreter, global build tools or other non-Python container contents; a broader image/deployment audit remains open in `TICKETS.md`. The Nov 30 run used the actual running production containers and images.
