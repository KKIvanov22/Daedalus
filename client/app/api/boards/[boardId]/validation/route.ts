import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function POST(request: NextRequest, context: RouteContext<"/api/boards/[boardId]/validation">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { boardId } = await context.params; const response = NextResponse.json({});
  try { const upstream = await authorizedBackendFetch(`/boards/${encodeURIComponent(boardId)}/validate`, { method: "POST" }, response); response.headers.set("Cache-Control", "no-store"); return NextResponse.json(await upstream.json(), { status: 202, headers: response.headers }); } catch (error) { return apiError(error, response); }
}
