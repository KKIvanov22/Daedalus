import { NextRequest, NextResponse } from "next/server";

import { BackendError } from "@/lib/backend";

export function apiError(error: unknown, sessionResponse?: NextResponse) {
  const headers = new Headers({ "Cache-Control": "no-store" });
  for (const cookie of sessionResponse?.headers.getSetCookie() ?? []) headers.append("Set-Cookie", cookie);
  if (error instanceof BackendError) {
    if (error.retryAfter) headers.set("Retry-After", error.retryAfter);
    return NextResponse.json({ error: error.message }, { status: error.status, headers });
  }

  console.error("Unhandled API route error", error);
  return NextResponse.json({ error: "Something went wrong. Please try again." }, { status: 500, headers });
}

export function assertSameOrigin(request: NextRequest) {
  const fetchSite = request.headers.get("sec-fetch-site");
  if (fetchSite === "cross-site") return false;

  const origin = request.headers.get("origin");
  if (!origin) return true;

  const allowedOrigins = new Set([request.nextUrl.origin]);
  for (const value of (process.env.APP_ORIGIN ?? "").split(",")) {
    const candidate = value.trim();
    if (!candidate) continue;
    try {
      allowedOrigins.add(new URL(candidate).origin);
    } catch {
      console.warn("Ignoring invalid APP_ORIGIN value.");
    }
  }

  return allowedOrigins.has(origin);
}

export async function readJsonObject(request: NextRequest, maxBytes?: number) {
  if (!request.headers.get("content-type")?.includes("application/json")) {
    throw new BackendError("Expected a JSON request.", 415);
  }

  try {
    let value: unknown;
    if (maxBytes === undefined) {
      value = await request.json();
    } else {
      const declaredLength = Number(request.headers.get("content-length"));
      if (declaredLength > maxBytes) throw new BackendError("Request body is too large.", 413);
      const reader = request.body?.getReader();
      if (!reader) throw new BackendError("Request body must be valid JSON.", 400);
      const chunks: Uint8Array[] = [];
      let size = 0;
      try {
        while (true) {
          const { done, value: chunk } = await reader.read();
          if (done) break;
          size += chunk.byteLength;
          if (size > maxBytes) throw new BackendError("Request body is too large.", 413);
          chunks.push(chunk);
        }
      } catch (error) {
        await reader.cancel().catch(() => {});
        throw error;
      } finally {
        reader.releaseLock();
      }
      const bytes = new Uint8Array(size);
      let offset = 0;
      for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
      value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    }
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new BackendError("Expected a JSON object.", 400);
    }
    return value as Record<string, unknown>;
  } catch (error) {
    if (error instanceof BackendError) throw error;
    throw new BackendError("Request body must be valid JSON.", 400);
  }
}

export function stringField(value: unknown, field: string, minimum: number, maximum: number) {
  if (typeof value !== "string") throw new BackendError(`${field} is required.`, 400);
  const normalized = value.trim();
  if (normalized.length < minimum || normalized.length > maximum) {
    throw new BackendError(`${field} must be between ${minimum} and ${maximum} characters.`, 400);
  }
  return normalized;
}
