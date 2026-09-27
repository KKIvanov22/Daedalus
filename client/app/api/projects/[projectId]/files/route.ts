import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin, readJsonObject, stringField } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET(_request: Request, context: RouteContext<"/api/projects/[projectId]/files">) {
  const { projectId } = await context.params; const response = NextResponse.json({});
  try { const upstream = await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/files`, { method: "GET" }, response); return NextResponse.json(await upstream.json(), { headers: response.headers }); } catch (error) { return apiError(error, response); }
}

export async function POST(request: NextRequest, context: RouteContext<"/api/projects/[projectId]/files">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { projectId } = await context.params; const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request);
    const sizeBytes = payload.size_bytes;
    if (typeof sizeBytes !== "number" || !Number.isSafeInteger(sizeBytes) || sizeBytes < 1) return NextResponse.json({ error: "File size must be a positive integer." }, { status: 422 });
    const upstream = await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/files/upload-url`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename: stringField(payload.filename, "Filename", 1, 255), content_type: stringField(payload.content_type, "Content type", 1, 255), size_bytes: sizeBytes }) }, response);
    return NextResponse.json(await upstream.json(), { status: 201, headers: response.headers });
  } catch (error) { return apiError(error, response); }
}
