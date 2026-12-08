import { api, errorResponse } from "@/lib/server/api";

export async function POST(_: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const { id } = await params;
    await api(`/v1/sessions/${encodeURIComponent(id)}/end`, { method: "POST" });
    return Response.json({ ok: true });
  } catch (error) {
    return errorResponse(error);
  }
}
