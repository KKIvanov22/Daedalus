import { NextRequest, NextResponse } from "next/server";
import { apiError, assertSameOrigin, readJsonObject } from "@/lib/http";
import { authorizedBackendFetch } from "@/lib/session";
import { assistantArtifact, assistantEventStream, assistantProxyPath, assistantRequestBodyLimit } from "@/lib/assistant-proxy-path";

export const dynamic = "force-dynamic";

async function proxy(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  if (!assertSameOrigin(request)) return NextResponse.json({ error: "Invalid request origin." }, { status: 403 });
  const { path } = await context.params;
  const target = assistantProxyPath(path, request.method, request.nextUrl.searchParams);
  if (!target) return NextResponse.json({ error: "Assistant route not found." }, { status: 404 });
  const sessionResponse = NextResponse.json({});
  try {
    const stream = request.method === "GET" && assistantEventStream(path);
    const download = request.method === "GET" ? assistantArtifact(path) : null;
    const headers = new Headers({ Accept: stream ? "text/event-stream" : download?.contentType ?? "application/json" });
    const lastId = request.headers.get("last-event-id");
    if (stream && lastId) headers.set("Last-Event-ID", lastId);
    let body: string | undefined;
    if (request.method === "POST") {
      body = JSON.stringify(await readJsonObject(request, assistantRequestBodyLimit(path)));
      headers.set("Content-Type", "application/json");
    }
    const upstream = await authorizedBackendFetch(target, { method: request.method, headers, body, signal: request.signal }, sessionResponse);
    const responseHeaders = new Headers(sessionResponse.headers);
    responseHeaders.set("Cache-Control", "no-store");
    if (stream || download) {
      responseHeaders.set("Content-Type", stream ? "text/event-stream" : download!.contentType);
      if (stream) responseHeaders.set("X-Accel-Buffering", "no");
      if (download) {
        responseHeaders.set("Content-Disposition", `attachment; filename="${download.filename}"`);
        responseHeaders.set("X-Content-Type-Options", "nosniff");
        const etag = upstream.headers.get("etag");
        if (etag && /^"[0-9a-f]{64}"$/.test(etag)) responseHeaders.set("ETag", etag);
        const length = upstream.headers.get("content-length");
        if (length) responseHeaders.set("Content-Length", length);
      }
      return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
    }
    return NextResponse.json(await upstream.json(), { status: upstream.status, headers: responseHeaders });
  } catch (error) {
    return apiError(error, sessionResponse);
  }
}

export const GET = proxy;
export const POST = proxy;
