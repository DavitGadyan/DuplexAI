import Link from "next/link";
import { Chip, ErrorNotice, KpiRow, PageHeader, SectionHead, StatusText, type Tone } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Sessions" };

interface SessionRow {
  session_id: string; mode: string; effective_mode: string; status: string; last_sequence: number;
  created_at: string; ended_at: string | null; end_reason: string | null; provider_refs: Record<string, string>;
}

const STATUS_TONE: Record<string, Tone> = { created: "muted", connecting: "warn", active: "ok", reconnecting: "warn", ending: "warn", completed: "ok", failed: "danger" };

export default async function SessionsPage() {
  const result = await load(() => api<SessionRow[]>("/v1/sessions", { query: { project_id: workspace().projectId, limit: 60 } }));
  if (result.error) return (<><PageHeader title="Sessions" subtitle="Every voice session, with its transcript and event history." /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const sessions = result.data;
  const live = sessions.filter((s) => ["active", "connecting", "reconnecting"].includes(s.status)).length;
  const fallbacks = sessions.filter((s) => s.mode !== s.effective_mode).length;
  return (
    <>
      <PageHeader title="Sessions" subtitle="Every voice session, with its transcript and its persisted event history." />
      <KpiRow items={[
        { value: String(sessions.length), label: "Sessions", note: "latest 60" },
        { value: String(live), label: "Live now", noteTone: "ok", note: live ? "connected" : undefined },
        { value: String(sessions.filter((s) => s.effective_mode === "hybrid").length), label: "Hybrid sessions" },
        { value: String(fallbacks), label: "Ran in a fallback mode", note: fallbacks ? "capability fallback" : undefined, noteTone: "warn" },
      ]} />
      <SectionHead title="Recent sessions" />
      <div className="card overflow-x-auto">
        <table className="w-full min-w-[720px] border-collapse">
          <thead><tr>{["Started", "Session", "Mode", "Events", "Ended", "Status"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
          <tbody>
            {sessions.length === 0 && (<tr><td colSpan={6} className="table-cell py-10 text-center text-muted">No sessions yet. Start one from the workspace.</td></tr>)}
            {sessions.map((s) => (
              <tr key={s.session_id} className="hover:bg-tint/[0.03]">
                <td className="table-cell whitespace-nowrap">{formatDateTime(s.created_at)}</td>
                <td className="table-cell"><Link href={`/console/sessions/${s.session_id}`} className="mono text-accent hover:underline">{s.session_id.slice(0, 22)}…</Link></td>
                <td className="table-cell"><span className="flex items-center gap-2">{s.effective_mode}{s.mode !== s.effective_mode && <Chip tone="warn">asked for {s.mode}</Chip>}</span></td>
                <td className="table-cell tabular-nums">{s.last_sequence}</td>
                <td className="table-cell whitespace-nowrap text-muted">{s.end_reason ? s.end_reason.replaceAll("_", " ") : "–"}</td>
                <td className="table-cell"><StatusText tone={STATUS_TONE[s.status] ?? "muted"}>{s.status}</StatusText></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <Link href="/conversation" className="btn btn-primary btn-wide">Start a conversation</Link>
        <div className="flex flex-wrap gap-3">
          <Link href="/console/tasks" className="btn btn-light btn-wide">Background tasks</Link>
          <Link href="/console/evaluations" className="btn btn-light btn-wide">Evaluations</Link>
        </div>
      </div>
    </>
  );
}
