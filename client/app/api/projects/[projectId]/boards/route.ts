import { NextRequest, NextResponse } from "next/server";

import { BackendError } from "@/lib/backend";
import { apiError, assertSameOrigin, readJsonObject, stringField } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

function dimension(value: unknown, field: string) {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1_000_000 || value > 1_000_000_000) throw new BackendError(`${field} must be between 1 mm and 1 m.`, 400);
  return value;
}

export async function POST(request: NextRequest, context: RouteContext<"/api/projects/[projectId]/boards">) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { projectId } = await context.params;
  const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request);
    const upstream = await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/boards`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: stringField(payload.name, "Board name", 1, 160), template: "two_layer_rectangular", width_nm: dimension(payload.width_nm, "Width"), height_nm: dimension(payload.height_nm, "Height") }) }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), { status: 201, headers: response.headers });
  } catch (error) { return apiError(error, response); }
}
