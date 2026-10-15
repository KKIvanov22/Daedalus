import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin, readJsonObject } from "@/lib/http";
import { MAX_COMMIT_BODY_BYTES } from "@/lib/editor-request-limits";
import { authorizedBackendFetch } from "@/lib/session";

export async function POST(request: NextRequest, context: RouteContext<"/api/boards/[boardId]/commits">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { boardId } = await context.params;
  const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request, MAX_COMMIT_BODY_BYTES);
    const upstream = await authorizedBackendFetch(`/boards/${encodeURIComponent(boardId)}/commits`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { status: 201, headers: response.headers });
  } catch (error) { return apiError(error, response); }
}
