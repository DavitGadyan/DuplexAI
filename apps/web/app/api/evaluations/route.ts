import { api, errorResponse, workspace } from "@/lib/server/api";

export async function POST() {
  const ws = workspace();
  try {
    return Response.json(await api("/v1/evaluations", { method: "POST", body: JSON.stringify({ project_id: ws.projectId, agent_id: ws.agentId }) }));
  } catch (error) {
    return errorResponse(error);
  }
}
