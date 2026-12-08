import "server-only";

/**
 * Server-side access to the DuplexAI API. This module is the only place the
 * organisation API key is read; it never reaches the browser. Client components
 * get a short-lived, session-scoped token from /api/session instead.
 */

const API_URL = process.env.DUPLEX_API_URL ?? "http://127.0.0.1:8080";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public hint = "") {
    super(message);
  }
}

export interface Workspace {
  projectId: string;
  agentId: string;
  configured: boolean;
}

export function workspace(): Workspace {
  const projectId = process.env.DUPLEX_PROJECT_ID ?? "";
  const agentId = process.env.DUPLEX_AGENT_ID ?? "";
  const key = process.env.DUPLEX_API_KEY ?? "";
  return { projectId, agentId, configured: Boolean(projectId && agentId && key && !key.startsWith("replace")) };
}

export async function api<T>(path: string, init: RequestInit & { query?: Record<string, string | number | boolean | undefined> } = {}): Promise<T> {
  const { query, ...rest } = init;
  const url = new URL(path, API_URL);
  for (const [k, v] of Object.entries(query ?? {})) if (v !== undefined && v !== "") url.searchParams.set(k, String(v));
  let response: Response;
  try {
    response = await fetch(url, {
      ...rest,
      cache: "no-store",
      headers: { "content-type": "application/json", authorization: `Bearer ${process.env.DUPLEX_API_KEY ?? ""}`, ...rest.headers },
    });
  } catch {
    throw new ApiError(503, "api_unreachable", `The DuplexAI API is not reachable at ${API_URL}.`, "Start the stack with `make up` (or `make up-mock`).");
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { error?: { code?: string; message?: string; hint?: string } };
    throw new ApiError(response.status, body.error?.code ?? "http_error", body.error?.message ?? response.statusText, body.error?.hint);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

/** For server components: data or a displayable error, never a thrown render. */
export async function load<T>(fn: () => Promise<T>): Promise<{ data: T; error: null } | { data: null; error: ApiError }> {
  try {
    return { data: await fn(), error: null };
  } catch (error) {
    if (error instanceof ApiError) return { data: null, error };
    throw error;
  }
}

export function errorResponse(error: unknown): Response {
  if (error instanceof ApiError) {
    return Response.json({ error: { code: error.code, message: error.message, hint: error.hint } }, { status: error.status });
  }
  return Response.json({ error: { code: "internal", message: "Unexpected error" } }, { status: 500 });
}
