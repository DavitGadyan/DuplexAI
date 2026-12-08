import { ErrorNotice } from "@/components/ui/primitives";
import type { RevenueRow } from "@/components/workspace/RevenueChart";
import { WorkspaceView } from "@/components/workspace/WorkspaceView";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";

export default async function WorkspacePage() {
  const ws = workspace();
  const revenue = await load(() => api<{ rows: RevenueRow[] }>("/v1/demo/revenue", { query: { project_id: ws.projectId } }));
  const reviews = await load(() => api<never[]>("/v1/demo/reviews", { query: { project_id: ws.projectId } }));
  return (
    <>
      {!ws.configured && (
        <div className="mb-5"><ErrorNotice code="not_configured" message="The web app is not connected to a DuplexAI project yet." hint="Run `make seed`, then restart the web app so it picks up the project, agent and API key." /></div>
      )}
      {ws.configured && revenue.error && <div className="mb-5"><ErrorNotice code={revenue.error.code} message={revenue.error.message} hint={revenue.error.hint} /></div>}
      <WorkspaceView rows={revenue.data?.rows ?? []} initialReviews={reviews.data ?? []} />
    </>
  );
}
