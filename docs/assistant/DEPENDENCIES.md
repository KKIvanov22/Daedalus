# Dependency security verification

The PDF parser requires `pypdf>=6.21.4,<7`, frozen to 6.21.4 in `server/uv.lock`. This includes the publisher's [EOF/trailer-loop fix](https://github.com/py-pdf/pypdf/security/advisories/GHSA-5849-834g-hvw5) (patched in 6.21.4) and [strict-mode exception-memory fix](https://github.com/py-pdf/pypdf/security/advisories/GHSA-4vqv-7265-gm2w) (patched in 6.21.3). Kernel/resource isolation remains enforced as described in PARSING.md. Adding this dependency changed no existing locked dependency version.

Reviewed on 2026-11-03. This records the current dependency findings; it does not close the remaining implementation or deployment audit.

The client pins Next.js and `eslint-config-next` to `16.4.4`. The previous `16.3.8` pin fell within the affected range for the publisher's [image optimization advisory](https://github.com/vercel/next.js/security/advisories/GHSA-2464-fhr4-w9xw), [typed-array cache advisory](https://github.com/vercel/next.js/security/advisories/GHSA-673q-mjm6-r5xr) and [Server Actions availability advisory](https://github.com/vercel/next.js/security/advisories/GHSA-p3m5-59mp-jv5r). Their patched 16.x release starts at `16.4.1`. The manifest and lockfile retain matching framework/lint versions and React 19 compatibility.

The development-only Zod dependency is updated from `4.5.4` to `4.6.7`, within its consumers' declared `^3.25.0 || ^4.0.0` range, addressing the [collection-validation advisory](https://github.com/advisories/GHSA-mrhx-c7xc-m3w5). No major-version override or audit suppression is used.

The production audit reports zero advisories. The full development graph still reports 16 moderate entries rooted in [minimatch's glob-part amplification advisory](https://github.com/isaacs/minimatch/security/advisories/GHSA-g3hv-75wg-m249). Consumers declare older minimatch API ranges; resolve these through compatible upstream updates or a verified tooling migration. This remains an A12 task. The scanner's suggested downgrades of ESLint/framework configuration are not a validated solution.

Reproduce from `client`:

```powershell
npm.cmd audit --omit=dev
npm.cmd audit
npm.cmd run lint
npm.cmd test
node node_modules/typescript/bin/tsc --noEmit
```

Full lint, TypeScript, 133 client tests and the production Docker build passed with the updated framework. The real authenticated document gateway workflow passed in 9.2 seconds on the deployed 16.4.4 image, including exact PDF hash/MIME/attachment headers and ownership/origin rejection. Further workflow identities are recorded in `TICKETS.md`. Audit databases change over time; a historical clean production audit is not a substitute for checking the exact release lockfile again.
