import { NextRequest, NextResponse } from "next/server";

import { authenticate } from "@/lib/backend";
import { apiError, assertSameOrigin, readJsonObject, stringField } from "@/lib/http";
import { setSessionCookies } from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });

  try {
    const payload = await readJsonObject(request);
    const email = stringField(payload.email, "Email", 3, 254).toLowerCase();
    const password = typeof payload.password === "string" ? payload.password : "";
    if (payload.cookie_consent !== true) return NextResponse.json({ error: "Please approve the essential session cookies to sign in." }, { status: 400 });
    if (!password) return NextResponse.json({ error: "Password is required." }, { status: 400 });

    const tokens = await authenticate("/auth/login", { email, password });
    const response = NextResponse.json({ user: tokens.user });
    setSessionCookies(response, tokens);
    return response;
  } catch (error) {
    return apiError(error);
  }
}
