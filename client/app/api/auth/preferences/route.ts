import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin, readJsonObject } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET() {
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch("/auth/preferences", { method: "GET" }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { headers: response.headers });
  } catch (error) { return apiError(error, response); }
}

export async function PATCH(request: NextRequest) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request);
    const upstream = await authorizedBackendFetch("/auth/preferences", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { headers: response.headers });
  } catch (error) { return apiError(error, response); }
}
