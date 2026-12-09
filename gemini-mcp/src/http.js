import { WebStandardStreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js";
import { timingSafeEqual } from "node:crypto";
import { createServer } from "./tools.js";

function authorized(req) {
  const expected = process.env.MCP_AUTH_TOKEN;
  if (!expected || expected.length < 24) return false; // refuse to run open
  const url = new URL(req.url);
  const got = url.searchParams.get("key") || (req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
  const a = Buffer.from(got), b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

// Stateless: a fresh server + transport per request.
export async function handle(req) {
  if (!authorized(req)) return new Response("Unauthorized", { status: 401 });
  const server = createServer({ mode: "remote" });
  const transport = new WebStandardStreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
  await server.connect(transport);
  return transport.handleRequest(req);
}
