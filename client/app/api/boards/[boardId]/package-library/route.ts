import { NextResponse } from "next/server";
import { apiError } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET(_request: Request, context: RouteContext<"/api/boards/[boardId]/package-library">) {
  const { boardId } = await context.params;
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch(`/boards/${encodeURIComponent(boardId)}/package-library`, { method: "GET" }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { headers: response.headers });
  } catch (error) { return apiError(error, response); }
}
