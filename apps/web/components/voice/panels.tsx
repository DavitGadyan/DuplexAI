"use client";

import { useAudioLevels, useBackgroundTasks, useSessionState, useVoiceClient, useVoiceSession } from "@duplexai/react";
import type { DuplexEvent, TaskState } from "@duplexai/voice-sdk";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Icon } from "../ui/icons";
import { Chip, Clamp, Segmented, type Tone } from "../ui/primitives";
import { formatMs, formatTime } from "@/lib/format";
import { endSession } from "./VoiceRoot";
import { useUi } from "./ui-store";

type Mode = "hybrid" | "cascaded" | "native_v2v";

const MODE_HELP: Record<Mode, string> = {
  hybrid: "Instant replies + background research.",
  cascaded: "STT → LLM → TTS, no background agent.",
  native_v2v: "Speech-to-speech; falls back if unavailable.",
};

/* ------------------------------------------------------------------ session controls */

export function SessionControls({ compact = false }: { compact?: boolean }) {
  const client = useVoiceClient();
  const session = useVoiceSession();
  const pathname = usePathname();
  const [mode, setMode] = useState<Mode>("hybrid");
  const [busy, setBusy] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const live = session.status === "connected" || session.status === "connecting" || session.status === "reconnecting";
  // While a session runs, the switch shows the mode that is running, not the one picked for the next session.
  const effective = session.effectiveMode as string | null;
  const liveMode = effective === "hybrid" || effective === "cascaded" || effective === "native_v2v" ? (effective as Mode) : null;
  const listening = live && effective === "listener";
  const restartAsHybrid = async () => {
    setBusy(true);
    const id = session.sessionId;
    await session.disconnect();
    await endSession(id);
    setMode("hybrid");
    try {
      await client.enableAudioOutput().catch(() => undefined);
      await session.connect({ mode: "hybrid", context: { page: pathname } });
    } finally {
      setBusy(false);
    }
  };

  const start = async () => {
    setBusy(true);
    setStartError(null);
    try {
      // Called from the click, so the browser lets audio output start.
      await client.enableAudioOutput().catch(() => undefined);
      await session.connect({ mode, context: { page: pathname } });
    } catch (error) {
      setStartError(error instanceof Error ? error.message : "Could not start the session.");
    } finally {
      setBusy(false);
    }
  };
  const end = async () => {
    setBusy(true);
    const id = session.sessionId;
    await session.disconnect();
    await endSession(id);
    setBusy(false);
  };

  const statusTone: Tone = session.status === "connected" ? "ok" : session.status === "error" ? "danger" : session.status === "idle" || session.status === "ended" ? "muted" : "warn";
  const statusLabel = { idle: "Not connected", connecting: "Connecting", connected: "Live", reconnecting: "Reconnecting", ended: "Ended", error: "Connection lost" }[session.status];

  return (
    <section aria-label="Voice session" className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-medium">Voice session</h2>
        <Chip tone={statusTone} live={session.status === "connected"}>{statusLabel}</Chip>
      </div>
      <div className={`flex flex-wrap items-center gap-2 ${compact ? "" : "justify-between"}`}>
        <Segmented label="Execution mode" value={live && liveMode ? liveMode : mode} onChange={setMode}
          options={[
            { value: "hybrid", label: "Hybrid", disabled: live, title: MODE_HELP.hybrid },
            { value: "cascaded", label: "Cascaded", disabled: live, title: MODE_HELP.cascaded },
            { value: "native_v2v", label: "Native", disabled: live, title: MODE_HELP.native_v2v },
          ]} />
        {live ? (
          <button type="button" className="btn btn-ghost btn-sm" onClick={end} disabled={busy}>End session</button>
        ) : (
          <button type="button" className="btn btn-primary btn-sm" onClick={start} disabled={busy}>{busy ? "Starting…" : "Start session"}</button>
        )}
      </div>
      {!live && <p className="text-[13px] text-muted">{MODE_HELP[mode]}</p>}
      {listening && (
        <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-[13px]">
          <span className="inline-flex items-center gap-2"><Icon.ear size={15} /> Listener · silent: transcribes, never replies</span>
          <button type="button" className="btn btn-primary btn-sm" onClick={restartAsHybrid} disabled={busy}>Talk instead</button>
        </div>
      )}
      {startError && <p role="alert" className="text-[13px] text-danger">{startError}</p>}
      {session.fallbackReason && live && (
        <p className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-[13px]" role="status">
          Running in <strong>{session.effectiveMode}</strong> mode. {session.fallbackReason}.
        </p>
      )}
      {session.status === "ended" && session.endReason && <p className="text-[13px] text-muted">Session ended: {session.endReason.replaceAll("_", " ")}.</p>}
    </section>
  );
}

/* ------------------------------------------------------------------ agents */

export function AgentCards() {
  const agentState = useSessionState((s) => s.agentState);
  const status = useSessionState((s) => s.status);
  const effectiveMode = useSessionState((s) => s.effectiveMode);
  const { active } = useBackgroundTasks();
  const connected = status === "connected";
  const voice = !connected ? { label: "Offline", tone: "muted" as Tone }
    : effectiveMode === "listener" ? { label: "Listening only", tone: "warn" as Tone }
    : { idle: { label: "Ready", tone: "ok" as Tone }, listening: { label: "Listening", tone: "accent" as Tone }, thinking: { label: "Thinking", tone: "accent" as Tone }, speaking: { label: "Speaking", tone: "accent" as Tone } }[agentState];
  const hybrid = effectiveMode === "hybrid" || effectiveMode === "listener";
  const reasoning = !connected ? { label: "Offline", tone: "muted" as Tone }
    : !hybrid ? { label: "Off in this mode", tone: "muted" as Tone }
    : active.length ? { label: `Working on ${active.length}`, tone: "teal" as Tone } : { label: "Idle", tone: "ok" as Tone };
  return (
    <section aria-label="Agents">
      <h2 className="mb-2 text-base font-medium">Agents</h2>
      <div className="grid grid-cols-2 gap-2">
        <AgentCard name="Voice agent" icon={<Icon.wave size={22} />} color="var(--color-accent)" {...voice} live={connected && agentState !== "idle"} />
        <AgentCard name="Reasoning agent" icon={<Icon.brain size={22} />} color="var(--color-accent2)" {...reasoning} live={connected && active.length > 0} />
      </div>
    </section>
  );
}

function AgentCard({ name, icon, color, label, tone, live }: { name: string; icon: React.ReactNode; color: string; label: string; tone: Tone; live: boolean }) {
  return (
    <div className="card flex flex-col items-center gap-1.5 px-2 py-3 text-center">
      <span style={{ color }}>{icon}</span>
      <span className="text-sm">{name}</span>
      <span className="flex items-center gap-1.5 text-xs text-muted" aria-live="polite">
        <span className="dot" data-tone={tone} data-live={live || undefined} style={{ width: 6, height: 6 }} />
        {label}
      </span>
    </div>
  );
}

/* ------------------------------------------------------------------ conversation */

export function Waveform({ active }: { active: boolean }) {
  const levels = useAudioLevels(active);
  const userSpeaking = useSessionState((s) => s.userSpeaking);
  const agentState = useSessionState((s) => s.agentState);
  const history = useRef<number[]>(Array(28).fill(0));
  const speaking = agentState === "speaking";
  const level = speaking ? levels.output : levels.input;
  history.current = [...history.current.slice(1), active ? level : 0];
  const color = speaking ? "var(--color-accent)" : userSpeaking ? "var(--color-ink)" : "var(--color-muted)";
  return (
    <div className="flex h-8 items-center gap-[3px]" aria-hidden="true">
      {history.current.map((v, i) => (
        <span key={i} className="w-[3px] rounded-full transition-[height] duration-100" style={{ height: `${Math.max(3, Math.min(1, v) * 32)}px`, background: color, opacity: 0.35 + (i / 28) * 0.65 }} />
      ))}
    </div>
  );
}

export function Conversation({ tall = false }: { tall?: boolean }) {
  const session = useVoiceSession();
  const client = useVoiceClient();
  const [text, setText] = useState("");
  const [micError, setMicError] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const connected = session.status === "connected";

  useEffect(() => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [session.transcript, session.partial]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (session.sendText(text)) setText("");
  };
  const toggleMic = async () => {
    setMicError(null);
    try {
      if (session.micActive) await session.stopMicrophone();
      else await session.startMicrophone();
    } catch (error) {
      const name = error instanceof DOMException ? error.name : "";
      setMicError(name === "NotAllowedError" ? "Microphone access was blocked. Allow it in the browser's site settings, or type instead."
        : name === "NotFoundError" ? "No microphone was found. You can type instead."
        : error instanceof Error ? error.message : "The microphone could not be started.");
      void client.stopMicrophone().catch(() => undefined);
    }
  };

  return (
    <section aria-label="Conversation" className="flex min-h-0 flex-col">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h2 className={tall ? "text-2xl font-medium" : "text-base font-medium"}>Conversation</h2>
        <Waveform active={connected && (session.micActive || session.isSpeaking)} />
      </div>
      <div className="card flex min-h-0 flex-1 flex-col p-3">
        <div ref={scroller} className={`flex-1 space-y-3 overflow-y-auto pr-1 ${tall ? "min-h-[380px] max-h-[56vh]" : "h-[250px]"}`} aria-live="polite" aria-label="Transcript">
          {session.transcript.length === 0 && !session.partial && (
            <div className={`grid h-full place-items-center px-6 text-center text-sm text-muted ${tall ? "min-h-[360px]" : "min-h-[230px]"}`}>
              {connected
                ? <span className="flex flex-col items-center gap-2"><Icon.mic size={22} className="text-accent" /><span>Turn the mic on and ask, or type.</span><span className="text-xs">Try: “Why did revenue decline?”</span></span>
                : <span className="flex flex-col items-center gap-2"><Icon.chat size={22} /><span>Start a session to talk.</span></span>}
            </div>
          )}
          {session.transcript.map((entry) => (
            <Bubble key={entry.id} role={entry.role} text={entry.text} status={entry.status} reason={entry.reason} at={entry.at} ttfa={entry.metrics?.time_to_first_audio_ms} />
          ))}
          {session.partial && <Bubble role="user" text={session.partial} status="streaming" at="" />}
        </div>
        <form onSubmit={submit} className="mt-3 flex items-center gap-2">
          <label className="sr-only" htmlFor={tall ? "composer-tall" : "composer"}>Message</label>
          <input id={tall ? "composer-tall" : "composer"} className="field" placeholder={connected ? "Ask the assistant, or use the microphone" : "Start a session first"}
            value={text} onChange={(e) => setText(e.target.value)} disabled={!connected} autoComplete="off" maxLength={2000} />
          <button type="button" className="icon-btn" onClick={toggleMic} disabled={!connected} aria-pressed={session.micActive}
            aria-label={session.micActive ? "Turn microphone off" : "Turn microphone on"} title={session.micActive ? "Microphone is on" : "Microphone is off"}>
            {session.micActive ? <Icon.mic /> : <Icon.micOff />}
          </button>
          <button type="submit" className="icon-btn" disabled={!connected || !text.trim()} aria-label="Send message"><Icon.send /></button>
        </form>
        {micError && <p role="alert" className="mt-2 text-[13px] text-danger">{micError}</p>}
      </div>
    </section>
  );
}

function Bubble({ role, text, status, reason, at, ttfa }: { role: "user" | "assistant"; text: string; status: string; reason?: string; at: string; ttfa?: number | null }) {
  const user = role === "user";
  const fromTask = reason === "task_result";
  return (
    <div className={`enter flex items-start gap-2 ${user ? "flex-row-reverse" : ""}`}>
      <span className="mt-0.5 grid h-7 w-7 flex-none place-items-center rounded-lg border border-stroke bg-tint/5"
        style={{ color: user ? "var(--color-ink)" : fromTask ? "var(--color-accent2)" : "var(--color-accent)" }}>
        {user ? <Icon.user size={15} /> : fromTask ? <Icon.brain size={15} /> : <Icon.wave size={15} />}
      </span>
      <div className={`max-w-[82%] ${user ? "text-right" : ""}`}>
        <div className={`inline-block rounded-xl px-3 py-2 text-left text-sm ${user ? "bg-tint/10" : "bg-tint/[0.055]"} ${status === "streaming" ? "opacity-80" : ""}`}>
          {text || <span className="text-muted">…</span>}
          {status === "interrupted" && <span className="ml-1 text-muted">(interrupted)</span>}
        </div>
        <div className="mt-1 text-[11px] text-muted">
          {fromTask && <span className="text-accent2">reasoning agent · </span>}
          {formatTime(at)}
          {typeof ttfa === "number" && <span title="Time from the end of your speech to the first audio of the reply"> · <Icon.bolt size={10} className="inline -mt-0.5" /> {formatMs(ttfa)}</span>}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ tasks */

const TASK_TONE: Record<string, Tone> = {
  queued: "muted", running: "teal", waiting_for_tool: "warn", cancellation_requested: "warn", completed: "ok", failed: "danger", cancelled: "muted",
};
const TASK_LABEL: Record<string, string> = {
  queued: "Queued", running: "Running", waiting_for_tool: "Needs approval", cancellation_requested: "Cancelling", completed: "Done", failed: "Failed", cancelled: "Cancelled",
};

export function TaskCards({ limit = 4 }: { limit?: number }) {
  const { tasks, cancelTask } = useBackgroundTasks();
  const shown = useMemo(() => tasks.filter((t) => t.kind === "research").slice(-limit).reverse(), [tasks, limit]);
  return (
    <section aria-label="Background tasks">
      <h2 className="mb-2 flex items-center gap-2 text-base font-medium"><Icon.brain size={15} className="text-accent2" /> Background tasks</h2>
      {shown.length === 0 ? (
        <div className="card p-3 text-[13px] text-muted" title="Ask for something that needs documents or data; the reasoning agent picks it up here.">Nothing delegated yet.</div>
      ) : (
        <ul className="space-y-2">{shown.map((task) => (<TaskCard key={task.taskId} task={task} onCancel={() => cancelTask(task.taskId)} />))}</ul>
      )}
    </section>
  );
}

function TaskCard({ task, onCancel }: { task: TaskState; onCancel: () => void }) {
  const running = ["queued", "running", "waiting_for_tool"].includes(task.status);
  const tone = TASK_TONE[task.status] ?? "muted";
  const error = task.error as { message?: string; code?: string } | undefined;
  const answer = (task.result as { answer?: string } | undefined)?.answer;
  return (
    <li className="card enter p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <span className="dot mt-1.5" data-tone={tone} data-live={task.status === "running" || undefined} />
          <p className="min-w-0 break-words text-sm">{task.title || task.query}</p>
        </div>
        <Chip tone={tone}>{TASK_LABEL[task.status] ?? task.status}</Chip>
      </div>
      {task.constraints.length > 0 && <p className="mt-1 pl-4 text-[13px] text-accent2">+ {task.constraints.join("; ")}</p>}
      {running && (
        <div className="mt-2 pl-4">
          <div className="meter" data-tone="teal" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={task.progress?.percent ?? 0} aria-label="Task progress">
            <i style={{ width: `${task.progress?.percent ?? 4}%` }} />
          </div>
          <div className="mt-1.5 flex items-center justify-between gap-2">
            <span className="text-[13px] text-muted">{task.progress?.message ?? "Waiting…"}</span>
            <button type="button" className="icon-btn is-sm" onClick={onCancel} aria-label="Cancel task" title="Cancel task"><Icon.close size={14} /></button>
          </div>
        </div>
      )}
      {task.status === "completed" && answer && <p className="mt-1 line-clamp-2 pl-4 text-[13px] text-muted" title={answer}>{answer}</p>}
      {task.status === "failed" && <p className="mt-1 pl-4 text-[13px] text-danger">{error?.message ?? "Failed."}</p>}
      <p className="mt-1.5 flex flex-wrap items-center gap-x-3 pl-4 text-[11px] text-muted">
        <span>v{task.version}</span>
        {task.staleVersions.length > 0 && <span title="Stale results discarded">{task.staleVersions.length} stale</span>}
        {task.durationMs ? <span className="inline-flex items-center gap-1"><Icon.clock size={11} /> {formatMs(task.durationMs)}</span> : null}
        <span>{formatTime(task.updatedAt)}</span>
      </p>
    </li>
  );
}

/* ------------------------------------------------------------------ event log */

const LOG_SKIP = new Set(["agent.response.delta", "transcript.partial", "agent.state"]);

const EVENT_ICON: Record<string, (p: { size?: number }) => React.ReactNode> = {
  "transcript.final": Icon.user, "agent.response.completed": Icon.wave, "agent.interrupted": Icon.stop, "audio.output.cancelled": Icon.stop,
  "agent.delegate": Icon.brain, "task.progress": Icon.route, "task.completed": Icon.checkCircle, "task.failed": Icon.xCircle,
  "task.superseded": Icon.refresh, "tool.completed": Icon.tools, "tool.requested": Icon.tools, "tool.denied": Icon.lock, "tool.failed": Icon.xCircle,
  "agent.action": Icon.bolt, "agent.action.rejected": Icon.xCircle, "app.event": Icon.dashboard, error: Icon.alert, "listener.insight": Icon.ear,
};

function describe(event: DuplexEvent): { text: string; tone: Tone } {
  const p = event.payload as Record<string, unknown>;
  const s = (v: unknown) => (typeof v === "string" ? v : "");
  switch (event.event_type) {
    case "transcript.final": return { text: `heard “${s(p.text).slice(0, 48)}”`, tone: "muted" };
    case "agent.response.completed": return { text: `reply ${s(p.status)}${p.route ? ` · ${s(p.route)}` : ""}`, tone: p.status === "interrupted" ? "warn" : "accent" };
    case "agent.interrupted": return { text: `interrupted after ${p.played_ms} ms`, tone: "warn" };
    case "audio.output.cancelled": return { text: `playback cancelled (${s(p.reason)})`, tone: "warn" };
    case "agent.delegate": return { text: `delegated v${p.task_version}: ${s(p.query).slice(0, 40)}`, tone: "teal" };
    case "task.progress": return { text: s(p.message) || s(p.step), tone: "teal" };
    case "task.completed": return { text: "task completed", tone: "ok" };
    case "task.failed": return { text: `task failed: ${s((p.error as Record<string, unknown>)?.code)}`, tone: "danger" };
    case "task.superseded": return { text: `stale result v${p.stale_version} discarded`, tone: "warn" };
    case "tool.completed": return { text: `${s(p.tool_name)} · ${s(p.result_summary).slice(0, 44)}`, tone: "ok" };
    case "tool.requested": return { text: `${s(p.tool_name)} requested${p.requires_approval ? " (needs approval)" : ""}`, tone: p.requires_approval ? "warn" : "teal" };
    case "tool.denied": return { text: `${s(p.tool_name)} declined`, tone: "warn" };
    case "tool.failed": return { text: `${s(p.tool_name)} failed`, tone: "danger" };
    case "agent.action": return { text: `action ${s((p.action as Record<string, unknown>)?.name)}`, tone: "info" };
    case "agent.action.rejected": return { text: `action rejected: ${s(p.action_name)} (${s(p.reason)})`, tone: "danger" };
    case "app.event": return { text: s(p.name), tone: "muted" };
    case "error": return { text: `${s(p.component)}: ${s(p.code)}`, tone: "danger" };
    default: return { text: event.event_type, tone: "muted" };
  }
}

export function EventLog({ rows = 7 }: { rows?: number }) {
  const events = useSessionState((s) => s.events);
  const sessionId = useSessionState((s) => s.sessionId);
  const shown = useMemo(() => events.filter((e) => !LOG_SKIP.has(e.event_type)).slice(-rows).reverse(), [events, rows]);
  return (
    <section aria-label="Event log">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="flex items-center gap-2 text-base font-medium"><Icon.sessions size={15} className="text-accent" /> Event log</h2>
        {sessionId && <Link className="inline-flex items-center gap-1 text-[13px] text-accent hover:underline" href={`/console/sessions/${sessionId}`}>Timeline <Icon.arrowUpRight size={12} /></Link>}
      </div>
      <div className="card px-3 py-2">
        {shown.length === 0 && <p className="py-2 text-[13px] text-muted">No events yet.</p>}
        <ul>
          {shown.map((event) => {
            const d = describe(event);
            const EventIcon = EVENT_ICON[event.event_type];
            return (
              <li key={event.event_id} className="enter flex h-[30px] items-center justify-between gap-3" title={event.event_type}>
                <span className="mono flex-none text-muted">{formatTime(event.timestamp)}</span>
                <span className="mono flex min-w-0 items-center gap-2">
                  {EventIcon
                    ? <span className="flex-none" style={{ color: `var(--color-${d.tone === "teal" ? "accent2" : d.tone === "muted" ? "muted" : d.tone})` }}><EventIcon size={13} /></span>
                    : <span className="dot" data-tone={d.tone} style={{ width: 6, height: 6 }} />}
                  <span className="truncate">{d.text}</span>
                </span>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ result cards (ui.show_card) */

export function ResultCards() {
  const ui = useUi();
  const cards = ui.state.cards;
  if (cards.length === 0) return null;
  return (
    <div className="space-y-3">
      {cards.map((card) => (
        <article key={card.cardId} className="card enter p-4" style={{ borderColor: "color-mix(in srgb, var(--color-accent2) 40%, transparent)" }}>
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-start gap-2">
              <span className="mt-0.5 text-accent2"><Icon.brain /></span>
              <h3 className="text-base font-medium">{card.title}</h3>
            </div>
            <div className="flex flex-none items-center gap-2">
              {/* Reported by the model about its own answer. Shown neutrally: it is not a measured accuracy. */}
              {typeof card.confidence === "number" && (
                <span title="Model-reported confidence (not a measured accuracy)"><Chip tone={card.confidence < 0.4 ? "warn" : "muted"}><Icon.gauge size={12} /> {Math.round(card.confidence * 100)}%</Chip></span>
              )}
              <button type="button" className="icon-btn is-sm" aria-label="Dismiss result" onClick={() => ui.dismissCard(card.cardId)}><Icon.close size={14} /></button>
            </div>
          </div>
          <Clamp lines={3} className="mt-2 text-sm text-ink/90">{card.body}</Clamp>
          {card.findings.length > 0 && (
            <ul className="mt-3 space-y-1.5">
              {card.findings.map((finding, i) => (
                <li key={i} className="flex gap-2 text-sm">
                  <span className="dot mt-2" data-tone="teal" style={{ width: 5, height: 5 }} />
                  <span title={finding.evidence?.length ? finding.evidence.join("; ") : undefined}>{finding.claim}</span>
                </li>
              ))}
            </ul>
          )}
          {card.citations.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1 text-[13px] text-muted"><Icon.quote size={13} /> {card.citations.length}</span>
              {card.citations.map((c, i) => (
                <button key={i} type="button" className="chip hover:border-accent2 hover:text-accent2" title={`Open ${c.title ?? c.source_id}`}
                  onClick={() => ui.openModal("source-viewer", { source_id: c.source_id, locator: c.locator ?? "" })}>
                  <Icon.link size={12} /> {c.title ? c.title.replace(/^Halden Systems /, "") : c.source_id}{c.locator ? ` · ${c.locator}` : ""}
                </button>
              ))}
            </div>
          )}
          {card.followUp && <p className="mt-3 inline-flex items-center gap-1.5 text-[13px] text-muted"><Icon.route size={13} /> {card.followUp}</p>}
        </article>
      ))}
    </div>
  );
}
