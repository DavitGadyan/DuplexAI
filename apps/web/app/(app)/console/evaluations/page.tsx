import Link from "next/link";
import { Chip, ErrorNotice, KpiRow, PageHeader, SectionHead, StatusText } from "@/components/ui/primitives";
import { formatDateTime, formatMs } from "@/lib/format";
import { RunEvaluation } from "@/components/workspace/RunEvaluation";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Evaluations" };

interface Summary {
  profile?: string; uses_mock_models?: boolean; scenarios?: number; scenarios_passed?: number; checks_passed?: number; checks_total?: number;
  delegation_accuracy?: number | null; task_completion_rate?: number | null; structured_output_validity?: number | null;
  response_ms?: { p50: number | null; p95: number | null; p99: number | null; n: number }; task_ms?: { p50: number | null; p95: number | null; n: number };
  user_turns?: number; interrupted_turns?: number; time_to_first_audio_ms?: { p50: number | null; p95: number | null; n: number }; tasks?: Record<string, number>; errors?: number; mode?: string;
}
interface Evaluation { evaluation_id: string; kind: string; status: string; summary: Summary | null; session_id: string | null; created_at: string;
  results?: { scenario: string; passed: boolean | null; metrics: { checks_passed: number; checks_total: number; error?: string; turns: { say: string; route?: string; checks: Record<string, boolean>; metrics: { response_ms?: number } }[] } }[] }

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`);

export default async function EvaluationsPage() {
  const ws = workspace();
  const result = await load(async () => {
    const list = await api<Evaluation[]>("/v1/evaluations", { query: { project_id: ws.projectId, limit: 60 } });
    const latest = list.find((e) => e.kind === "simulation");
    return { list, detail: latest ? await api<Evaluation>(`/v1/evaluations/${latest.evaluation_id}`) : null };
  });
  if (result.error) return (<><PageHeader title="Evaluations" subtitle="Scenario and post-session evaluation." /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const { list, detail } = result.data;
  const s = detail?.summary ?? {};
  const running = list.some((e) => e.kind === "simulation" && ["queued", "running"].includes(e.status));
  const post = list.filter((e) => e.kind === "post_session").slice(0, 12);
  return (
    <>
      <PageHeader title="Evaluations" subtitle="Scripted scenarios run through real sessions, plus objective metrics computed for every finished session.">
        <RunEvaluation running={running} />
      </PageHeader>
      {s.uses_mock_models && <div className="mb-4 rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm" role="status">The latest run used <strong>mock adapters</strong> (profile {s.profile}). It checks the platform's behaviour, not model quality.</div>}
      <KpiRow items={[
        { value: detail ? `${s.scenarios_passed ?? 0}/${s.scenarios ?? 0}` : "–", label: "Scenarios passed", note: detail ? `${s.checks_passed ?? 0}/${s.checks_total ?? 0} checks` : "no run yet" },
        { value: pct(s.delegation_accuracy), label: "Routing accuracy", note: "human-labelled" },
        { value: pct(s.task_completion_rate), label: "Task completion", note: s.structured_output_validity != null ? `valid results ${pct(s.structured_output_validity)}` : undefined },
        { value: formatMs(s.response_ms?.p50), label: "Reply time, P50", note: s.response_ms?.n ? `P95 ${formatMs(s.response_ms.p95)} · P99 ${formatMs(s.response_ms.p99)}` : undefined },
      ]} />

      <SectionHead title="Latest scenario run" />
      {!detail ? (
        <div className="card p-6 text-sm text-muted">No scenario run yet. “Run scenarios” drives five scripted conversations through the running stack and checks routing, delegation, citations and actions.</div>
      ) : (
        <ul className="space-y-2">
          {(detail.results ?? []).map((r) => (
            <li key={r.scenario} className="card p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="mono !text-[14px]">{r.scenario}</h3>
                <div className="flex items-center gap-2"><span className="text-[13px] text-muted">{r.metrics.checks_passed}/{r.metrics.checks_total} checks</span>{r.passed ? <Chip tone="ok">passed</Chip> : <Chip tone="danger">failed</Chip>}</div>
              </div>
              {r.metrics.error && <p className="mt-2 text-[13px] text-danger">{r.metrics.error}</p>}
              <ul className="mt-2 space-y-1.5">
                {r.metrics.turns.map((t, i) => (
                  <li key={i} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px]">
                    <span className="min-w-0 flex-1 truncate">“{t.say}”</span>
                    {t.route && <Chip tone="muted">{t.route}</Chip>}
                    {Object.entries(t.checks).map(([name, ok]) => (<StatusText key={name} tone={ok ? "ok" : "danger"}>{ok ? "✓" : "✗"} {name.replaceAll("_", " ")}</StatusText>))}
                    <span className="mono text-muted">{formatMs(t.metrics.response_ms)}</span>
                  </li>
                ))}
              </ul>
            </li>
          ))}
          {detail.status !== "completed" && <li className="text-sm text-muted">Run status: {detail.status}. This page refreshes while it runs.</li>}
        </ul>
      )}

      <SectionHead title="Post-session metrics" />
      <div className="card overflow-x-auto">
        <table className="w-full min-w-[720px] border-collapse">
          <thead><tr>{["Session", "Mode", "Turns", "Interrupted", "First audio P50", "Tasks", "Errors"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
          <tbody>
            {post.length === 0 && (<tr><td colSpan={7} className="table-cell py-10 text-center text-muted">Appears a few seconds after a session ends.</td></tr>)}
            {post.map((e) => (
              <tr key={e.evaluation_id}>
                <td className="table-cell whitespace-nowrap">{e.session_id ? <Link className="text-accent hover:underline" href={`/console/sessions/${e.session_id}`}>{formatDateTime(e.created_at)}</Link> : formatDateTime(e.created_at)}</td>
                <td className="table-cell">{e.summary?.mode ?? "–"}</td>
                <td className="table-cell tabular-nums">{e.summary?.user_turns ?? 0}</td>
                <td className="table-cell tabular-nums">{e.summary?.interrupted_turns ?? 0}</td>
                <td className="table-cell tabular-nums">{formatMs(e.summary?.time_to_first_audio_ms?.p50)}</td>
                <td className="table-cell">{Object.entries(e.summary?.tasks ?? {}).map(([k, v]) => `${v} ${k}`).join(", ") || "–"}</td>
                <td className="table-cell tabular-nums">{e.summary?.errors ?? 0}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
