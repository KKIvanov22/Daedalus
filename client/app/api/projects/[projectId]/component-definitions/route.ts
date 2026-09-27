import { NextRequest, NextResponse } from "next/server";

import type { ProjectComponentDefinitionVersion } from "@/lib/contracts";
import { apiError, assertSameOrigin, readJsonObject } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET(
  _: Request,
  context: RouteContext<"/api/projects/[projectId]/component-definitions">,
) {
  const { projectId } = await context.params;
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch(
      `/projects/${encodeURIComponent(projectId)}/component-definitions`,
      { method: "GET" },
      response,
    );
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(
      (await upstream.json()) as ProjectComponentDefinitionVersion[],
      { headers: response.headers },
    );
  } catch (error) {
    return apiError(error, response);
  }
}

export async function POST(
  request: NextRequest,
  context: RouteContext<"/api/projects/[projectId]/component-definitions">,
) {
  if (!assertSameOrigin(request))
    return NextResponse.json(
      { error: "Invalid request origin." },
      { status: 403 },
    );
  const { projectId } = await context.params;
  const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request);
    const upstream = await authorizedBackendFetch(
      `/projects/${encodeURIComponent(projectId)}/component-definitions`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
      response,
    );
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json(), {
      status: 201,
      headers: response.headers,
    });
  } catch (error) {
    return apiError(error, response);
  }
}
