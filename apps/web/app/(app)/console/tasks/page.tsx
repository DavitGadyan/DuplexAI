import Link from "next/link";
import { Chip, ErrorNotice, KpiRow, PageHeader, SectionHead, type Tone } from "@/components/ui/primitives";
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

export default async function TasksPage() {
  const result = await load(() => api<Task[]>("/v1/tasks", { query: { project_id: workspace().projectId, limit: 80 } }));
  if (result.error) return (<><PageHeader title="Background tasks" subtitle="Work delegated to the reasoning agent." /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const tasks = result.data;
  const count = (status: string) => tasks.filter((t) => t.status === status).length;
  const finished = count("completed") + count("failed") + count("cancelled");
  const durations = tasks.filter((t) => t.status === "completed" && t.started_at && t.completed_at).map((t) => new Date(t.completed_at!).getTime() - new Date(t.started_at!).getTime()).sort((a, b) => a - b);
  return (
    <>
      <PageHeader title="Background tasks" subtitle="Work the voice agent delegated to the reasoning agent: lifecycle, versions and results." />
      <KpiRow items={[
        { value: String(tasks.length), label: "Tasks", note: "latest 80" },
        { value: finished ? `${Math.round((count("completed") / finished) * 100)}%` : "–", label: "Completion rate", note: `${count("completed")} of ${finished} finished` },
        { value: formatMs(durations.length ? durations[Math.floor((durations.length - 1) / 2)] : null), label: "Median run time", note: durations.length ? `p95 ${formatMs(durations[Math.floor((durations.length - 1) * 0.95)])}` : undefined },
        { value: String(count("failed")), label: "Failed", note: count("cancelled") ? `${count("cancelled")} cancelled` : undefined, noteTone: "warn" },
      ]} />
      <SectionHead title="Recent tasks" />
      <ul className="space-y-2">
        {tasks.length === 0 && <li className="card p-6 text-sm text-muted">No tasks yet. In a hybrid session, ask for something that needs documents or data.</li>}
        {tasks.map((task) => (
          <li key={task.task_id} className="card p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-sm">{task.input.user_request ?? "(no request text)"}</p>
                {task.input.constraints?.length ? <p className="mt-0.5 text-[13px] text-accent2">Refined: {task.input.constraints.join("; ")}</p> : null}
                <p className="mono mt-1.5 text-muted">
                  {formatDateTime(task.created_at)} · <Link href={`/console/sessions/${task.session_id}`} className="text-accent hover:underline">{task.session_id.slice(0, 20)}…</Link> · {task.task_id.slice(0, 18)}…
                </p>
              </div>
              <div className="flex flex-none flex-wrap items-center gap-2">
                <Chip tone={TONE[task.status] ?? "muted"}>{task.status.replaceAll("_", " ")}</Chip>
                <Chip tone="muted">v{task.version}</Chip>
                <Chip tone="muted">{task.kind.replaceAll("_", " ")}</Chip>
                {task.attempts > 1 && <Chip tone="warn">{task.attempts} attempts</Chip>}
              </div>
            </div>
            {task.result?.answer && (
              <p className="mt-3 border-t border-stroke pt-3 text-[13px] text-ink/85">
                {task.result.answer}
                <span className="text-muted"> · {task.result.citations?.length ?? 0} citation(s){typeof task.result.confidence === "number" ? ` · confidence ${Math.round(task.result.confidence * 100)}%` : ""}</span>
              </p>
            )}
            {task.error && <p className="mt-3 border-t border-stroke pt-3 text-[13px] text-danger">{task.error.code}: {task.error.message}</p>}
          </li>
        ))}
      </ul>
    </>
  );
}
