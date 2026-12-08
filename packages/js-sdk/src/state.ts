import type { DuplexEvent, ListenerInsightPayload, TurnMetrics } from "./generated/contracts";

/**
 * Client-side view of a session, derived purely from the event stream.
 * `reduce` is a pure function, so the same state can be rebuilt by replaying
 * persisted events (which is exactly what a reconnect does).
 */

export type ConnectionStatus = "idle" | "connecting" | "connected" | "reconnecting" | "ended" | "error";
export type AgentActivity = "idle" | "listening" | "thinking" | "speaking";

export interface TranscriptEntry {
  id: string;
  role: "user" | "assistant";
  text: string;
  status: "streaming" | "completed" | "interrupted" | "failed";
  /** Why the assistant spoke: a user turn, a background result, or a system prompt. */
  reason?: string;
  route?: string | null;
  speakerLabel?: string | null;
  at: string;
  metrics?: TurnMetrics;
}

export interface TaskState {
  taskId: string;
  version: number;
  status: string;
  kind: string;
  title: string;
  query: string;
  constraints: string[];
  progress?: { step: string; message: string; percent?: number | null };
  result?: Record<string, unknown>;
  error?: Record<string, unknown>;
  /** Versions whose late results were discarded. */
  staleVersions: number[];
  durationMs?: number | null;
  updatedAt: string;
}

export interface ActionState {
  actionId: string;
  name: string;
  payload: Record<string, unknown>;
  kind: "presentation" | "side_effect";
  requiresConfirmation: boolean;
  origin: string;
  taskId?: string | null;
  toolExecutionId?: string | null;
  status: "received" | "completed" | "failed" | "awaiting_confirmation" | "confirmed" | "declined";
  at: string;
}

export interface ToolState {
  toolExecutionId: string;
  toolName: string;
  taskId?: string | null;
  status: "requested" | "approved" | "denied" | "running" | "completed" | "failed";
  requiresApproval: boolean;
  summary?: string | null;
  durationMs?: number | null;
  at: string;
}

export interface SessionError {
  code: string;
  message: string;
  component?: string | null;
  retryable: boolean;
  at: string;
}

export interface SessionState {
  status: ConnectionStatus;
  sessionId: string | null;
  mode: string | null;
  effectiveMode: string | null;
  fallbackReason: string | null;
  agentState: AgentActivity;
  micActive: boolean;
  userSpeaking: boolean;
  partial: string;
  transcript: TranscriptEntry[];
  tasks: Record<string, TaskState>;
  taskOrder: string[];
  actions: ActionState[];
  rejectedActions: { name: string; reason: string; detail: string; at: string }[];
  tools: ToolState[];
  insights: (ListenerInsightPayload & { at: string })[];
  errors: SessionError[];
  events: DuplexEvent[];
  lastSequence: number;
  endReason: string | null;
}

export const MAX_EVENTS = 400;
const MAX_LIST = 60;

export function initialState(): SessionState {
  return {
    status: "idle", sessionId: null, mode: null, effectiveMode: null, fallbackReason: null, agentState: "idle",
    micActive: false, userSpeaking: false, partial: "", transcript: [], tasks: {}, taskOrder: [], actions: [],
    rejectedActions: [], tools: [], insights: [], errors: [], events: [], lastSequence: 0, endReason: null,
  };
}

function upsertTranscript(list: TranscriptEntry[], entry: TranscriptEntry): TranscriptEntry[] {
  const index = list.findIndex((e) => e.id === entry.id);
  if (index === -1) return [...list, entry];
  const next = list.slice();
  next[index] = { ...list[index], ...entry };
  return next;
}

function patchTask(state: SessionState, taskId: string, patch: Partial<TaskState>, at: string): SessionState {
  const existing = state.tasks[taskId];
  const base: TaskState = existing ?? {
    taskId, version: 1, status: "queued", kind: "research", title: "", query: "", constraints: [], staleVersions: [], updatedAt: at,
  };
  return {
    ...state,
    tasks: { ...state.tasks, [taskId]: { ...base, ...patch, updatedAt: at } },
    taskOrder: existing ? state.taskOrder : [...state.taskOrder, taskId],
  };
}

function patchAction(state: SessionState, actionId: string, status: ActionState["status"]): SessionState {
  return { ...state, actions: state.actions.map((a) => (a.actionId === actionId ? { ...a, status } : a)) };
}

function patchTool(state: SessionState, event: DuplexEvent, status: ToolState["status"]): SessionState {
  const p = event.payload as { tool_execution_id: string; tool_name: string; task_id?: string | null; requires_approval?: boolean; result_summary?: string | null; duration_ms?: number | null };
  const at = event.timestamp ?? "";
  const existing = state.tools.find((t) => t.toolExecutionId === p.tool_execution_id);
  const next: ToolState = {
    toolExecutionId: p.tool_execution_id, toolName: p.tool_name, taskId: p.task_id, status,
    requiresApproval: Boolean(p.requires_approval), summary: p.result_summary ?? existing?.summary, durationMs: p.duration_ms ?? existing?.durationMs, at,
  };
  const tools = existing ? state.tools.map((t) => (t === existing ? next : t)) : [...state.tools, next].slice(-MAX_LIST);
  return { ...state, tools };
}

export function reduce(prev: SessionState, event: DuplexEvent): SessionState {
  const at = event.timestamp ?? "";
  let state: SessionState = {
    ...prev,
    events: prev.events.length >= MAX_EVENTS ? [...prev.events.slice(-MAX_EVENTS + 1), event] : [...prev.events, event],
    lastSequence: Math.max(prev.lastSequence, event.sequence),
    sessionId: event.session_id,
  };
  switch (event.event_type) {
    case "session.created":
      return { ...state, mode: event.payload.mode, effectiveMode: event.payload.effective_mode, fallbackReason: event.payload.fallback_reason ?? null };
    case "session.connected":
    case "session.reconnected":
      return { ...state, status: "connected" };
    case "session.ended":
      return { ...state, status: "ended", endReason: event.payload.reason, agentState: "idle", micActive: false, userSpeaking: false };
    case "agent.state":
      return { ...state, agentState: event.payload.state };
    case "audio.input.started":
      return { ...state, micActive: true };
    case "audio.input.ended":
      return { ...state, micActive: false, userSpeaking: false };
    case "speech.started":
      return { ...state, userSpeaking: true, partial: "" };
    case "speech.stopped":
      return { ...state, userSpeaking: false };
    case "transcript.partial":
      return { ...state, partial: event.payload.text };
    case "transcript.final": {
      if (!event.payload.text) return { ...state, partial: "" };
      return {
        ...state, partial: "",
        transcript: upsertTranscript(state.transcript, {
          id: event.turn_id ?? event.event_id, role: "user", text: event.payload.text, status: "completed",
          speakerLabel: event.payload.speaker_label, at,
        }),
      };
    }
    case "agent.response.started":
      return {
        ...state,
        transcript: upsertTranscript(state.transcript, {
          id: event.payload.response_id, role: "assistant", text: "", status: "streaming", reason: event.payload.reason, at,
        }),
      };
    case "agent.response.delta": {
      const current = state.transcript.find((e) => e.id === event.payload.response_id);
      return {
        ...state,
        transcript: upsertTranscript(state.transcript, {
          id: event.payload.response_id, role: "assistant", text: (current?.text ?? "") + event.payload.text,
          status: "streaming", reason: current?.reason, at: current?.at ?? at,
        }),
      };
    }
    case "agent.response.completed": {
      const current = state.transcript.find((e) => e.id === event.payload.response_id);
      const status = event.payload.status ?? "completed";
      if (!event.payload.text && status !== "completed") {
        // Interrupted before anything was heard: nothing to keep in the transcript.
        return { ...state, transcript: state.transcript.filter((e) => e.id !== event.payload.response_id) };
      }
      return {
        ...state,
        transcript: upsertTranscript(state.transcript, {
          id: event.payload.response_id, role: "assistant", text: event.payload.text, status, route: event.payload.route,
          reason: current?.reason, at: current?.at ?? at, metrics: event.payload.metrics,
        }),
      };
    }
    case "agent.delegate":
      return patchTask(state, event.payload.task_id, {
        version: event.payload.task_version, kind: event.payload.kind ?? "research", query: event.payload.query,
        title: state.tasks[event.payload.task_id]?.title || event.payload.query, constraints: event.payload.constraints ?? [],
        status: "queued", progress: undefined, result: undefined, error: undefined,
      }, at);
    case "task.queued":
    case "task.started":
    case "task.waiting_for_tool":
    case "task.cancellation_requested":
      return patchTask(state, event.payload.task_id, {
        status: event.payload.status, version: event.payload.task_version, kind: event.payload.kind ?? "research",
        ...(event.payload.title ? { title: event.payload.title } : {}),
      }, at);
    case "task.progress":
      return patchTask(state, event.payload.task_id, {
        status: event.payload.status, version: event.payload.task_version,
        progress: { step: event.payload.step, message: event.payload.message, percent: event.payload.percent },
      }, at);
    case "task.completed":
      return patchTask(state, event.payload.task_id, {
        status: "completed", version: event.payload.task_version, result: event.payload.result,
        durationMs: event.payload.duration_ms, progress: { step: "done", message: "Completed", percent: 100 },
      }, at);
    case "task.failed":
      return patchTask(state, event.payload.task_id, { status: "failed", error: event.payload.error }, at);
    case "task.cancelled":
      return patchTask(state, event.payload.task_id, { status: "cancelled" }, at);
    case "task.superseded": {
      const task = state.tasks[event.payload.task_id];
      return patchTask(state, event.payload.task_id, { staleVersions: [...(task?.staleVersions ?? []), event.payload.stale_version] }, at);
    }
    case "tool.requested":
      return patchTool(state, event, "requested");
    case "tool.approved":
      return patchTool(state, event, "approved");
    case "tool.denied":
      return patchTool(state, event, "denied");
    case "tool.started":
      return patchTool(state, event, "running");
    case "tool.completed":
      return patchTool(state, event, "completed");
    case "tool.failed":
      return patchTool(state, event, "failed");
    case "agent.action": {
      const p = event.payload;
      const action: ActionState = {
        actionId: p.action_id, name: p.action.name, payload: p.action.payload ?? {}, kind: p.kind ?? "presentation",
        requiresConfirmation: Boolean(p.requires_confirmation), origin: p.origin ?? "voice_agent", taskId: event.task_id,
        toolExecutionId: p.tool_execution_id, status: p.requires_confirmation ? "awaiting_confirmation" : "received", at,
      };
      return { ...state, actions: [...state.actions.filter((a) => a.actionId !== p.action_id), action].slice(-MAX_LIST) };
    }
    case "agent.action.rejected":
      return {
        ...state,
        rejectedActions: [...state.rejectedActions, { name: event.payload.action_name, reason: event.payload.reason, detail: event.payload.detail ?? "", at }].slice(-MAX_LIST),
      };
    case "app.action.completed":
      return patchAction(state, event.payload.action_id, "completed");
    case "app.action.failed":
      return patchAction(state, event.payload.action_id, "failed");
    case "app.event": {
      const id = (event.payload.payload as { action_id?: string } | undefined)?.action_id;
      if (id && event.payload.name === "app.user_confirmed") return patchAction(state, id, "confirmed");
      if (id && event.payload.name === "app.user_rejected") return patchAction(state, id, "declined");
      return state;
    }
    case "listener.insight":
      return { ...state, insights: [...state.insights, { ...event.payload, at }].slice(-MAX_LIST) };
    case "error":
    case "transport.error":
      return {
        ...state,
        errors: [...state.errors, {
          code: event.payload.code, message: event.payload.message, retryable: Boolean(event.payload.retryable), at,
          component: "component" in event.payload ? event.payload.component : "transport",
        }].slice(-MAX_LIST),
      };
    default:
      return state;
  }
}
