import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin, readJsonObject, stringField } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET(_request: Request, context: RouteContext<"/api/boards/[boardId]">) {
  const { boardId } = await context.params;
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch(`/boards/${encodeURIComponent(boardId)}`, { method: "GET" }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { headers: response.headers });
  } catch (error) { return apiError(error, response); }
}

export async function PATCH(request: NextRequest, context: RouteContext<"/api/boards/[boardId]">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { boardId } = await context.params;
  const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request);
    const upstream = await authorizedBackendFetch(`/boards/${encodeURIComponent(boardId)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: stringField(payload.name, "Board name", 1, 160) }) }, response);
    return NextResponse.json(await upstream.json(), { headers: response.headers });
  } catch (error) { return apiError(error, response); }
}

export async function DELETE(request: NextRequest, context: RouteContext<"/api/boards/[boardId]">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { boardId } = await context.params;
  const response = NextResponse.json({});
  try {
    await authorizedBackendFetch(`/boards/${encodeURIComponent(boardId)}`, { method: "DELETE" }, response);
    return new NextResponse(null, { status: 202, headers: response.headers });
  } catch (error) { return apiError(error, response); }
}
