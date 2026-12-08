import Link from "next/link";
import { Columns } from "@/components/ui/charts";
import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, Fold, IconChip, KpiRow, PageHeader, SectionHead } from "@/components/ui/primitives";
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
const TABLE_ROWS = 6;

function PostTable({ rows }: { rows: Evaluation[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[600px] border-collapse">
        <thead><tr>{["Session", "Mode", "Turns", "First audio p50", "Tasks", "Errors"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
        <tbody>
          {rows.map((e) => (
            <tr key={e.evaluation_id}>
              <td className="table-cell whitespace-nowrap">{e.session_id ? <Link className="text-accent hover:underline" href={`/console/sessions/${e.session_id}`}>{formatDateTime(e.created_at)}</Link> : formatDateTime(e.created_at)}</td>
              <td className="table-cell">{e.summary?.mode ?? "–"}</td>
              <td className="table-cell tabular-nums" title={`${e.summary?.interrupted_turns ?? 0} interrupted`}>{e.summary?.user_turns ?? 0}{e.summary?.interrupted_turns ? <span className="text-warn"> · {e.summary.interrupted_turns}↯</span> : null}</td>
              <td className="table-cell tabular-nums">{formatMs(e.summary?.time_to_first_audio_ms?.p50)}</td>
              <td className="table-cell">{Object.entries(e.summary?.tasks ?? {}).map(([k, v]) => `${v} ${k}`).join(", ") || "–"}</td>
              <td className="table-cell tabular-nums">{e.summary?.errors ?? 0}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default async function EvaluationsPage() {
  const ws = workspace();
  const result = await load(async () => {
    const list = await api<Evaluation[]>("/v1/evaluations", { query: { project_id: ws.projectId, limit: 60 } });
    const latest = list.find((e) => e.kind === "simulation");
    return { list, detail: latest ? await api<Evaluation>(`/v1/evaluations/${latest.evaluation_id}`) : null };
  });
  if (result.error) return (<><PageHeader title="Evaluations" icon={<Icon.flask size={22} />} /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const { list, detail } = result.data;
  const s = detail?.summary ?? {};
  const running = list.some((e) => e.kind === "simulation" && ["queued", "running"].includes(e.status));
  const post = list.filter((e) => e.kind === "post_session").slice(0, 24);
  const firstAudio = [...post].reverse().filter((e) => typeof e.summary?.time_to_first_audio_ms?.p50 === "number");
  return (
    <>
      <PageHeader title="Evaluations" subtitle="Scripted scenarios and per-session metrics" icon={<Icon.flask size={22} />}>
        <RunEvaluation running={running} />
      </PageHeader>
      {s.uses_mock_models && <div className="mb-4 flex items-center gap-2 rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm" role="status"><Icon.alert size={16} /> Last run used <strong>mock</strong> models ({s.profile}).</div>}
      <KpiRow items={[
        { value: detail ? `${s.scenarios_passed ?? 0}/${s.scenarios ?? 0}` : "–", label: "Scenarios", icon: <Icon.checkCircle size={14} />, note: detail ? `${s.checks_passed ?? 0}/${s.checks_total ?? 0} checks` : "no run yet" },
        { value: pct(s.delegation_accuracy), label: "Routing", icon: <Icon.route size={14} />, note: "human-labelled" },
        { value: pct(s.task_completion_rate), label: "Task completion", icon: <Icon.tasks size={14} />, note: s.structured_output_validity != null ? `valid ${pct(s.structured_output_validity)}` : undefined },
        { value: formatMs(s.response_ms?.p50), label: "Reply p50", icon: <Icon.clock size={14} />, note: s.response_ms?.n ? `p95 ${formatMs(s.response_ms.p95)}` : undefined },
      ]} />

      {firstAudio.length > 0 && (
        <section className="card mt-4 p-4" aria-label="First audio per session">
          <h2 className="mb-2 flex items-center gap-2 text-sm font-medium"><Icon.bolt size={15} className="text-accent" /> First audio p50 per session (s)</h2>
          <Columns label="Median time to first audio per session, oldest first" unit="s" reference={{ value: 1.5, label: "target 1.5 s" }}
            data={firstAudio.map((e) => {
              const ms = e.summary!.time_to_first_audio_ms!.p50!;
              return { label: `${formatDateTime(e.created_at)} · ${e.summary?.mode ?? ""}`, value: Math.round(ms / 100) / 10, display: formatMs(ms),
                color: ms > 1500 ? "var(--color-warn)" : undefined, hint: `${e.summary?.user_turns ?? 0} turns` };
            })} />
        </section>
      )}

      <SectionHead title="Latest run" />
      {!detail ? (
        <div className="card flex items-center gap-2 p-5 text-sm text-muted"><Icon.play size={15} /> No run yet. Press Run.</div>
      ) : (
        <ul className="space-y-2">
          {(detail.results ?? []).map((r) => (
            <li key={r.scenario} className="card p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="flex items-center gap-2 text-sm font-medium">
                  <span style={{ color: r.passed ? "var(--color-ok)" : "var(--color-danger)" }}>{r.passed ? <Icon.checkCircle size={18} /> : <Icon.xCircle size={18} />}</span>
                  {r.scenario.replaceAll("_", " ")}
                </h3>
                <Chip tone={r.passed ? "ok" : "danger"}>{r.metrics.checks_passed}/{r.metrics.checks_total}</Chip>
              </div>
              {r.metrics.error && <p className="mt-2 truncate text-[13px] text-danger" title={r.metrics.error}>{r.metrics.error}</p>}
              <ul className="mt-2 space-y-1.5">
                {r.metrics.turns.map((t, i) => (
                  <li key={i} className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[13px]">
                    <Icon.user size={13} className="flex-none text-muted" />
                    <span className="min-w-0 flex-1 truncate" title={t.say}>{t.say}</span>
                    {t.route && <IconChip tone="muted" icon={<Icon.route size={11} />}>{t.route}</IconChip>}
                    <span className="flex items-center gap-1" aria-label={Object.entries(t.checks).map(([n, ok]) => `${n.replaceAll("_", " ")} ${ok ? "passed" : "failed"}`).join(", ")}>
                      {Object.entries(t.checks).map(([name, ok]) => (
                        <span key={name} title={`${name.replaceAll("_", " ")}: ${ok ? "passed" : "failed"}`} style={{ color: ok ? "var(--color-ok)" : "var(--color-danger)" }}>
                          {ok ? <Icon.checkCircle size={14} /> : <Icon.xCircle size={14} />}
                        </span>
                      ))}
                    </span>
                    <span className="mono w-12 text-right text-muted">{formatMs(t.metrics.response_ms)}</span>
                  </li>
                ))}
              </ul>
            </li>
          ))}
          {detail.status !== "completed" && <li className="flex items-center gap-2 text-sm text-muted"><Icon.clock size={14} /> {detail.status}…</li>}
        </ul>
      )}

      <SectionHead title="Per session" />
      {post.length === 0 ? (
        <div className="card p-5 text-sm text-muted">Appears after a session ends.</div>
      ) : (
        <div className="space-y-2">
          <div className="card"><PostTable rows={post.slice(0, TABLE_ROWS)} /></div>
          {post.length > TABLE_ROWS && (
            <Fold summary={<><Icon.layers size={15} className="text-accent" /> {post.length - TABLE_ROWS} older sessions</>}>
              <PostTable rows={post.slice(TABLE_ROWS)} />
            </Fold>
          )}
        </div>
      )}
    </>
  );
}
