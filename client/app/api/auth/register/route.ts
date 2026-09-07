import { NextRequest, NextResponse } from "next/server";

import { authenticate } from "@/lib/backend";
import { apiError, assertSameOrigin, readJsonObject, stringField } from "@/lib/http";
import { setSessionCookies } from "@/lib/session";

const usernamePattern = /^[A-Za-z0-9_.-]+$/;

export async function POST(request: NextRequest) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });

  try {
    const payload = await readJsonObject(request);
    const email = stringField(payload.email, "Email", 3, 254).toLowerCase();
    const username = stringField(payload.username, "Username", 3, 50);
    const displayName = stringField(payload.display_name, "Display name", 1, 100);
    const password = typeof payload.password === "string" ? payload.password : "";
    if (payload.cookie_consent !== true) return NextResponse.json({ error: "Please approve the essential session cookies to create an account." }, { status: 400 });

    if (!usernamePattern.test(username)) {
      return NextResponse.json({ error: "Username may use letters, numbers, dots, underscores, and hyphens only." }, { status: 400 });
    }
    if (password.length < 12 || password.length > 128) {
      return NextResponse.json({ error: "Password must be between 12 and 128 characters." }, { status: 400 });
    }

    const tokens = await authenticate("/auth/register", {
      email,
      username,
      display_name: displayName,
      password,
    });
    const response = NextResponse.json({ user: tokens.user }, { status: 201 });
    setSessionCookies(response, tokens);
    return response;
  } catch (error) {
    return apiError(error);
  }
}
