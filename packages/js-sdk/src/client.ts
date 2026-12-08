import { AudioPlayback, MicrophoneCapture, type MicrophoneOptions } from "./audio/io";
import type { AppEventName, ClientMessage, DuplexEvent, EventType } from "./generated/contracts";
import { CLOSE, decodeAudioOut, encodeAudioIn } from "./protocol";
import { initialState, reduce, type SessionState } from "./state";

/** What the application's own backend returns after creating a session with its API key. */
export interface SessionCredentials {
  sessionId: string;
  url: string;
  token: string;
  expiresAt?: string;
}

export interface ConnectOptions {
  projectId?: string;
  agentId?: string;
  mode?: "cascaded" | "hybrid" | "native_v2v" | "listener";
  context?: Record<string, unknown>;
  consent?: { listening_consent?: boolean; recording_consent?: boolean; granted_by?: string };
  language?: string;
}

export interface VoiceClientOptions {
  /**
   * Creates a session through *your* backend. The browser never holds an API key:
   * your server calls POST /v1/sessions and returns the URL and short-lived token.
   */
  createSession?: (options: ConnectOptions) => Promise<SessionCredentials>;
  /** Fetches a fresh token for an existing session (tokens are short-lived; needed to reconnect). */
  refreshToken?: (sessionId: string) => Promise<{ token: string }>;
  /** Use an already created session instead of `createSession`. */
  session?: SessionCredentials;
  transport?: "websocket";
  reconnect?: { maxAttempts?: number; baseDelayMs?: number; maxDelayMs?: number };
  /** Injected for tests. Defaults to the global WebSocket. */
  webSocketFactory?: (url: string) => WebSocket;
  microphone?: MicrophoneOptions;
}

type Handler<T extends EventType> = (event: DuplexEvent<T>) => void;
type AnyHandler = (event: DuplexEvent) => void;

export interface ServerControl {
  type: "server.error" | "pong";
  code?: string;
  message?: string;
  retryable?: boolean;
}

const DEDUPE_WINDOW = 4000;

export class VoiceClient {
  private options: VoiceClientOptions;
  private ws: WebSocket | null = null;
  private credentials: SessionCredentials | null = null;
  private handlers = new Map<string, Set<AnyHandler>>();
  private stateListeners = new Set<() => void>();
  private state: SessionState = initialState();
  private seen = new Set<string>();
  private seenOrder: string[] = [];
  private audioSequence = 0;
  private reconnectAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private closedByUser = false;
  private wantMic = false;
  private readonly mic = new MicrophoneCapture();
  private readonly playback = new AudioPlayback();
  /** Generation announced by audio.output.started -> response it belongs to. */
  private generationResponse = new Map<number, string>();
  /** Frames from generations below this are dropped on arrival. */
  private minGeneration = 0;
  staleFramesDropped = 0;

  constructor(options: VoiceClientOptions = {}) {
    this.options = options;
    this.playback.onProgress = (progress) => {
      const responseId = this.generationResponse.get(progress.generationId);
      if (!responseId) return;
      // Tells the server how much the user really heard, so an interrupted turn keeps only that.
      this.send({ type: "playback.progress", response_id: responseId, generation_id: progress.generationId, played_ms: progress.playedMs, ended: progress.ended });
    };
  }

  // ------------------------------------------------------------------ subscriptions

  /** Subscribe to one event type, or `"*"` for all. Returns an unsubscribe function. */
  on<T extends EventType>(type: T, handler: Handler<T>): () => void;
  on(type: "*", handler: AnyHandler): () => void;
  on(type: string, handler: AnyHandler | Handler<EventType>): () => void {
    let set = this.handlers.get(type);
    if (!set) this.handlers.set(type, (set = new Set()));
    set.add(handler as AnyHandler);
    return () => this.off(type, handler as AnyHandler);
  }

  off(type: string, handler: AnyHandler): void {
    const set = this.handlers.get(type);
    set?.delete(handler);
    if (set && set.size === 0) this.handlers.delete(type);
  }

  /** Number of registered event handlers. Used to verify cleanup. */
  get listenerCount(): number {
    let n = 0;
    for (const set of this.handlers.values()) n += set.size;
    return n;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.stateListeners.add(listener);
    return () => this.stateListeners.delete(listener);
  };

  getState = (): SessionState => this.state;

  private setState(next: SessionState): void {
    if (next === this.state) return;
    this.state = next;
    for (const listener of this.stateListeners) listener();
  }

  // ------------------------------------------------------------------ connection

  get sessionId(): string | null {
    return this.credentials?.sessionId ?? null;
  }

  async connect(options: ConnectOptions = {}): Promise<SessionCredentials> {
    if (this.ws) await this.disconnect();
    this.closedByUser = false;
    this.reconnectAttempt = 0;
    this.resetStream();
    this.setState({ ...initialState(), status: "connecting" });
    try {
      const credentials = this.options.session ?? (await this.requireCreateSession()(options));
      this.credentials = credentials;
      this.setState({ ...this.state, sessionId: credentials.sessionId });
      this.open(null);
      return credentials;
    } catch (error) {
      this.fail("session_create_failed", error instanceof Error ? error.message : String(error));
      throw error;
    }
  }

  private requireCreateSession() {
    if (!this.options.createSession) throw new Error("VoiceClient needs either `createSession` or `session` to connect.");
    return this.options.createSession;
  }

  private resetStream(): void {
    this.seen.clear();
    this.seenOrder = [];
    this.audioSequence = 0;
    this.generationResponse.clear();
    this.minGeneration = 0;
  }

  private open(lastSequence: number | null): void {
    const credentials = this.credentials;
    if (!credentials) return;
    const ws = (this.options.webSocketFactory ?? ((url) => new WebSocket(url)))(credentials.url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => {
      const join: ClientMessage = { type: "session.join", token: credentials.token };
      if (lastSequence !== null) join.last_sequence = lastSequence;
      ws.send(JSON.stringify(join));
    };
    ws.onmessage = (message) => {
      if (typeof message.data === "string") this.onText(message.data);
      else this.onBinary(message.data as ArrayBuffer);
    };
    ws.onclose = (event) => this.onClose(ws, event.code, event.reason);
    ws.onerror = () => undefined; // onclose follows and carries the outcome
  }

  private onText(raw: string): void {
    let message: (DuplexEvent & { event_id?: string }) | ServerControl;
    try {
      message = JSON.parse(raw);
    } catch {
      return;
    }
    if (!("event_id" in message) || !message.event_id) {
      const control = message as ServerControl;
      if (control.type === "server.error") this.fail(control.code ?? "server_error", control.message ?? "", Boolean(control.retryable), false);
      return;
    }
    const event = message as DuplexEvent;
    // At-least-once delivery and replay after reconnect can both repeat an event.
    if (this.seen.has(event.event_id)) return;
    this.seen.add(event.event_id);
    this.seenOrder.push(event.event_id);
    if (this.seenOrder.length > DEDUPE_WINDOW) this.seen.delete(this.seenOrder.shift()!);

    if (event.event_type === "audio.output.started") {
      this.generationResponse.set(event.payload.generation_id, event.payload.response_id);
    } else if (event.event_type === "audio.output.cancelled") {
      this.minGeneration = Math.max(this.minGeneration, event.payload.generation_id + 1);
      this.playback.flush(this.minGeneration);
    } else if (event.event_type === "session.connected" || event.event_type === "session.reconnected") {
      this.reconnectAttempt = 0;
      if (this.wantMic && !this.mic.active) void this.startMicrophone().catch(() => undefined);
      else if (this.wantMic) this.send({ type: "audio.start", format: { encoding: "pcm16", sample_rate: 16000, channels: 1, frame_ms: 20 } });
    }
    this.setState(reduce(this.state, event));
    this.dispatch(event);
  }

  private dispatch(event: DuplexEvent): void {
    for (const key of [event.event_type, "*"]) {
      const set = this.handlers.get(key);
      if (!set) continue;
      for (const handler of [...set]) {
        try {
          handler(event);
        } catch (error) {
          console.error(`[duplex] handler for ${key} threw`, error);
        }
      }
    }
  }

  private onBinary(data: ArrayBuffer): void {
    const frame = decodeAudioOut(data);
    if (!frame) return;
    if (frame.generationId < this.minGeneration || !this.playback.enqueue(frame.generationId, frame.pcm)) {
      this.staleFramesDropped++;
    }
  }

  private onClose(ws: WebSocket, code: number, reason: string): void {
    if (this.ws !== ws) return;
    this.ws = null;
    void this.mic.stop();
    this.playback.flush(Number.MAX_SAFE_INTEGER);
    if (this.closedByUser || this.state.status === "ended") {
      this.setState({ ...this.state, status: this.state.status === "ended" ? "ended" : "idle", micActive: false, agentState: "idle" });
      return;
    }
    if (code === CLOSE.SESSION_ENDED) {
      this.setState({ ...this.state, status: "ended", endReason: this.state.endReason ?? (reason || "session_ended"), micActive: false, agentState: "idle" });
      return;
    }
    if (code === CLOSE.CAPACITY) {
      // The server already sent a server.error saying why. Do not hammer it with reconnects.
      this.setState({ ...this.state, status: "error", micActive: false, agentState: "idle" });
      return;
    }
    if (code === CLOSE.REPLACED) {
      this.fail("connection_replaced", "This session was opened in another tab or window.", false);
      return;
    }
    this.scheduleReconnect(code === CLOSE.UNAUTHORIZED);
  }

  private scheduleReconnect(needsToken: boolean): void {
    const cfg = { maxAttempts: 6, baseDelayMs: 500, maxDelayMs: 8000, ...this.options.reconnect };
    if (!this.credentials || this.reconnectAttempt >= cfg.maxAttempts) {
      this.fail("connection_lost", "The connection was lost and could not be re-established.", true);
      return;
    }
    const delay = Math.min(cfg.baseDelayMs * 2 ** this.reconnectAttempt, cfg.maxDelayMs);
    this.reconnectAttempt++;
    this.setState({ ...this.state, status: "reconnecting", micActive: false, agentState: "idle" });
    this.reconnectTimer = setTimeout(async () => {
      this.reconnectTimer = null;
      if (this.closedByUser || !this.credentials) return;
      try {
        // Tokens are short-lived. Always take a fresh one when the app can provide it.
        if (this.options.refreshToken) {
          this.credentials = { ...this.credentials, token: (await this.options.refreshToken(this.credentials.sessionId)).token };
        } else if (needsToken) {
          throw new Error("token rejected and no refreshToken callback was provided");
        }
        // Resume: the server replays every durable event after this sequence.
        this.open(this.state.lastSequence);
      } catch (error) {
        this.fail("reconnect_failed", error instanceof Error ? error.message : String(error), false);
      }
    }, delay);
  }

  private fail(code: string, message: string, retryable = false, terminal = true): void {
    const error = { code, message, retryable, component: "client", at: new Date().toISOString() };
    this.setState({ ...this.state, status: terminal ? "error" : this.state.status, errors: [...this.state.errors, error].slice(-60) });
  }

  async disconnect(): Promise<void> {
    this.closedByUser = true;
    this.wantMic = false;
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    await this.mic.stop();
    await this.playback.stop();
    const ws = this.ws;
    this.ws = null;
    if (ws && ws.readyState <= 1) ws.close(1000, "client disconnect");
    this.setState({ ...this.state, status: this.state.status === "ended" ? "ended" : "idle", micActive: false, userSpeaking: false, agentState: "idle" });
  }

  // ------------------------------------------------------------------ sending

  private send(message: ClientMessage): boolean {
    if (!this.ws || this.ws.readyState !== 1) return false;
    this.ws.send(JSON.stringify(message));
    return true;
  }

  /** Start capturing the microphone. Call from a user gesture (browser autoplay and permission rules). */
  async startMicrophone(options?: MicrophoneOptions): Promise<void> {
    this.wantMic = true;
    await this.playback.start();
    await this.mic.start((pcm) => {
      if (this.ws && this.ws.readyState === 1) this.ws.send(encodeAudioIn(this.audioSequence++, pcm));
    }, { ...this.options.microphone, ...options });
    this.send({ type: "audio.start", format: { encoding: "pcm16", sample_rate: 16000, channels: 1, frame_ms: 20 } });
  }

  async stopMicrophone(): Promise<void> {
    this.wantMic = false;
    await this.mic.stop();
    this.send({ type: "audio.stop" });
  }

  /** Enable agent audio without the microphone (for typed input). Call from a user gesture. */
  async enableAudioOutput(): Promise<void> {
    await this.playback.start();
  }

  sendText(text: string): boolean {
    const trimmed = text.trim();
    return trimmed ? this.send({ type: "text.input", text: trimmed.slice(0, 2000) }) : false;
  }

  sendAppEvent(name: AppEventName, payload: Record<string, unknown> = {}): boolean {
    return this.send({ type: "app.event", name, payload });
  }

  cancelTask(taskId: string): boolean {
    return this.send({ type: "task.cancel", task_id: taskId });
  }

  /** Answer a confirmation request (`agent.action` with `requires_confirmation`). */
  confirm(actionId: string, approved: boolean): boolean {
    return this.sendAppEvent(approved ? "app.user_confirmed" : "app.user_rejected", { action_id: actionId });
  }

  reportActionResult(actionId: string, ok: boolean, detail: { result?: Record<string, unknown>; error?: string } = {}): boolean {
    return this.sendAppEvent(ok ? "app.action_completed" : "app.action_failed", { action_id: actionId, ...detail });
  }

  /** Input and output levels (0..1) for meters and waveforms. Cheap: safe to call every frame. */
  getLevels(): { input: number; output: number } {
    return { input: Math.min(this.mic.level * 4, 1), output: Math.min(this.playback.level * 1.5, 1) };
  }
}
