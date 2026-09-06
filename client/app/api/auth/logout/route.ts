import { NextRequest, NextResponse } from "next/server";

import { backendFetch } from "@/lib/backend";
import { apiError, assertSameOrigin } from "@/lib/http";
import { clearSessionCookies } from "@/lib/session";
import { cookies } from "next/headers";

export async function POST(request: NextRequest) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });

  const response = new NextResponse(null, { status: 204 });
  try {
    const refreshToken = (await cookies()).get("pcb_refresh")?.value;
    if (refreshToken) {
      await backendFetch("/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
    }
  } catch (error) {
    // Logout is local-first: the browser session must be cleared even if the upstream is unavailable.
    if (!(error instanceof Error)) return apiError(error);
  }

  clearSessionCookies(response);
  return response;
}
