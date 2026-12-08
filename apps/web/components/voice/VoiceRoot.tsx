"use client";

import { VoiceProvider, useAgentActions, useSessionState, useVoiceClient } from "@duplexai/react";
import type { ConnectOptions, SessionCredentials, VoiceClientOptions } from "@duplexai/voice-sdk";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Icon } from "../ui/icons";
import { Modal, NoteBox } from "../ui/primitives";
import { UiStoreProvider, useUi, type ResultCard } from "./ui-store";

async function postJson<T>(url: string, body?: unknown): Promise<T> {
  const response = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = (data as { error?: { message?: string; hint?: string } }).error;
    throw new Error([error?.message ?? `Request failed (${response.status})`, error?.hint].filter(Boolean).join(" "));
  }
  return data as T;
}

const clientOptions: VoiceClientOptions = {
  // The browser asks this app's server for a session. The API key stays server-side.
  createSession: (options: ConnectOptions) =>
    postJson<SessionCredentials>("/api/session", { mode: options.mode, context: options.context, consent: options.consent, language: options.language }),
  refreshToken: (sessionId: string) => postJson<{ token: string }>(`/api/session/${encodeURIComponent(sessionId)}/token`),
};

export async function endSession(sessionId: string | null): Promise<void> {
  if (sessionId) await postJson(`/api/session/${encodeURIComponent(sessionId)}/end`).catch(() => undefined);
}

/** Wraps the application: one voice client, one action registry, one UI store. */
export function VoiceRoot({ children }: { children: ReactNode }) {
  return (
    <VoiceProvider options={clientOptions}>
      <UiStoreProvider>
        <ActionBindings />
        {children}
        <ConfirmationDialog />
        <SourceModal />
        <Toasts />
      </UiStoreProvider>
    </VoiceProvider>
  );
}

const str = (v: unknown, max = 2000): string => (typeof v === "string" ? v.slice(0, max) : "");

/**
 * The application's action registry. Each entry is the *only* thing the agent
 * can make this page do under that name. Payloads were already validated
 * against the project's JSON Schema on the server; handlers still read fields
 * defensively and throw on anything they cannot apply, which is reported back
 * to the agent as `app.action_failed`.
 */
function ActionBindings() {
  const router = useRouter();
  const pathname = usePathname();
  const client = useVoiceClient();
  const ui = useUi();
  const uiRef = useRef(ui);
  uiRef.current = ui;
  const status = useSessionState((s) => s.status);

  const handlers = useMemo(() => ({
    "ui.navigate": (payload: Record<string, unknown>) => {
      const path = str(payload.path, 200);
      if (!/^\/[A-Za-z0-9_\-/]*$/.test(path)) throw new Error("only in-app paths are allowed");
      router.push(path);
      return { path };
    },
    "ui.show_card": (payload: Record<string, unknown>) => {
      const card: ResultCard = {
        cardId: str(payload.card_id, 120) || `card-${Date.now()}`,
        title: str(payload.title, 200),
        body: str(payload.body),
        findings: Array.isArray(payload.findings) ? (payload.findings as ResultCard["findings"]).slice(0, 8) : [],
        citations: Array.isArray(payload.citations) ? (payload.citations as ResultCard["citations"]).slice(0, 12) : [],
        confidence: typeof payload.confidence === "number" ? payload.confidence : undefined,
        taskId: str(payload.task_id, 120) || undefined,
        followUp: str(payload.follow_up) || undefined,
        at: Date.now(),
      };
      uiRef.current.showCard(card);
    },
    "ui.update_component": (payload: Record<string, unknown>) => {
      const id = str(payload.component_id, 120);
      if (!["revenue-chart", "reviews-list"].includes(id)) throw new Error(`unknown component "${id}"`);
      uiRef.current.updateComponent(id, (payload.props ?? {}) as Record<string, unknown>);
    },
    "ui.highlight": (payload: Record<string, unknown>) => {
      const target = str(payload.target, 120);
      if (!target) throw new Error("no target");
      uiRef.current.highlight(target, str(payload.note, 200) || undefined, typeof payload.duration_ms === "number" ? payload.duration_ms : 6000);
    },
    "ui.open_modal": (payload: Record<string, unknown>) => {
      const modal = str(payload.modal, 120);
      if (modal !== "source-viewer") throw new Error(`unknown modal "${modal}"`);
      uiRef.current.openModal(modal, (payload.props ?? {}) as Record<string, unknown>);
    },
    "ui.populate_form": (payload: Record<string, unknown>) => {
      const formId = str(payload.form_id, 120);
      if (formId !== "schedule-review") throw new Error(`unknown form "${formId}"`);
      const values: Record<string, string> = {};
      for (const [k, v] of Object.entries((payload.values ?? {}) as Record<string, unknown>)) values[k] = v === null ? "" : String(v);
      uiRef.current.setForm(formId, values, "agent");
    },
    "notification.show": (payload: Record<string, unknown>) => {
      const level = ["info", "success", "warning", "error"].includes(str(payload.level)) ? (str(payload.level) as "info") : "info";
      uiRef.current.toast({ level, title: str(payload.title, 200), message: str(payload.message, 400) || undefined });
    },
    // Consequential actions only arrive here after the user confirmed them.
    "workflow.start": (payload: Record<string, unknown>) => {
      uiRef.current.toast({ level: "success", title: "Workflow started", message: str(payload.workflow, 120) });
    },
    "workflow.cancel": (payload: Record<string, unknown>) => {
      uiRef.current.toast({ level: "info", title: "Workflow cancelled", message: str(payload.workflow_run_id, 120) });
    },
  }), [router]);
  useAgentActions(handlers);

  // Application -> agent: tell the agent which page the user is on.
  useEffect(() => {
    if (status === "connected") client.sendAppEvent("app.page_changed", { path: pathname });
  }, [client, pathname, status]);

  // Surface session-level errors where the user will see them.
  const errors = useSessionState((s) => s.errors);
  const shown = useRef(0);
  useEffect(() => {
    for (const error of errors.slice(shown.current)) {
      uiRef.current.toast({ level: error.retryable ? "warning" : "error", title: error.component ? `${error.component}: ${error.code}` : error.code, message: error.message });
    }
    shown.current = errors.length;
  }, [errors]);
  return null;
}

/** A consequential step waits here until the user approves or declines it. */
function ConfirmationDialog() {
  const { pendingConfirmations, confirm } = useAgentActions();
  const ui = useUi();
  const pending = pendingConfirmations[0];
  const details = (pending?.payload.details ?? {}) as Record<string, unknown>;
  const filled = useRef<string | null>(null);

  // When the step is a review to schedule, show its arguments in the form too.
  useEffect(() => {
    if (!pending || filled.current === pending.actionId) return;
    filled.current = pending.actionId;
    if (typeof details.title === "string" && typeof details.when === "string") {
      ui.setForm("schedule-review", {
        title: details.title, when: details.when,
        attendees: Array.isArray(details.attendees) ? details.attendees.join(", ") : "", notes: typeof details.notes === "string" ? details.notes : "",
      }, "agent");
    }
  }, [pending, details, ui]);

  if (!pending) return null;
  const answer = (approved: boolean) => confirm(pending.actionId, approved);
  return (
    <Modal open onClose={() => answer(false)} title={str(pending.payload.title, 200) || "Confirm"}
      footer={<>
        <button type="button" className="btn btn-light" onClick={() => answer(false)}>{str(pending.payload.reject_label, 40) || "Decline"}</button>
        <button type="button" className="btn btn-primary" onClick={() => answer(true)}>{str(pending.payload.confirm_label, 40) || "Approve"}</button>
      </>}>
      <p className="text-sm text-ink/90">{str(pending.payload.message)}</p>
      {Object.keys(details).length > 0 && (
        <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 rounded-xl border border-stroke bg-well p-3 text-sm">
          {Object.entries(details).slice(0, 8).map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-muted">{key}</dt>
              <dd className="break-words">{Array.isArray(value) ? value.join(", ") : String(value)}</dd>
            </div>
          ))}
        </dl>
      )}
      <p className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-muted" title="This step changes data outside the conversation, so it runs only if you approve it.">
        <span className="inline-flex items-center gap-1.5"><Icon.lock size={13} /> Runs only if you approve</span>
        <span className="inline-flex items-center gap-1.5"><Icon.mic size={13} /> or say yes / no</span>
      </p>
    </Modal>
  );
}

function SourceModal() {
  const ui = useUi();
  const modal = ui.state.modal;
  const sourceId = modal?.modal === "source-viewer" ? str(modal.props.source_id, 120) : "";
  const locator = modal ? str(modal.props.locator, 200) : "";
  const [doc, setDoc] = useState<{ title: string; content: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setDoc(null);
    setError(null);
    if (!sourceId) return;
    let cancelled = false;
    fetch(`/api/demo/reports/${encodeURIComponent(sourceId)}`)
      .then(async (r) => (r.ok ? r.json() : Promise.reject(new Error((await r.json()).error?.message ?? "Could not load the document"))))
      .then((data) => { if (!cancelled) setDoc(data); })
      .catch((e: Error) => { if (!cancelled) setError(e.message); });
    return () => { cancelled = true; };
  }, [sourceId]);
  if (!sourceId) return null;
  return (
    <Modal open onClose={ui.closeModal} title={doc?.title ?? "Source document"} tone="plain" wide>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {!doc && !error && <p className="text-sm text-muted">Loading the document…</p>}
      {doc && <Markdown content={doc.content} highlight={locator} />}
    </Modal>
  );
}

/** Minimal renderer for the report corpus: headings and paragraphs, no HTML passthrough. */
export function Markdown({ content, highlight }: { content: string; highlight?: string }) {
  const blocks = content.split(/\n\s*\n/).map((b) => b.trim()).filter(Boolean);
  let section = "";
  const target = (highlight ?? "").replace(/ \(part \d+\)$/, "");
  return (
    <div className="space-y-3 text-[15px] leading-relaxed">
      {blocks.map((block, i) => {
        const heading = /^(#{1,4})\s+(.*)$/.exec(block);
        if (heading) {
          section = heading[2];
          if (heading[1].length === 1) return null; // the title is already in the page header
          const hit = Boolean(target) && section === target;
          return <h3 key={i} id={encodeURIComponent(section)} className={`pt-3 text-lg font-medium ${hit ? "text-accent2" : ""}`}>{section}</h3>;
        }
        const hit = Boolean(target) && section === target;
        return <p key={i} className={hit ? "rounded-lg border-l-2 border-accent2 bg-accent2/10 px-3 py-2" : "text-ink/85"}>{block}</p>;
      })}
    </div>
  );
}

function Toasts() {
  const ui = useUi();
  const tone = { info: "var(--color-info)", success: "var(--color-ok)", warning: "var(--color-warn)", error: "var(--color-danger)" } as const;
  return (
    <div className="pointer-events-none fixed bottom-5 left-1/2 z-[60] flex w-[min(420px,calc(100vw-32px))] -translate-x-1/2 flex-col gap-2" role="status" aria-live="polite">
      {ui.state.toasts.map((t) => (
        <div key={t.id} className="card enter pointer-events-auto flex items-start gap-3 !bg-surface-2 p-3">
          <span className="dot mt-1.5" style={{ background: tone[t.level] }} />
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium">{t.title}</p>
            {t.message && <p className="mt-0.5 break-words text-[13px] text-muted">{t.message}</p>}
          </div>
          <button type="button" aria-label="Dismiss" onClick={() => ui.dismissToast(t.id)} className="grid h-6 w-6 place-items-center rounded-md text-muted hover:text-ink">
            <Icon.close size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
