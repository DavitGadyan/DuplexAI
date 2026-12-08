"use client";

import { useEffect, useMemo, useState } from "react";
import { Icon } from "../ui/icons";
import { Segmented } from "../ui/primitives";
import { formatTime } from "@/lib/format";

export interface StoredEvent {
  event_id: string; event_type: string; sequence: number; timestamp: string; source: string;
  turn_id: string | null; task_id: string | null; trace_id: string | null; payload: Record<string, unknown>;
}

type Category = "all" | "speech" | "agent" | "task" | "app";
const CATEGORY: Record<Exclude<Category, "all">, (t: string) => boolean> = {
  speech: (t) => /^(speech|transcript|audio|turn)\./.test(t),
  agent: (t) => /^agent\.(response|interrupted)/.test(t),
  task: (t) => /^(task|tool)\./.test(t) || t === "agent.delegate",
  app: (t) => /^(app|agent\.action)/.test(t),
};
/** One icon per event family, so the list scans without reading every name. */
function familyIcon(t: string) {
  if (/(failed|error|rejected|denied)/.test(t)) return Icon.alert;
  if (/^speech\./.test(t)) return Icon.mic;
  if (/^transcript\./.test(t)) return Icon.quote;
  if (/^audio\./.test(t)) return Icon.wave;
  if (/^turn\./.test(t)) return Icon.chat;
  if (/^tool\./.test(t)) return Icon.tools;
  if (/^task\./.test(t) || t === "agent.delegate") return Icon.brain;
  if (/^(app|agent\.action)/.test(t)) return Icon.route;
  if (/^agent\./.test(t)) return Icon.agent;
  if (/^session\./.test(t)) return Icon.sessions;
  if (/^listener\./.test(t)) return Icon.ear;
  return Icon.bolt;
}
const tone = (t: string) => (/(failed|error|rejected|denied)/.test(t) ? "danger" : /(cancelled|interrupted|superseded)/.test(t) ? "warn" : /^(task|tool)|delegate/.test(t) ? "teal" : /^agent\.response|^audio\.output/.test(t) ? "accent" : /^(app|agent\.action)/.test(t) ? "info" : "muted");

/** Persisted events in sequence order, filterable, with a replay cursor that steps through them. */
export function EventTimeline({ events }: { events: StoredEvent[] }) {
  const [category, setCategory] = useState<Category>("all");
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const shown = useMemo(() => (category === "all" ? events : events.filter((e) => CATEGORY[category](e.event_type))), [events, category]);

  useEffect(() => {
    if (!playing) return;
    if (cursor !== null && cursor >= shown.length - 1) { setPlaying(false); return; }
    const timer = window.setTimeout(() => setCursor((c) => (c === null ? 0 : c + 1)), 350);
    return () => window.clearTimeout(timer);
  }, [playing, cursor, shown.length]);
  useEffect(() => {
    if (cursor !== null) document.getElementById(`evt-${shown[cursor]?.event_id}`)?.scrollIntoView({ block: "nearest" });
  }, [cursor, shown]);

  const first = events[0] ? new Date(events[0].timestamp).getTime() : 0;
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <Segmented label="Event category" value={category} onChange={(v) => { setCategory(v); setCursor(null); setPlaying(false); }}
          options={[{ value: "all", label: `All ${events.length}` }, { value: "speech", label: "Speech" }, { value: "agent", label: "Agent" }, { value: "task", label: "Tasks" }, { value: "app", label: "App" }]} />
        <div className="flex items-center gap-2">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => { if (!playing && (cursor === null || cursor >= shown.length - 1)) setCursor(null); setPlaying((p) => !p); }} disabled={shown.length === 0}>
            {playing ? <><Icon.stop size={13} /> Pause</> : <><Icon.play size={13} /> Replay</>}
          </button>
          {cursor !== null && <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setCursor(null); setPlaying(false); }} aria-label="Show all events"><Icon.eye size={13} /> All</button>}
        </div>
      </div>
      <ol className="card max-h-[560px] divide-y divide-stroke overflow-y-auto">
        {shown.length === 0 && <li className="p-6 text-center text-sm text-muted">No events in this category.</li>}
        {shown.map((event, i) => {
          const future = cursor !== null && i > cursor;
          return (
            <li key={event.event_id} id={`evt-${event.event_id}`} className={`transition-opacity ${future ? "opacity-25" : ""} ${cursor === i ? "bg-tint/[0.05]" : ""}`}>
              <details className="group">
                <summary className="flex cursor-pointer list-none items-center gap-3 px-4 py-2 hover:bg-tint/[0.03]">
                  <span className="mono w-9 flex-none text-right text-muted">{event.sequence}</span>
                  <span className="mono w-[68px] flex-none text-muted">{formatTime(event.timestamp)}</span>
                  <span className="mono hidden w-[62px] flex-none text-muted sm:block">+{((new Date(event.timestamp).getTime() - first) / 1000).toFixed(1)}s</span>
                  {(() => {
                    const FamilyIcon = familyIcon(event.event_type);
                    const t = tone(event.event_type);
                    return <span className="flex-none" style={{ color: `var(--color-${t === "teal" ? "accent2" : t})` }}><FamilyIcon size={14} /></span>;
                  })()}
                  <span className="mono min-w-0 flex-1 truncate" title={event.source}>{event.event_type}</span>
                  <span className="text-muted transition-transform group-open:rotate-90"><Icon.chevronRight size={14} /></span>
                </summary>
                <div className="border-t border-stroke bg-well px-4 py-3">
                  <dl className="mono mb-2 flex flex-wrap gap-x-5 gap-y-1 text-muted">
                    {event.turn_id && <div>turn <span className="text-ink">{event.turn_id}</span></div>}
                    {event.task_id && <div>task <span className="text-ink">{event.task_id}</span></div>}
                    {event.trace_id && <div>trace <span className="text-ink">{event.trace_id}</span></div>}
                  </dl>
                  <pre className="mono overflow-x-auto whitespace-pre-wrap break-words text-ink/85">{JSON.stringify(event.payload, null, 2)}</pre>
                </div>
              </details>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
