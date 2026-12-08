import { api, errorResponse, workspace } from "@/lib/server/api";

export async function GET() {
  try {
    return Response.json(await api("/v1/demo/reviews", { query: { project_id: workspace().projectId } }));
  } catch (error) {
    return errorResponse(error);
  }
}
