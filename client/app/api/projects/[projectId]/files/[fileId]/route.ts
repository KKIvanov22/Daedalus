import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function DELETE(request: NextRequest, context: RouteContext<"/api/projects/[projectId]/files/[fileId]">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { projectId, fileId } = await context.params; const response = NextResponse.json({});
  try { await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(fileId)}`, { method: "DELETE" }, response); return new NextResponse(null, { status: 202, headers: response.headers }); } catch (error) { return apiError(error, response); }
}
