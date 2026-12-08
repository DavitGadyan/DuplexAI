import { api, errorResponse, workspace } from "@/lib/server/api";

export async function GET(_: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const { id } = await params;
    return Response.json(await api(`/v1/demo/reports/${encodeURIComponent(id)}`, { query: { project_id: workspace().projectId } }));
  } catch (error) {
    return errorResponse(error);
  }
}
