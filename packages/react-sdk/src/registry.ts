import type { DuplexEvent, VoiceClient } from "@duplexai/voice-sdk";

export type ActionHandler = (payload: Record<string, unknown>, event: DuplexEvent<"agent.action">) => void | Record<string, unknown> | Promise<void | Record<string, unknown>>;

/**
 * Client-side action registry (spec §5.3). The agent can only name an action;
 * what that action *does* is whatever handler the application registered for
 * it. There is no handler that evaluates code, and an action with no registered
 * handler is reported back as failed instead of being guessed at.
 *
 * One registry per client, with a single event subscription, so an action is
 * executed exactly once no matter how many components use the hooks.
 */
export class ActionRegistry {
  private handlers = new Map<string, ActionHandler>();
  private executed = new Set<string>();
  private unsubscribe: (() => void) | null = null;

  constructor(private client: VoiceClient) {}

  attach(): void {
    this.unsubscribe ??= this.client.on("agent.action", (event) => void this.handle(event));
  }

  detach(): void {
    this.unsubscribe?.();
    this.unsubscribe = null;
  }

  register(name: string, handler: ActionHandler): () => void {
    this.handlers.set(name, handler);
    return () => {
      if (this.handlers.get(name) === handler) this.handlers.delete(name);
    };
  }

  get registered(): string[] {
    return [...this.handlers.keys()].sort();
  }

  /** Run a registered handler directly (for example to replay an action from history). */
  async execute(name: string, payload: Record<string, unknown>): Promise<Record<string, unknown> | void> {
    const handler = this.handlers.get(name);
    if (!handler) throw new Error(`No handler registered for action "${name}"`);
    return handler(payload, { payload: { action_id: "local", action: { name, payload }, idempotency_key: "local" } } as DuplexEvent<"agent.action">);
  }

  private async handle(event: DuplexEvent<"agent.action">): Promise<void> {
    const { action_id: actionId, action, requires_confirmation: needsConfirmation } = event.payload;
    // Confirmation requests are answered by the user through `confirm()`, not executed.
    if (needsConfirmation) return;
    if (this.executed.has(actionId)) return;
    this.executed.add(actionId);
    const handler = this.handlers.get(action.name);
    if (!handler) {
      this.client.reportActionResult(actionId, false, { error: `no handler registered for "${action.name}"` });
      return;
    }
    try {
      const result = await handler(action.payload ?? {}, event);
      this.client.reportActionResult(actionId, true, result ? { result } : {});
    } catch (error) {
      this.client.reportActionResult(actionId, false, { error: error instanceof Error ? error.message : String(error) });
    }
  }
}
