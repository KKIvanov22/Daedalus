import { NextResponse } from "next/server";

import type { ProjectComponentDefinitionVersion } from "@/lib/contracts";
import { apiError } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET(_: Request, context: RouteContext<"/api/projects/[projectId]/component-definitions">) {
  const { projectId } = await context.params;
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch(`/projects/${encodeURIComponent(projectId)}/component-definitions`, { method: "GET" }, response);
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json(await upstream.json() as ProjectComponentDefinitionVersion[], { headers: response.headers });
  } catch (error) {
    return apiError(error);
  }
}
