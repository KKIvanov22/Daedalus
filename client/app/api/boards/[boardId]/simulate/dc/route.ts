import { NextRequest, NextResponse } from "next/server";

import { apiError, assertSameOrigin } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ boardId: string }> },
) {
  if (!assertSameOrigin(request))
    return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { boardId } = await context.params;
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch(
      `/boards/${encodeURIComponent(boardId)}/simulate/dc`,
      { method: "POST" },
      response,
    );
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { headers: response.headers });
  } catch (error) {
    return apiError(error, response);
  }
}
