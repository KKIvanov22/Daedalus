import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function POST(request: NextRequest, context: RouteContext<"/api/projects/[projectId]/files/[fileId]/download-url">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { projectId, fileId } = await context.params; const response = NextResponse.json({});
  try { const upstream = await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(fileId)}/download-url`, { method: "POST" }, response); return NextResponse.json(await upstream.json(), { headers: response.headers }); } catch (error) { return apiError(error, response); }
}
