"use client";

import { useSessionState, useVoiceClient, useVoiceSession } from "@duplexai/react";
import { useState, type FormEvent } from "react";
import { WithRail } from "../shell/Shell";
import { Icon } from "../ui/icons";
import { Chip, NoteBox, PageHeader, Stepper, Toggle } from "../ui/primitives";
import { formatTime } from "@/lib/format";
import { Waveform } from "../voice/panels";
import { endSession } from "../voice/VoiceRoot";

const STEPS = ["Consent", "Listening", "Summary"];

export function ListenerView() {
  const client = useVoiceClient();
  const session = useVoiceSession();
  const insights = useSessionState((s) => s.insights);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [stopped, setStopped] = useState(false);
  const [typed, setTyped] = useState("");

  const isListener = session.effectiveMode === "listener";
  const live = isListener && (session.status === "connected" || session.status === "reconnecting");
  const otherSessionLive = !isListener && session.status === "connected";
  const latest = insights[insights.length - 1];
  const step = !live ? (stopped && latest ? 2 : 0) : stopped ? 2 : 1;
  const segments = isListener ? session.transcript.filter((t) => t.role === "user") : [];

  const start = async () => {
    setBusy(true);
    setProblem(null);
    setStopped(false);
    try {
      // Consent is recorded on the session before any audio is sent; the server refuses audio without it.
      await session.connect({ mode: "listener", consent: { listening_consent: true, granted_by: "workspace-user" }, context: { page: "/listener" } });
      await session.startMicrophone();
    } catch (error) {
      const name = error instanceof DOMException ? error.name : "";
      setProblem(name === "NotAllowedError" ? "Microphone access was blocked. Allow it in the browser's site settings. You can still add segments by typing."
        : error instanceof Error ? error.message : "Listening could not be started.");
    } finally {
      setBusy(false);
    }
  };
  const stop = async () => {
    setStopped(true);
    await session.stopMicrophone(); // audio.stop asks the reasoning agent for a final summary
  };
  const finish = async () => {
    const id = session.sessionId;
    await session.disconnect();
    await endSession(id);
  };
  const addTyped = (event: FormEvent) => {
    event.preventDefault();
    if (client.sendText(typed)) setTyped("");
  };

  const rail = (
    <>
      <section aria-label="Running summary">
        <h2 className="mb-2 text-base font-medium">{latest?.final ? "Final summary" : "Running summary"}</h2>
        <div className="card p-4 text-sm" aria-live="polite">
          {latest ? latest.summary : <span className="text-muted">A summary appears after the first few segments. It is written by the reasoning agent, on a local model.</span>}
        </div>
      </section>
      <section aria-label="Topics">
        <h2 className="mb-2 text-base font-medium">Topics</h2>
        <div className="card flex min-h-[52px] flex-wrap gap-2 p-3">
          {latest?.topics?.length ? latest.topics.map((t) => <Chip key={t}>{t}</Chip>) : <span className="text-[13px] text-muted">None yet.</span>}
        </div>
      </section>
      <section aria-label="Action items">
        <h2 className="mb-2 text-base font-medium">Action items</h2>
        {latest?.action_items?.length ? (
          <ul className="space-y-2">
            {latest.action_items.map((item, i) => (
              <li key={i} className="card enter p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2"><span className="dot mt-1.5" data-tone="teal" /><p className="text-sm">{String(item.text ?? "")}</p></div>
                  {item.owner_label ? <Chip tone="muted">{String(item.owner_label)}</Chip> : null}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <div className="card p-3 text-[13px] text-muted">None yet.</div>
        )}
      </section>
      {latest?.coaching?.length ? (
        <section aria-label="Suggestions">
          <h2 className="mb-2 text-base font-medium">Suggestions</h2>
          <ul className="card space-y-1.5 p-3 text-sm">{latest.coaching.map((c, i) => (<li key={i} className="flex gap-2"><span className="dot mt-2" data-tone="accent" style={{ width: 5, height: 5 }} />{c}</li>))}</ul>
        </section>
      ) : null}
    </>
  );

  return (
    <WithRail rail={rail} header={(
      <PageHeader title="Listener" subtitle="Passive mode for meetings and calls: it transcribes and summarises, and never speaks.">
        {live && (
          <div className="flex items-center gap-3">
            {/* Persistent, unmissable state: people must be able to see that they are being transcribed. */}
            {session.micActive ? <Chip tone="accent" live>Listening and transcribing</Chip> : <Chip tone="muted">Microphone off</Chip>}
            {session.micActive
              ? <button type="button" className="btn btn-light btn-sm" onClick={stop}><Icon.stop size={14} /> Stop listening</button>
              : <button type="button" className="btn btn-ghost btn-sm" onClick={finish}>End session</button>}
          </div>
        )}
      </PageHeader>
    )}>

      {!live ? (
        <div className="card-accent mx-auto max-w-[640px] p-6">
          <h2 className="mb-5 text-2xl font-medium">Before you start listening</h2>
          <Stepper steps={STEPS} current={step} />
          <h3 className="mb-3 text-lg font-medium">Step 1: Confirm consent</h3>
          <Toggle checked={consent} onChange={setConsent} label="Everyone in this conversation has agreed to be transcribed" />
          <div className="mt-4">
            <NoteBox title="What happens to the audio">
              Audio is transcribed by a local model and is not recorded. Transcripts and summaries are stored with this session and removed by the project's retention policy.
              Speakers get a session label only: the system does not identify anyone by voice.
            </NoteBox>
          </div>
          {otherSessionLive && <p className="mt-3 text-[13px] text-warn" role="status">A voice session is live. Starting the listener ends it.</p>}
          {problem && <p className="mt-3 text-[13px] text-danger" role="alert">{problem}</p>}
          <div className="mt-5 grid grid-cols-2 gap-3">
            <button type="button" className="btn btn-light" onClick={() => setConsent(false)} disabled={!consent}>Clear</button>
            <button type="button" className="btn btn-primary" onClick={start} disabled={!consent || busy}>{busy ? "Starting…" : "Start listening"}</button>
          </div>
        </div>
      ) : (
        <section aria-label="Live transcript">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-2xl font-medium">Live transcript</h2>
            <Waveform active={session.micActive} />
          </div>
          <div className="card p-4">
            <ol className="max-h-[52vh] min-h-[280px] space-y-3 overflow-y-auto pr-1" aria-live="polite">
              {segments.length === 0 && !session.partial && <li className="grid min-h-[240px] place-items-center text-sm text-muted">Waiting for speech…</li>}
              {segments.map((segment) => (
                <li key={segment.id} className="enter flex items-start gap-3">
                  <span className="mono mt-1 flex-none text-muted">{formatTime(segment.at)}</span>
                  <Chip tone="muted">{segment.speakerLabel ?? "speaker"}</Chip>
                  <p className="text-sm">{segment.text}</p>
                </li>
              ))}
              {session.partial && <li className="flex items-start gap-3 opacity-70"><span className="mono mt-1 flex-none text-muted">now</span><p className="text-sm">{session.partial}</p></li>}
            </ol>
            <form onSubmit={addTyped} className="mt-3 flex items-center gap-2">
              <label className="sr-only" htmlFor="listener-typed">Add a transcript segment by typing</label>
              <input id="listener-typed" className="field" placeholder="No microphone? Type a segment to add it to the transcript" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
              <button type="submit" className="icon-btn" disabled={!typed.trim()} aria-label="Add segment"><Icon.send /></button>
            </form>
          </div>
          <p className="mt-2 text-[13px] text-muted">Speaker labels are per session and are not identities. Diarization is not supported by the current speech model, so every segment carries the same label.</p>
        </section>
      )}
    </WithRail>
  );
}
