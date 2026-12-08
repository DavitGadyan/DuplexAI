import { beforeEach, describe, expect, it, vi } from "vitest";
import { VoiceClient, decodeAudioOut, encodeAudioIn, initialState, reduce, type DuplexEvent } from "../src";

class FakeSocket {
  static instances: FakeSocket[] = [];
  readyState = 0;
  binaryType = "blob";
  sent: (string | ArrayBuffer)[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string | ArrayBuffer }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
  send(data: string | ArrayBuffer) {
    this.sent.push(data);
  }
  close(code = 1000, reason = "") {
    this.readyState = 3;
    this.onclose?.({ code, reason });
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  event(e: Partial<DuplexEvent> & { event_type: string; sequence: number; payload: unknown }) {
    this.onmessage?.({ data: JSON.stringify({ event_id: `evt_${e.sequence}`, session_id: "s1", organization_id: "o", project_id: "p", source: "t", type: e.event_type, timestamp: "2026-01-01T00:00:00Z", ...e }) });
  }
  audio(generation: number, sequence: number, samples = 4) {
    const buf = new ArrayBuffer(9 + samples * 2);
    const view = new DataView(buf);
    view.setUint8(0, 0x02);
    view.setUint32(1, generation);
    view.setUint32(5, sequence);
    this.onmessage?.({ data: buf });
  }
  json(i: number) {
    return JSON.parse(this.sent[i] as string);
  }
}

function makeClient(extra = {}) {
  FakeSocket.instances = [];
  const client = new VoiceClient({
    session: { sessionId: "s1", url: "ws://test/v1/realtime", token: "tok-1" },
    webSocketFactory: (url) => new FakeSocket(url) as unknown as WebSocket,
    reconnect: { baseDelayMs: 1, maxDelayMs: 2, maxAttempts: 2 },
    ...extra,
  });
  return client;
}

describe("protocol", () => {
  it("frames microphone audio and parses agent audio", () => {
    const frame = encodeAudioIn(7, new Int16Array([1, -2, 3]));
    const view = new DataView(frame);
    expect([view.getUint8(0), view.getUint32(1), frame.byteLength]).toEqual([0x01, 7, 5 + 6]);
    const out = new ArrayBuffer(9 + 4);
    const v = new DataView(out);
    v.setUint8(0, 0x02); v.setUint32(1, 5); v.setUint32(5, 9); v.setInt16(9, 258, true);
    expect(decodeAudioOut(out)).toMatchObject({ generationId: 5, sequence: 9 });
    expect(decodeAudioOut(out)!.pcm[0]).toBe(258);
    expect(decodeAudioOut(new ArrayBuffer(3))).toBeNull();
    expect(decodeAudioOut(frame)).toBeNull();
  });
});

describe("VoiceClient", () => {
  beforeEach(() => vi.useRealTimers());

  it("joins with the token first and routes typed events to handlers and state", async () => {
    const client = makeClient();
    const finals: string[] = [];
    client.on("transcript.final", (e) => finals.push(e.payload.text));
    await client.connect();
    const ws = FakeSocket.instances[0];
    ws.open();
    expect(ws.json(0)).toEqual({ type: "session.join", token: "tok-1" });
    ws.event({ event_type: "session.connected", sequence: 1, payload: { participant_id: "p1" } });
    ws.event({ event_type: "transcript.final", sequence: 2, turn_id: "turn_1", payload: { text: "hello", is_final: true } });
    expect(finals).toEqual(["hello"]);
    expect(client.getState().status).toBe("connected");
    expect(client.getState().transcript).toMatchObject([{ id: "turn_1", role: "user", text: "hello" }]);
    expect(client.sendText("  hi  ")).toBe(true);
    expect(ws.json(1)).toEqual({ type: "text.input", text: "hi" });
    expect(client.sendText("   ")).toBe(false);
  });

  it("ignores duplicate deliveries of the same event", async () => {
    const client = makeClient();
    let count = 0;
    client.on("*", () => count++);
    await client.connect();
    const ws = FakeSocket.instances[0];
    ws.open();
    for (let i = 0; i < 3; i++) ws.event({ event_type: "transcript.final", sequence: 2, turn_id: "t", payload: { text: "once", is_final: true } });
    expect(count).toBe(1);
    expect(client.getState().transcript).toHaveLength(1);
  });

  it("drops audio from a cancelled generation, including frames still in flight", async () => {
    const client = makeClient();
    await client.connect();
    const ws = FakeSocket.instances[0];
    ws.open();
    ws.event({ event_type: "audio.output.started", sequence: 1, payload: { response_id: "r1", generation_id: 3, format: {} } });
    ws.audio(3, 0);
    expect(client.staleFramesDropped).toBe(0);
    ws.event({ event_type: "audio.output.cancelled", sequence: 2, payload: { response_id: "r1", generation_id: 3, reason: "barge_in" } });
    ws.audio(3, 1); // late chunk of the cancelled response
    ws.audio(2, 9);
    expect(client.staleFramesDropped).toBe(2);
    ws.event({ event_type: "audio.output.started", sequence: 3, payload: { response_id: "r2", generation_id: 4, format: {} } });
    ws.audio(4, 0); // the new response plays
    expect(client.staleFramesDropped).toBe(2);
  });

  it("reconnects with a fresh token and the last sequence, without losing state", async () => {
    const refreshToken = vi.fn(async () => ({ token: "tok-2" }));
    const client = makeClient({ refreshToken });
    await client.connect();
    const first = FakeSocket.instances[0];
    first.open();
    first.event({ event_type: "session.connected", sequence: 1, payload: { participant_id: "p1" } });
    first.event({ event_type: "transcript.final", sequence: 7, turn_id: "t7", payload: { text: "before", is_final: true } });
    first.close(1006, "network");
    expect(client.getState().status).toBe("reconnecting");
    await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(2));
    const second = FakeSocket.instances[1];
    second.open();
    expect(second.json(0)).toEqual({ type: "session.join", token: "tok-2", last_sequence: 7 });
    // Replay overlap is deduplicated; new events continue the same transcript.
    second.event({ event_type: "transcript.final", sequence: 7, turn_id: "t7", payload: { text: "before", is_final: true } });
    second.event({ event_type: "session.reconnected", sequence: 8, payload: { participant_id: "p1", resumed: true } });
    expect(client.getState().status).toBe("connected");
    expect(client.getState().transcript).toHaveLength(1);
    expect(refreshToken).toHaveBeenCalledWith("s1");
  });

  it("does not reconnect after the session ended or after disconnect()", async () => {
    const client = makeClient();
    await client.connect();
    const ws = FakeSocket.instances[0];
    ws.open();
    ws.event({ event_type: "session.ended", sequence: 1, payload: { reason: "ended_by_api" } });
    ws.close(4408, "ended_by_api");
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeSocket.instances).toHaveLength(1);
    expect(client.getState()).toMatchObject({ status: "ended", endReason: "ended_by_api" });

    const other = makeClient();
    await other.connect();
    FakeSocket.instances[0].open();
    await other.disconnect();
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeSocket.instances).toHaveLength(1);
    expect(other.getState().status).toBe("idle");
  });

  it("gives up after the configured attempts and reports a recoverable error", async () => {
    const client = makeClient();
    await client.connect();
    FakeSocket.instances[0].open();
    FakeSocket.instances[0].close(1006, "x");
    await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(2));
    FakeSocket.instances[1].close(1006, "x");
    await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(3));
    FakeSocket.instances[2].close(1006, "x");
    await vi.waitFor(() => expect(client.getState().status).toBe("error"));
    expect(client.getState().errors.at(-1)).toMatchObject({ code: "connection_lost", retryable: true });
  });

  it("does not reconnect when the server refuses the join for capacity, and keeps the reason", async () => {
    const client = makeClient();
    await client.connect();
    const ws = FakeSocket.instances[0];
    ws.open();
    ws.onmessage?.({ data: JSON.stringify({ type: "server.error", code: "session_limit", message: "limit reached", retryable: true }) });
    ws.close(4429, "session_limit");
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeSocket.instances).toHaveLength(1);
    expect(client.getState().status).toBe("error");
    expect(client.getState().errors.at(-1)).toMatchObject({ code: "session_limit", retryable: true });
  });

  it("unsubscribes cleanly", async () => {
    const client = makeClient();
    const off1 = client.on("task.progress", () => undefined);
    const off2 = client.on("*", () => undefined);
    expect(client.listenerCount).toBe(2);
    off1(); off2();
    expect(client.listenerCount).toBe(0);
  });
});

describe("reduce", () => {
  const base = { event_id: "e", session_id: "s", organization_id: "o", project_id: "p", source: "t", timestamp: "2026-01-01T00:00:00Z" };
  const ev = (event_type: string, sequence: number, payload: unknown, extra = {}) =>
    ({ ...base, event_id: `e${sequence}`, event_type, type: event_type, sequence, payload, ...extra }) as unknown as DuplexEvent;

  it("tracks a task through refinement and keeps a stale result out", () => {
    let s = initialState();
    s = reduce(s, ev("agent.delegate", 1, { task_id: "t1", task_version: 1, query: "compare reports", deadline_ms: 1000 }));
    s = reduce(s, ev("task.started", 2, { task_id: "t1", task_version: 1, status: "running" }));
    s = reduce(s, ev("task.progress", 3, { task_id: "t1", task_version: 1, status: "running", step: "retrieving", message: "Searching", percent: 25 }));
    s = reduce(s, ev("agent.delegate", 4, { task_id: "t1", task_version: 2, query: "compare reports", constraints: ["enterprise"], deadline_ms: 1000, supersedes_version: 1 }));
    expect(s.tasks.t1).toMatchObject({ version: 2, status: "queued", constraints: ["enterprise"], progress: undefined });
    s = reduce(s, ev("task.superseded", 5, { task_id: "t1", stale_version: 1, current_version: 2, discarded_event_type: "task.completed" }));
    expect(s.tasks.t1.result).toBeUndefined();
    expect(s.tasks.t1.staleVersions).toEqual([1]);
    s = reduce(s, ev("task.completed", 6, { task_id: "t1", task_version: 2, status: "completed", result: { answer: "fresh" } }));
    expect(s.tasks.t1).toMatchObject({ status: "completed", result: { answer: "fresh" } });
    expect(s.taskOrder).toEqual(["t1"]);
  });

  it("builds the transcript from deltas and keeps only what was heard when interrupted", () => {
    let s = initialState();
    s = reduce(s, ev("agent.response.started", 1, { response_id: "r1", generation_id: 1, reason: "user_turn" }));
    s = reduce(s, ev("agent.response.delta", 2, { response_id: "r1", generation_id: 1, text: "One two " }));
    s = reduce(s, ev("agent.response.delta", 3, { response_id: "r1", generation_id: 1, text: "three four" }));
    expect(s.transcript[0]).toMatchObject({ text: "One two three four", status: "streaming" });
    s = reduce(s, ev("agent.response.completed", 4, { response_id: "r1", generation_id: 1, text: "One two", status: "interrupted" }));
    expect(s.transcript[0]).toMatchObject({ text: "One two", status: "interrupted", reason: "user_turn" });
    s = reduce(s, ev("agent.response.started", 5, { response_id: "r2", generation_id: 2 }));
    s = reduce(s, ev("agent.response.completed", 6, { response_id: "r2", generation_id: 2, text: "", status: "interrupted" }));
    expect(s.transcript).toHaveLength(1);
  });

  it("tracks confirmations and action outcomes", () => {
    let s = initialState();
    s = reduce(s, ev("agent.action", 1, { action_id: "a1", action: { name: "ui.request_confirmation", payload: { title: "ok?" } }, requires_confirmation: true, idempotency_key: "k" }));
    expect(s.actions[0].status).toBe("awaiting_confirmation");
    s = reduce(s, ev("app.event", 2, { name: "app.user_confirmed", payload: { action_id: "a1" } }));
    expect(s.actions[0].status).toBe("confirmed");
    s = reduce(s, ev("agent.action", 3, { action_id: "a2", action: { name: "ui.navigate", payload: { path: "/reports" } }, idempotency_key: "k2" }));
    s = reduce(s, ev("app.action.completed", 4, { action_id: "a2" }));
    expect(s.actions[1].status).toBe("completed");
    s = reduce(s, ev("agent.action.rejected", 5, { action_name: "ui.eval", reason: "unregistered" }));
    expect(s.rejectedActions).toHaveLength(1);
  });
});
