import { randomBytes, randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

test("owned document source, audit and private PDF survive the real browser gateway", async ({ page, browser }) => {
  test.skip(!process.env.PCB_E2E_DOCUMENT_GATEWAY, "Use verify_document_jobs.py --browser to create real owned retrieval evidence.");
  const fixture = JSON.parse(process.env.PCB_E2E_DOCUMENT_GATEWAY!) as { board_id: string; project_id: string; document_id: string; sha256: string; size_bytes: number; source_id: string; email: string; password: string };
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  const login = await page.request.post("/api/auth/login", { headers, data: { email: fixture.email, password: fixture.password, cookie_consent: true } });
  expect(login.status()).toBe(200);
  await page.goto(`/projects/${fixture.project_id}/boards/${fixture.board_id}`);
  await expect(page.locator("canvas").first()).toBeVisible();
  const result = await page.evaluate(async ({ board_id, document_id }) => {
    const sources = await fetch(`/api/assistant/boards/${board_id}/document-sources`);
    const registry = await sources.json();
    const listing = await fetch(`/api/assistant/boards/${board_id}/documents?limit=1`);
    const list = await listing.json();
    const detailResponse = await fetch(`/api/assistant/documents/${document_id}`);
    const detail = await detailResponse.json();
    const auditResponse = await fetch(`/api/assistant/documents/${document_id}/events`);
    const audit = await auditResponse.json();
    const artifact = await fetch(`/api/assistant/documents/${document_id}/artifact`);
    const body = await artifact.arrayBuffer();
    const sha256 = [...new Uint8Array(await crypto.subtle.digest("SHA-256", body))].map(value => value.toString(16).padStart(2, "0")).join("");
    return { statuses: [sources.status, listing.status, detailResponse.status, auditResponse.status, artifact.status], registry, list, detail, audit,
      artifact: { sha256, size_bytes: body.byteLength, type: artifact.headers.get("content-type"), disposition: artifact.headers.get("content-disposition"), cache: artifact.headers.get("cache-control"), nosniff: artifact.headers.get("x-content-type-options"), etag: artifact.headers.get("etag") } };
  }, fixture);
  expect(result.statuses).toEqual([200, 200, 200, 200, 200]);
  expect(result.registry.ready).toBe(true);
  expect(result.registry.sources.some((row: { source_id: string }) => row.source_id === fixture.source_id)).toBe(true);
  expect(result.detail.receipt.status).toBe("unparsed");
  expect(result.detail.document_id).toBe(fixture.document_id);
  expect(result.detail.receipt.sha256).toBe(fixture.sha256);
  expect(result.list.documents[0].document_id).toBe(fixture.document_id);
  expect(result.list.documents[0].receipt).toEqual({});
  expect(result.audit.events.map((row: { type: string }) => row.type)).toEqual(["queued", "started", "completed"]);
  expect(result.artifact.sha256).toBe(fixture.sha256);
  expect(result.artifact.size_bytes).toBe(fixture.size_bytes);
  expect(result.artifact.type).toBe("application/pdf");
  expect(result.artifact.disposition).toBe(`attachment; filename="datasheet-${fixture.document_id}.pdf"`);
  expect(result.artifact.cache).toBe("no-store"); expect(result.artifact.nosniff).toBe("nosniff");
  expect(result.artifact.etag).toBe(`"${fixture.sha256}"`);
  expect((await page.request.get(`/api/assistant/documents/${fixture.document_id}/artifact`, { headers: { Origin: "https://untrusted.example" } })).status()).toBe(403);
  expect((await page.request.post(`/api/assistant/documents/${fixture.document_id}/artifact`, { headers, data: {} })).status()).toBe(404);
  expect((await page.request.post(`/api/assistant/boards/${fixture.board_id}/documents`, { headers, data: { client_request_id: randomUUID(), source_id: fixture.source_id, url: "x".repeat(128*1024) } })).status()).toBe(413);

  const foreign = await browser.newContext();
  try {
    const suffix = randomUUID().replaceAll("-", "");
    expect((await foreign.request.post(origin+"/api/auth/register", { headers, data: { email: `document-foreign-${suffix}@example.com`, username: `doc_${suffix.slice(0, 20)}`, display_name: "Foreign document QA", password: randomBytes(32).toString("base64url"), cookie_consent: true } })).status()).toBe(201);
    for (const suffix of ["", "/artifact", "/events"]) {
      const denied = await foreign.request.get(`${origin}/api/assistant/documents/${fixture.document_id}${suffix}`, { headers });
      expect(denied.status()).toBe(404);
      expect(denied.headers()["content-type"]).toContain("application/json");
    }
    expect((await foreign.request.get(`${origin}/api/assistant/boards/${fixture.board_id}/document-sources`, { headers })).status()).toBe(404);
  } finally { await foreign.close(); }
  await test.info().attach("document-gateway", { body: JSON.stringify({ board_id: fixture.board_id, document_id: fixture.document_id, artifact: result.artifact, verifiedSpecifications: false, inferenceUsed: false }), contentType: "application/json" });
});
