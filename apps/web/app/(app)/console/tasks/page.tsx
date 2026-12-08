import Link from "next/link";
import { Columns, StatusBar } from "@/components/ui/charts";
import { Icon } from "@/components/ui/icons";
import { ErrorNotice, IconChip, KpiRow, PageHeader, SectionHead, type Tone } from "@/components/ui/primitives";
import { formatDateTime, formatMs } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Tasks" };

interface Task {
  task_id: string; session_id: string; kind: string; version: number; status: string; input: { user_request?: string; constraints?: string[] };
  result: { answer?: string; citations?: unknown[]; confidence?: number } | null; error: { code?: string; message?: string } | null;
  created_at: string; started_at: string | null; completed_at: string | null; idempotency_key: string; attempts: number;
}
const TONE: Record<string, Tone> = { queued: "muted", running: "teal", waiting_for_tool: "warn", cancellation_requested: "warn", completed: "ok", failed: "danger", cancelled: "muted" };
const STATUS_COLOR: Record<string, string> = { completed: "var(--color-ok)", failed: "var(--color-danger)", cancelled: "var(--color-muted)", running: "var(--color-accent2)", queued: "var(--color-info)" };
const short = (id: string) => `…${id.slice(-6)}`;
const runMs = (t: Task) => (t.started_at && t.completed_at ? new Date(t.completed_at).getTime() - new Date(t.started_at).getTime() : null);

function StatusIcon({ status }: { status: string }) {
  const color = `var(--color-${TONE[status] === "teal" ? "accent2" : TONE[status] ?? "muted"})`;
  const I = status === "completed" ? Icon.checkCircle : status === "failed" ? Icon.xCircle : Icon.clock;
  return <span style={{ color }} title={status.replaceAll("_", " ")} className="flex-none"><I size={20} /><span className="sr-only">{status.replaceAll("_", " ")}</span></span>;
}

export default async function TasksPage() {
  const result = await load(() => api<Task[]>("/v1/tasks", { query: { project_id: workspace().projectId, limit: 80 } }));
  if (result.error) return (<><PageHeader title="Tasks" icon={<Icon.tasks size={22} />} /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const tasks = result.data;
  const count = (status: string) => tasks.filter((t) => t.status === status).length;
  const finished = count("completed") + count("failed") + count("cancelled");
  const durations = tasks.filter((t) => t.status === "completed").map(runMs).filter((v): v is number => v !== null).sort((a, b) => a - b);
  // Oldest first, so the chart reads left to right in time.
  const timed = [...tasks].reverse().filter((t) => runMs(t) !== null);
  const statuses = [...new Set(tasks.map((t) => t.status))];
  return (
    <>
      <PageHeader title="Tasks" subtitle="Work delegated to the reasoning agent" icon={<Icon.tasks size={22} />} />
      <KpiRow items={[
        { value: String(tasks.length), label: "Tasks", icon: <Icon.tasks size={14} />, note: "latest 80" },
        { value: finished ? `${Math.round((count("completed") / finished) * 100)}%` : "–", label: "Completed", icon: <Icon.checkCircle size={14} />, note: `${count("completed")}/${finished}` },
        { value: formatMs(durations.length ? durations[Math.floor((durations.length - 1) / 2)] : null), label: "Median run", icon: <Icon.clock size={14} />, note: durations.length ? `p95 ${formatMs(durations[Math.floor((durations.length - 1) * 0.95)])}` : undefined },
        { value: String(count("failed")), label: "Failed", icon: <Icon.xCircle size={14} />, note: count("cancelled") ? `${count("cancelled")} cancelled` : undefined, noteTone: "warn" },
      ]} />

      {tasks.length > 0 && (
        <section className="card mt-4 p-4" aria-label="Run time per task">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
            <h2 className="flex items-center gap-2 text-sm font-medium"><Icon.clock size={15} className="text-accent" /> Run time per task (s)</h2>
            <div className="w-full max-w-[340px]">
              <StatusBar parts={statuses.map((s) => ({ label: s.replaceAll("_", " "), value: count(s), color: STATUS_COLOR[s] ?? "var(--color-warn)" }))} />
            </div>
          </div>
            <Columns label="Run time per task in seconds" unit="s" data={timed.map((t) => ({
              label: `${formatDateTime(t.created_at)} · ${t.input.user_request?.slice(0, 40) ?? t.kind}`,
              value: Math.round((runMs(t)! / 1000) * 10) / 10,
              display: formatMs(runMs(t)),
              color: t.status === "failed" ? "var(--color-danger)" : undefined,
            }))} />
        </section>
      )}

      <SectionHead title="Recent" />
      <ul className="space-y-2">
        {tasks.length === 0 && <li className="card p-6 text-sm text-muted">No tasks yet.</li>}
        {tasks.map((task) => {
          const ms = runMs(task);
          return (
            <li key={task.task_id} className="card">
              <details className="group">
              <summary className="flex cursor-pointer list-none items-start gap-3 p-3.5 hover:bg-tint/[0.02]">
                <StatusIcon status={task.status} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
                    <p className="min-w-0 flex-1 truncate text-sm font-medium" title={task.input.user_request}>{task.input.user_request ?? "(no request text)"}</p>
                    <div className="flex flex-none flex-wrap items-center gap-1.5">
                      {ms !== null && <IconChip icon={<Icon.clock size={12} />} title="Run time">{formatMs(ms)}</IconChip>}
                      {task.result && <IconChip icon={<Icon.quote size={12} />} title="Citations">{task.result.citations?.length ?? 0}</IconChip>}
                      {typeof task.result?.confidence === "number" && <IconChip icon={<Icon.gauge size={12} />} title="Model-reported confidence">{Math.round(task.result.confidence * 100)}%</IconChip>}
                      <IconChip tone="muted" title={`Version ${task.version}`}>v{task.version}</IconChip>
                      {task.attempts > 1 && <IconChip tone="warn" icon={<Icon.refresh size={12} />} title="Attempts">{task.attempts}</IconChip>}
                    </div>
                  </div>
                  {task.input.constraints?.length ? <p className="mt-0.5 truncate text-[12px] text-accent2" title={task.input.constraints.join("; ")}>Refined: {task.input.constraints.join("; ")}</p> : null}
                  <p className="mono mt-1 text-muted">
                    {formatDateTime(task.created_at)} · <Link href={`/console/sessions/${task.session_id}`} className="text-accent hover:underline" title={task.session_id}>session {short(task.session_id)}</Link>
                    {" · "}<span title={task.task_id}>{short(task.task_id)}</span>
                  </p>
                  {task.error && <p className="mt-1 truncate text-[13px] text-danger" title={task.error.message}>{task.error.code}: {task.error.message}</p>}
                </div>
                {task.result?.answer && <Icon.chevronRight size={16} className="mt-0.5 flex-none text-muted transition-transform group-open:rotate-90" aria-label="Show answer" />}
              </summary>
              {task.result?.answer && <p className="border-t border-stroke px-4 py-3 pl-[46px] text-[13px] text-ink/85">{task.result.answer}</p>}
              </details>
            </li>
          );
        })}
      </ul>
    </>
  );
}
