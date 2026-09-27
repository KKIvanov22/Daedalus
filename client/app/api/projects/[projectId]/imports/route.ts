import { NextRequest, NextResponse } from "next/server";
import { BackendError } from "@/lib/backend";
import { apiError, assertSameOrigin } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";
const MAX_BYTES = 25 * 1024 * 1024;
const SAFE_FILENAME = /^[^/\\\0]{1,255}\.kicad_pcb$/i;
export async function POST(request: NextRequest, context: RouteContext<"/api/projects/[projectId]/imports">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { projectId } = await context.params; const filename = request.headers.get("x-source-filename")?.trim() ?? "";
  if (!SAFE_FILENAME.test(filename)) return NextResponse.json({ error: "Select a safely named .kicad_pcb file." }, { status: 422 });
  const length = Number(request.headers.get("content-length")); if (Number.isFinite(length) && length > MAX_BYTES) return NextResponse.json({ error: "Import exceeds the 25 MiB limit." }, { status: 413 });
  const response = NextResponse.json({});
  try { const payload = await request.arrayBuffer(); if (payload.byteLength === 0 || payload.byteLength > MAX_BYTES) throw new BackendError("Import must be between 1 byte and 25 MiB.", 413); const upstream = await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/imports`, { method: "POST", headers: { "Content-Type": "application/octet-stream", "X-Source-Filename": filename }, body: payload }, response); response.headers.set("Cache-Control", "no-store"); return NextResponse.json(await upstream.json(), { status: 201, headers: response.headers }); } catch (error) { return apiError(error, response); }
}
