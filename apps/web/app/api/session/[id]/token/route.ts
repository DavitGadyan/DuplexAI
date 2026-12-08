import { api, errorResponse } from "@/lib/server/api";

export async function POST(_: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const { id } = await params;
    const token = await api<{ client_token: string }>(`/v1/sessions/${encodeURIComponent(id)}/token`, { method: "POST" });
    return Response.json({ token: token.client_token });
  } catch (error) {
    return errorResponse(error);
  }
}
