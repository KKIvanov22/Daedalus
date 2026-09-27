import { NextResponse } from "next/server";

import { apiError } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";
import type { User } from "@/lib/contracts";

export async function GET() {
  const response = NextResponse.json({});
  try {
    const upstream = await authorizedBackendFetch("/auth/me", { method: "GET" }, response, true);
    const user = (await upstream.json()) as User;
    response.headers.set("Cache-Control", "no-store");
    return NextResponse.json({ user }, { headers: response.headers });
  } catch (error) {
    return apiError(error, response);
  }
}
