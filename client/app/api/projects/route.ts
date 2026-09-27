import { NextRequest, NextResponse } from "next/server";

import { BackendError } from "@/lib/backend";
import type { Project } from "@/lib/contracts";
import { apiError, assertSameOrigin, readJsonObject, stringField } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";

export async function GET() {
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch("/projects", { method: "GET" }, response);
    const projects = (await upstream.json()) as Project[];
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json({ projects }, { headers: response.headers });
  } catch (error) {
    return apiError(error, response);
  }
}

export async function POST(request: NextRequest) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });

  const response = NextResponse.json({});
  try {
    const payload = await readJsonObject(request);
    const name = stringField(payload.name, "Project name", 1, 200);
    const description = typeof payload.description === "string" ? payload.description.trim() : "";
    if (description.length > 10_000) throw new BackendError("Description must not exceed 10000 characters.", 400);

    const upstream = await authorizedBackendFetch(
      "/projects",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description }),
      },
      response,
    );
    const project = (await upstream.json()) as Project;
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json({ project }, { status: 201, headers: response.headers });
  } catch (error) {
    return apiError(error, response);
  }
}
