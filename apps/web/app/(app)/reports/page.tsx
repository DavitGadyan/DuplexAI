import { ErrorNotice } from "@/components/ui/primitives";
import { ReportsView, type ReportMeta } from "@/components/workspace/ReportsView";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Reports" };

export default async function ReportsPage() {
  const result = await load(() => api<ReportMeta[]>("/v1/demo/reports", { query: { project_id: workspace().projectId } }));
  return (
    <>
      {result.error && <div className="mb-5"><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></div>}
      <ReportsView reports={result.data ?? []} />
    </>
  );
}
