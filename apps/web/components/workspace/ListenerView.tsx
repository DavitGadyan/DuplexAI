"use client";

import { useSessionState, useVoiceClient, useVoiceSession } from "@duplexai/react";
import { useState, type FormEvent } from "react";
import { WithRail } from "../shell/Shell";
import { Icon } from "../ui/icons";
import { Chip, IconChip, PageHeader, Stepper, Toggle } from "../ui/primitives";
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
        <h2 className="mb-2 flex items-center gap-2 text-base font-medium"><Icon.brain size={15} className="text-accent2" /> {latest?.final ? "Final summary" : "Running summary"}</h2>
        <div className="card p-4 text-sm" aria-live="polite">
          {latest ? latest.summary : <span className="text-muted" title="Written by the reasoning agent on a local model after the first few segments.">Appears after a few segments.</span>}
        </div>
      </section>
      <section aria-label="Topics">
        <h2 className="mb-2 flex items-center gap-2 text-base font-medium"><Icon.layers size={15} className="text-accent" /> Topics</h2>
        <div className="card flex min-h-[52px] flex-wrap gap-2 p-3">
          {latest?.topics?.length ? latest.topics.map((t) => <Chip key={t}>{t}</Chip>) : <span className="text-[13px] text-muted">None yet.</span>}
        </div>
      </section>
      <section aria-label="Action items">
        <h2 className="mb-2 flex items-center gap-2 text-base font-medium"><Icon.checkCircle size={15} className="text-accent2" /> Action items</h2>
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
          <h2 className="mb-2 flex items-center gap-2 text-base font-medium"><Icon.bolt size={15} className="text-accent" /> Suggestions</h2>
          <ul className="card space-y-1.5 p-3 text-sm">{latest.coaching.map((c, i) => (<li key={i} className="flex gap-2"><span className="dot mt-2" data-tone="accent" style={{ width: 5, height: 5 }} />{c}</li>))}</ul>
        </section>
      ) : null}
    </>
  );

  return (
    <WithRail rail={rail} header={(
      <PageHeader title="Listener" icon={<Icon.ear size={20} />} subtitle="Transcribes and summarises · never speaks">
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
          <Stepper steps={STEPS} current={step} />
          <h3 className="mb-3 flex items-center gap-2 text-lg font-medium"><Icon.shield size={18} className="text-accent" /> Consent</h3>
          <Toggle checked={consent} onChange={setConsent} label="Everyone in this conversation has agreed to be transcribed" />
          <div className="mt-4 flex flex-wrap gap-2">
            <IconChip icon={<Icon.globeOff size={12} />} tone="ok" title="Audio is transcribed by a local model.">local model</IconChip>
            <IconChip icon={<Icon.micOff size={12} />} title="Audio is not recorded; only the transcript is kept.">audio not stored</IconChip>
            <IconChip icon={<Icon.clock size={12} />} title="Transcripts and summaries are removed by the project's retention policy.">retention policy</IconChip>
            <IconChip icon={<Icon.user size={12} />} title="Speakers get a session label only: nobody is identified by voice.">no voice ID</IconChip>
          </div>
          {otherSessionLive && <p className="mt-3 inline-flex items-center gap-1.5 text-[13px] text-warn" role="status"><Icon.alert size={13} /> Ends the live voice session.</p>}
          {problem && <p className="mt-3 text-[13px] text-danger" role="alert">{problem}</p>}
          <div className="mt-5 grid grid-cols-2 gap-3">
            <button type="button" className="btn btn-light" onClick={() => setConsent(false)} disabled={!consent}>Clear</button>
            <button type="button" className="btn btn-primary inline-flex items-center justify-center gap-1.5" onClick={start} disabled={!consent || busy}><Icon.ear size={15} /> {busy ? "Starting…" : "Start listening"}</button>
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
              <input id="listener-typed" className="field" placeholder="Or type a segment" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
              <button type="submit" className="icon-btn" disabled={!typed.trim()} aria-label="Add segment"><Icon.send /></button>
            </form>
          </div>
          <p className="mt-2 inline-flex items-center gap-1.5 text-[13px] text-muted" title="Diarization is not supported by the current speech model, so every segment carries the same label."><Icon.user size={13} /> One session-level speaker label</p>
        </section>
      )}
    </WithRail>
  );
}
