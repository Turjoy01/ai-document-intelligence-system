import { NextRequest, NextResponse } from "next/server";

const API_URL = (process.env.API_URL || "http://localhost:8000").replace(/\/+$/, "");
const API_KEY = process.env.API_KEY || "";

async function forward(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
): Promise<NextResponse> {
  const { path } = await context.params;
  const targetPath = path.map(encodeURIComponent).join("/");
  const search = req.nextUrl.search;
  const targetUrl = `${API_URL}/${targetPath}${search}`;

  const headers = new Headers();
  const contentType = req.headers.get("content-type");
  if (contentType) {
    headers.set("content-type", contentType);
  }
  const accept = req.headers.get("accept");
  if (accept) {
    headers.set("accept", accept);
  }
  if (API_KEY) {
    headers.set("X-API-Key", API_KEY);
  }

  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const body = hasBody ? await req.arrayBuffer() : undefined;

  try {
    const upstream = await fetch(targetUrl, {
      method: req.method,
      headers,
      body,
      cache: "no-store",
    });

    const respHeaders = new Headers();
    const passthrough = [
      "content-type",
      "content-disposition",
      "cache-control",
      "x-request-id",
    ];
    for (const name of passthrough) {
      const val = upstream.headers.get(name);
      if (val) respHeaders.set(name, val);
    }

    if (upstream.status === 204 || upstream.status === 304) {
      return new NextResponse(null, { status: upstream.status, headers: respHeaders });
    }

    const data = await upstream.arrayBuffer();
    return new NextResponse(data, {
      status: upstream.status,
      headers: respHeaders,
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Upstream proxy error";
    return NextResponse.json(
      {
        type: "about:blank",
        title: "Backend Unavailable",
        status: 502,
        error_code: "UPSTREAM_UNAVAILABLE",
        detail: message,
      },
      { status: 502, headers: { "content-type": "application/problem+json" } }
    );
  }
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const PUT = forward;
export const DELETE = forward;
