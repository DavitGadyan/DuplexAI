import Link from "next/link";
import { Columns } from "@/components/ui/charts";
import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, Fold, IconChip, KpiRow, PageHeader, SectionHead, type Tone } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Sessions" };

interface SessionRow {
  session_id: string; mode: string; effective_mode: string; status: string; last_sequence: number;
  created_at: string; ended_at: string | null; end_reason: string | null; provider_refs: Record<string, string>;
}

const STATUS_TONE: Record<string, Tone> = { created: "muted", connecting: "warn", active: "ok", reconnecting: "warn", ending: "warn", completed: "ok", failed: "danger" };
const MODE_ICON: Record<string, typeof Icon.wave> = { hybrid: Icon.brain, cascaded: Icon.wave, listener: Icon.ear, native_v2v: Icon.bolt };
const MODE_COLOR: Record<string, string> = { hybrid: "var(--color-accent)", cascaded: "var(--color-accent2)", listener: "var(--color-info)", native_v2v: "var(--color-warn)" };
const short = (id: string) => `…${id.slice(-6)}`;

const VISIBLE = 8;

function SessionTable({ rows }: { rows: SessionRow[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] border-collapse">
        <thead><tr>{["Started", "Session", "Mode", "Events", "Status"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
        <tbody>
          {rows.map((s) => {
            const ModeIcon = MODE_ICON[s.effective_mode] ?? Icon.wave;
            const StatusIcon = s.status === "failed" ? Icon.xCircle : s.status === "active" ? Icon.wave : Icon.checkCircle;
            return (
              <tr key={s.session_id} className="hover:bg-tint/[0.03]">
                <td className="table-cell whitespace-nowrap">{formatDateTime(s.created_at)}</td>
                <td className="table-cell"><Link href={`/console/sessions/${s.session_id}`} className="mono text-accent hover:underline" title={s.session_id}>{short(s.session_id)}</Link></td>
                <td className="table-cell">
                  <span className="flex items-center gap-2">
                    <IconChip icon={<ModeIcon size={12} />}>{s.effective_mode}</IconChip>
                    {s.mode !== s.effective_mode && <Chip tone="warn">from {s.mode}</Chip>}
                  </span>
                </td>
                <td className="table-cell tabular-nums">{s.last_sequence}</td>
                <td className="table-cell" title={s.end_reason ? s.end_reason.replaceAll("_", " ") : undefined}>
                  <IconChip tone={STATUS_TONE[s.status] ?? "muted"} icon={<StatusIcon size={12} />}>{s.status}</IconChip>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default async function SessionsPage() {
  const result = await load(() => api<SessionRow[]>("/v1/sessions", { query: { project_id: workspace().projectId, limit: 60 } }));
  if (result.error) return (<><PageHeader title="Sessions" icon={<Icon.sessions size={22} />} /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const sessions = result.data;
  const live = sessions.filter((s) => ["active", "connecting", "reconnecting"].includes(s.status)).length;
  const fallbacks = sessions.filter((s) => s.mode !== s.effective_mode).length;
  const chart = [...sessions].reverse().slice(-30);
  const modes = [...new Set(chart.map((s) => s.effective_mode))];
  return (
    <>
      <PageHeader title="Sessions" subtitle="Transcripts and event history" icon={<Icon.sessions size={22} />} />
      <KpiRow items={[
        { value: String(sessions.length), label: "Sessions", icon: <Icon.sessions size={14} />, note: "latest 60" },
        { value: String(live), label: "Live", icon: <Icon.wave size={14} />, noteTone: "ok", note: live ? "connected" : undefined },
        { value: String(sessions.filter((s) => s.effective_mode === "hybrid").length), label: "Hybrid", icon: <Icon.brain size={14} /> },
        { value: String(fallbacks), label: "Fallbacks", icon: <Icon.route size={14} />, note: fallbacks ? "mode changed" : undefined, noteTone: "warn" },
      ]} />

      {chart.length > 0 && (
        <section className="card mt-4 p-4" aria-label="Events per session">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-medium"><Icon.layers size={15} className="text-accent" /> Events per session</h2>
            <div className="flex flex-wrap gap-3 text-xs text-muted">
              {modes.map((m) => (<span key={m} className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: MODE_COLOR[m] ?? "var(--color-muted)" }} />{m}</span>))}
            </div>
          </div>
          <Columns label="Persisted events per session, oldest first" data={chart.map((s) => ({
            label: `${formatDateTime(s.created_at)} · ${s.effective_mode}`, value: s.last_sequence, display: `${s.last_sequence} events`,
            color: MODE_COLOR[s.effective_mode] ?? "var(--color-muted)", hint: s.end_reason?.replaceAll("_", " ") ?? s.status,
          }))} />
        </section>
      )}

      <SectionHead title="Recent" />
      {sessions.length === 0 ? (
        <div className="card p-6 text-sm text-muted">No sessions yet.</div>
      ) : (
        <div className="space-y-2">
          <div className="card"><SessionTable rows={sessions.slice(0, VISIBLE)} /></div>
          {sessions.length > VISIBLE && (
            <Fold summary={<><Icon.layers size={15} className="text-accent" /> {sessions.length - VISIBLE} older sessions</>}>
              <SessionTable rows={sessions.slice(VISIBLE)} />
            </Fold>
          )}
        </div>
      )}
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Link href="/conversation" className="btn btn-primary btn-sm"><Icon.chat size={15} /> Talk</Link>
        <Link href="/console/tasks" className="btn btn-light btn-sm"><Icon.tasks size={15} /> Tasks</Link>
        <Link href="/console/evaluations" className="btn btn-light btn-sm"><Icon.flask size={15} /> Evaluations</Link>
      </div>
    </>
  );
}
