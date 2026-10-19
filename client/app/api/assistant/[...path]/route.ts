import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin, readJsonObject } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";
import { assistantProxyPath } from "@/lib/assistant-proxy-path";

export const dynamic = "force-dynamic";

async function proxy(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { path } = await context.params;
  const target = assistantProxyPath(path, request.method, request.nextUrl.searchParams);
  if (!target) return NextResponse.json({ error: "Assistant route not found." }, { status: 404 });
  const sessionResponse = NextResponse.json({});
  try {
    const stream = request.method === "GET" && path.at(-1) === "events";
    const headers = new Headers({ Accept: stream ? "text/event-stream" : "application/json" });
    const lastId = request.headers.get("last-event-id");
    if (stream && lastId) headers.set("Last-Event-ID", lastId);
    let body: string | undefined;
    if (request.method === "POST") {
      body = JSON.stringify(await readJsonObject(request, 128 * 1024));
      headers.set("Content-Type", "application/json");
    }
    const upstream = await authorizedBackendFetch(target, { method: request.method, headers, body, signal: request.signal }, sessionResponse);
    const responseHeaders = new Headers(sessionResponse.headers);
    responseHeaders.set("Cache-Control", "no-store");
    if (stream) {
      responseHeaders.set("Content-Type", "text/event-stream");
      responseHeaders.set("X-Accel-Buffering", "no");
      return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
    }
    return NextResponse.json(await upstream.json(), { status: upstream.status, headers: responseHeaders });
  } catch (error) {
    return apiError(error, sessionResponse);
  }
}

export const GET = proxy;
export const POST = proxy;
