import Link from "next/link";
import { notFound } from "next/navigation";
import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, IconChip, KpiRow, PageHeader, SectionHead } from "@/components/ui/primitives";
import { formatDateTime, formatMs, formatTime } from "@/lib/format";
import { EventTimeline, type StoredEvent } from "@/components/workspace/EventTimeline";
import { api, load } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Session" };

interface Turn { turn_id: string; role: string; text: string; status: string; metrics: Record<string, number | undefined>; started_at: string }
interface Task { task_id: string; status: string; version: number; kind: string; input: { user_request?: string }; created_at: string; completed_at: string | null }
interface Session { session_id: string; mode: string; effective_mode: string; status: string; created_at: string; end_reason: string | null; provider_refs: Record<string, string>; consent: Record<string, unknown> }

const median = (values: number[]) => (values.length ? [...values].sort((a, b) => a - b)[Math.floor((values.length - 1) / 2)] : null);

export default async function SessionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const sid = encodeURIComponent(id);
  const result = await load(async () => {
    const [session, events, turns, tasks] = await Promise.all([
      api<Session>(`/v1/sessions/${sid}`),
      api<{ events: StoredEvent[] }>(`/v1/sessions/${sid}/events`, { query: { limit: 2000 } }),
      api<{ turns: Turn[] }>(`/v1/sessions/${sid}/turns`),
      api<Task[]>(`/v1/sessions/${sid}/tasks`),
    ]);
    return { session, events: events.events, turns: turns.turns, tasks };
  });
  if (result.error?.status === 404) notFound();
  if (result.error) return <ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} />;
  const { session, events, turns, tasks } = result.data;
  const assistant = turns.filter((t) => t.role === "assistant");
  const ttfa = assistant.map((t) => t.metrics.time_to_first_audio_ms).filter((v): v is number => typeof v === "number");
  const interrupted = assistant.filter((t) => t.status === "interrupted").length;
  const maxBar = Math.max(1, ...assistant.map((t) => t.metrics.total_ms ?? 0));

  return (
    <>
      <Link href="/console/sessions" className="mb-4 inline-flex items-center gap-1 text-sm text-muted hover:text-ink"><Icon.chevronLeft size={14} /> Sessions</Link>
      <PageHeader title="Session" icon={<Icon.sessions size={22} />} subtitle={formatDateTime(session.created_at)}>
        <div className="flex flex-wrap items-center gap-2">
          <Chip tone={session.status === "active" ? "ok" : "muted"} live={session.status === "active"}>{session.status}</Chip>
          <IconChip icon={<Icon.route size={12} />}>{session.effective_mode}</IconChip>
          {session.mode !== session.effective_mode && <Chip tone="warn">from {session.mode}</Chip>}
          <IconChip tone="muted" icon={<Icon.cpu size={12} />} title="Hardware profile">{session.provider_refs.profile ?? "–"}</IconChip>
          <span className="mono text-muted" title={session.session_id}>…{session.session_id.slice(-6)}</span>
        </div>
      </PageHeader>
      <KpiRow items={[
        { value: String(turns.length), label: "Turns", icon: <Icon.chat size={14} />, note: interrupted ? `${interrupted} interrupted` : undefined, noteTone: "warn" },
        { value: formatMs(median(ttfa)), label: "First audio p50", icon: <Icon.bolt size={14} />, note: ttfa.length ? `${ttfa.length} replies` : "none spoken" },
        { value: String(tasks.length), label: "Tasks", icon: <Icon.brain size={14} />, note: tasks.length ? `${tasks.filter((t) => t.status === "completed").length} done` : undefined, noteTone: "teal" },
        { value: String(events.length), label: "Events", icon: <Icon.layers size={14} />, note: session.end_reason ? session.end_reason.replaceAll("_", " ") : undefined },
      ]} />

      <div className="grid gap-x-7 2xl:grid-cols-2">
        <div>
          <SectionHead title="Transcript" />
          <ol className="card max-h-[420px] space-y-3 overflow-y-auto p-4">
            {turns.length === 0 && <li className="py-6 text-center text-sm text-muted">No turns.</li>}
            {turns.map((turn) => (
              <li key={turn.turn_id} className="flex gap-3 text-sm">
                <span className="mono w-[62px] flex-none pt-0.5 text-muted">{formatTime(turn.started_at)}</span>
                <span className={`flex-none pt-0.5 ${turn.role === "assistant" ? "text-accent" : "text-ink"}`} title={turn.role}>
                  {turn.role === "assistant" ? <Icon.wave size={15} /> : <Icon.user size={15} />}<span className="sr-only">{turn.role}</span>
                </span>
                <span className="min-w-0">{turn.text}{turn.status === "interrupted" && <span className="text-muted" title="Only this part was heard"> (cut)</span>}</span>
              </li>
            ))}
          </ol>
        </div>
        <div>
          <SectionHead title="Reply latency" />
          <div className="card max-h-[420px] overflow-y-auto p-4">
            {assistant.length === 0 && <p className="py-6 text-center text-sm text-muted">No replies.</p>}
            <ul className="space-y-3">
              {assistant.map((turn) => {
                const m = turn.metrics;
                const bar = (value: number | undefined, color: string) => (
                  <span className="block h-1.5 rounded-full" style={{ width: `${Math.max(1, ((value ?? 0) / maxBar) * 100)}%`, background: color, opacity: value ? 1 : 0.15 }} />
                );
                return (
                  <li key={turn.turn_id}>
                    <p className="mb-1 truncate text-[13px] text-muted">{turn.text || "(no text)"}</p>
                    <div className="grid grid-cols-[130px_1fr_64px] items-center gap-x-3 gap-y-1 text-[12px]">
                      <span className="text-muted">First token</span>{bar(m.llm_first_token_ms, "var(--color-series-3)")}<span className="mono text-right">{formatMs(m.llm_first_token_ms)}</span>
                      <span className="text-muted">First audio</span>{bar(m.tts_first_audio_ms, "var(--color-series-1)")}<span className="mono text-right">{formatMs(m.tts_first_audio_ms)}</span>
                      <span className="text-muted">Whole reply</span>{bar(m.total_ms, "color-mix(in srgb, var(--color-tint) 50%, transparent)")}<span className="mono text-right">{formatMs(m.total_ms)}</span>
                    </div>
                  </li>
                );
              })}
            </ul>
            {assistant.length > 0 && <p className="mt-3 text-[12px] text-muted" title="Measured from the start of the reply; whole reply includes playback.">From reply start · incl. playback</p>}
          </div>
        </div>
      </div>

      <SectionHead title="Events" />
      <EventTimeline events={events} />
    </>
  );
}
