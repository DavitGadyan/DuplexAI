import { api, errorResponse, workspace } from "@/lib/server/api";

const MODES = new Set(["cascaded", "hybrid", "native_v2v", "listener"]);

interface Created {
  session_id: string;
  effective_mode: string;
  mode: string;
  fallback_reason: string | null;
  transport: { connection_url: string };
  client_token: string;
  expires_at: string;
}

/** Creates a session with the server-held API key and returns only what a browser may hold. */
export async function POST(request: Request) {
  const ws = workspace();
  if (!ws.configured) {
    return Response.json(
      { error: { code: "not_configured", message: "The web app has no API key, project or agent configured.", hint: "Run `make seed`, then restart the web app." } },
      { status: 503 },
    );
  }
  const body = (await request.json().catch(() => ({}))) as { mode?: string; context?: Record<string, unknown>; consent?: Record<string, unknown>; language?: string };
  const mode = MODES.has(body.mode ?? "") ? body.mode : "hybrid";
  try {
    const created = await api<Created>("/v1/sessions", {
      method: "POST",
      body: JSON.stringify({
        project_id: ws.projectId,
        agent_id: ws.agentId,
        mode,
        channel: "web",
        voice: { language: body.language ?? "en" },
        context: { ...(body.context ?? {}), user_role: "analyst" },
        consent: body.consent ?? {},
      }),
    });
    return Response.json({
      sessionId: created.session_id,
      url: created.transport.connection_url,
      token: created.client_token,
      expiresAt: created.expires_at,
      mode: created.mode,
      effectiveMode: created.effective_mode,
      fallbackReason: created.fallback_reason,
    });
  } catch (error) {
    return errorResponse(error);
  }
}
