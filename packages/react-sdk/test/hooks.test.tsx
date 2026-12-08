import { VoiceClient, type DuplexEvent } from "@duplexai/voice-sdk";
import { act, cleanup, render, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { VoiceProvider, useAgentActions, useBackgroundTasks, useVoiceSession } from "../src";

class FakeSocket {
  static last: FakeSocket;
  readyState = 1;
  binaryType = "blob";
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() {
    FakeSocket.last = this;
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
    this.onclose?.({ code: 1000, reason: "" });
  }
  event(event_type: string, sequence: number, payload: unknown, extra: Record<string, unknown> = {}) {
    this.onmessage?.({
      data: JSON.stringify({ event_id: `evt_${sequence}`, event_type, type: event_type, sequence, payload, session_id: "s1", organization_id: "o", project_id: "p", source: "t", timestamp: "2026-01-01T00:00:00Z", ...extra }),
    });
  }
  messages() {
    return this.sent.map((s) => JSON.parse(s));
  }
}

function setup() {
  const client = new VoiceClient({
    session: { sessionId: "s1", url: "ws://test", token: "tok" },
    webSocketFactory: () => new FakeSocket() as unknown as WebSocket,
  });
  const wrapper = ({ children }: { children: ReactNode }) => <VoiceProvider client={client}>{children}</VoiceProvider>;
  return { client, wrapper };
}

afterEach(cleanup);

describe("React SDK", () => {
  it("exposes session state and re-renders on events", async () => {
    const { client, wrapper } = setup();
    const { result } = renderHook(() => useVoiceSession(), { wrapper });
    expect(result.current.status).toBe("idle");
    await act(async () => void (await result.current.connect()));
    FakeSocket.last.onopen?.();
    act(() => {
      FakeSocket.last.event("session.connected", 1, { participant_id: "p" });
      FakeSocket.last.event("agent.state", 2, { state: "speaking" });
      FakeSocket.last.event("transcript.final", 3, { text: "hello", is_final: true }, { turn_id: "t1" });
    });
    expect(result.current.status).toBe("connected");
    expect(result.current.isSpeaking).toBe(true);
    expect(result.current.transcript.map((t) => t.text)).toEqual(["hello"]);
    expect(client.getState().lastSequence).toBe(3);
  });

  it("runs a registered action handler once and reports the outcome", async () => {
    const { client, wrapper } = setup();
    const navigate = vi.fn();
    const handlers = { "ui.navigate": (payload: Record<string, unknown>) => navigate(payload.path) };
    // Two components use the hook: the action must still execute exactly once.
    const { result } = renderHook(() => [useAgentActions(handlers), useAgentActions()] as const, { wrapper });
    await act(async () => void (await client.connect()));
    FakeSocket.last.onopen?.();
    const action = { action_id: "act_1", action: { name: "ui.navigate", payload: { path: "/reports" } }, idempotency_key: "k1" };
    await act(async () => {
      FakeSocket.last.event("agent.action", 1, action);
      FakeSocket.last.event("agent.action", 1, action); // duplicate delivery
    });
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith("/reports");
    const reports = FakeSocket.last.messages().filter((m) => m.type === "app.event");
    expect(reports).toEqual([{ type: "app.event", name: "app.action_completed", payload: { action_id: "act_1" } }]);
    expect(result.current[0].actions).toHaveLength(1);
  });

  it("refuses an action with no registered handler and reports a handler error", async () => {
    const { client, wrapper } = setup();
    const handlers = { "ui.highlight": () => { throw new Error("element not found"); } };
    renderHook(() => useAgentActions(handlers), { wrapper });
    await act(async () => void (await client.connect()));
    FakeSocket.last.onopen?.();
    await act(async () => {
      FakeSocket.last.event("agent.action", 1, { action_id: "a1", action: { name: "ui.run_script", payload: { code: "alert(1)" } }, idempotency_key: "k1" });
      FakeSocket.last.event("agent.action", 2, { action_id: "a2", action: { name: "ui.highlight", payload: { target: "x" } }, idempotency_key: "k2" });
    });
    const reports = FakeSocket.last.messages().filter((m) => m.type === "app.event").map((m) => m.payload);
    expect(reports).toEqual([
      { action_id: "a1", error: 'no handler registered for "ui.run_script"' },
      { action_id: "a2", error: "element not found" },
    ]);
  });

  it("surfaces confirmation requests instead of executing them, and sends the user's answer", async () => {
    const { client, wrapper } = setup();
    const spy = vi.fn();
    const handlers = { "ui.request_confirmation": spy };
    const { result } = renderHook(() => useAgentActions(handlers), { wrapper });
    await act(async () => void (await client.connect()));
    FakeSocket.last.onopen?.();
    await act(async () => {
      FakeSocket.last.event("agent.action", 1, {
        action_id: "c1", action: { name: "ui.request_confirmation", payload: { title: "Allow calendar.schedule_review?", message: "…" } },
        requires_confirmation: true, idempotency_key: "k", tool_execution_id: "texec_1",
      });
    });
    expect(spy).not.toHaveBeenCalled();
    expect(result.current.pendingConfirmations.map((a) => a.actionId)).toEqual(["c1"]);
    act(() => void result.current.confirm("c1", true));
    expect(FakeSocket.last.messages().at(-1)).toEqual({ type: "app.event", name: "app.user_confirmed", payload: { action_id: "c1" } });
  });

  it("tracks background tasks and cancels by ID", async () => {
    const { client, wrapper } = setup();
    const { result } = renderHook(() => useBackgroundTasks(), { wrapper });
    await act(async () => void (await client.connect()));
    FakeSocket.last.onopen?.();
    act(() => {
      FakeSocket.last.event("agent.delegate", 1, { task_id: "t1", task_version: 1, query: "compare", deadline_ms: 1000 });
      FakeSocket.last.event("task.progress", 2, { task_id: "t1", task_version: 1, status: "running", step: "retrieving", message: "Searching", percent: 25 });
    });
    expect(result.current.active.map((t) => t.taskId)).toEqual(["t1"]);
    expect(result.current.getTask("t1")?.progress?.percent).toBe(25);
    act(() => void result.current.cancelTask("t1"));
    expect(FakeSocket.last.messages().at(-1)).toEqual({ type: "task.cancel", task_id: "t1" });
    act(() => FakeSocket.last.event("task.cancelled", 3, { task_id: "t1", task_version: 1, status: "cancelled" }));
    expect(result.current.active).toEqual([]);
  });

  it("cleans up every subscription and handler on unmount", async () => {
    const { client, wrapper } = setup();
    const handlers = { "ui.navigate": () => undefined };
    function Screen() {
      useVoiceSession();
      useAgentActions(handlers);
      useBackgroundTasks();
      return null;
    }
    const before = client.listenerCount;
    const view = render(<Screen />, { wrapper });
    expect(client.listenerCount).toBe(before + 1); // the registry's single agent.action subscription
    view.unmount();
    expect(client.listenerCount).toBe(before);
    // No state listener is left behind either: an event after unmount must not throw or warn.
    await client.connect();
    FakeSocket.last.onopen?.();
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    FakeSocket.last.event("agent.action", 9, { action_id: "late", action: { name: "ui.navigate", payload: { path: "/" } }, idempotency_key: "k" } as unknown as DuplexEvent);
    expect(error).not.toHaveBeenCalled();
    expect(FakeSocket.last.messages().filter((m) => m.type === "app.event")).toEqual([]);
    error.mockRestore();
  });
});
