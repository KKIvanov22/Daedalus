This is a [Next.js](https://nextjs.org) project bootstrapped with [`create-next-app`](https://nextjs.org/docs/app/api-reference/cli/create-next-app).

## Session safety and regression checks

The workspace requires a current browser with Web Locks and local storage, served over HTTPS (loopback HTTP is supported for development). Tokens stay in HttpOnly cookies. Ordinary API handlers never rotate cookies; the browser coordinates session renewal across tabs through `/api/auth/session`. Healthy requests share a lock and remain concurrent. Renewal, login, and logout hold an exclusive lock. A non-secret generation marker prevents queued operations from crossing a login/logout boundary. This coordination is not an authorization boundary: every backend operation still verifies the access token and resource ownership.

Run `npm test`, `npm run lint`, and `npx tsc --noEmit` before committing. With the local Docker stack running, `npm run test:session` exercises expiry, concurrent renewal, replay rejection, and logout through the real API. It creates one isolated QA account per run and never prints or stores its credentials. It refuses non-loopback targets.

With Google Chrome installed and the same local stack running, `npm run test:e2e` exercises settings persistence, editor undo/redo and save/reload, canvas routing and erasing, two-context conflict recovery, and narrow-screen reachability in a real browser. It creates isolated QA accounts and boards, refuses non-loopback targets, and retains a trace and screenshot only when a test fails. Override the local origin with `PCB_E2E_ORIGIN` if the stack uses another loopback port.

For a browser expiry regression, run `node scripts/session-test-proxy.mjs` in an interactive terminal. Open `http://127.0.0.2:3100` and sign into a QA account. This loopback-only proxy gives access cookies a two-second lifetime without changing backend TTLs or the regular app's cookies. Open two tabs, wait at least three seconds, reload both, and verify the board, settings, and validation still work. Sign out in one tab and verify the other cannot save under the ended session. Type `q` in the proxy terminal to stop it. Never deploy this test proxy.

## Getting Started

First, run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Learn More

To learn more about Next.js, take a look at the following resources:

- [Next.js Documentation](https://nextjs.org/docs) - learn about Next.js features and API.
- [Learn Next.js](https://nextjs.org/learn) - an interactive Next.js tutorial.

You can check out [the Next.js GitHub repository](https://github.com/vercel/next.js) - your feedback and contributions are welcome!

## Deploy on Vercel

The easiest way to deploy your Next.js app is to use the [Vercel Platform](https://vercel.com/new?utm_medium=default-template&filter=next.js&utm_source=create-next-app&utm_campaign=create-next-app-readme) from the creators of Next.js.

Check out our [Next.js deployment documentation](https://nextjs.org/docs/app/building-your-application/deploying) for more details.
