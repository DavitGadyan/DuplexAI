"use client";

import type { ActionState, ConnectOptions, SessionError, TaskState, TranscriptEntry } from "@duplexai/voice-sdk";
import { useCallback, useEffect, useMemo } from "react";
import { useActionRegistry, useSessionState, useVoiceClient } from "./provider";
import type { ActionHandler } from "./registry";

/**
 * Connection, microphone and transcript for one voice session (spec §12.2).
 *
 * `config`, when given, is used as the default for `connect()`. Nothing connects
 * automatically: starting a voice session is always a user action.
 */
export function useVoiceSession(config?: ConnectOptions) {
  const client = useVoiceClient();
  const status = useSessionState((s) => s.status);
  const agentState = useSessionState((s) => s.agentState);
  const micActive = useSessionState((s) => s.micActive);
  const userSpeaking = useSessionState((s) => s.userSpeaking);
  const transcript: TranscriptEntry[] = useSessionState((s) => s.transcript);
  const partial = useSessionState((s) => s.partial);
  const errors: SessionError[] = useSessionState((s) => s.errors);
  const sessionId = useSessionState((s) => s.sessionId);
  const mode = useSessionState((s) => s.mode);
  const effectiveMode = useSessionState((s) => s.effectiveMode);
  const fallbackReason = useSessionState((s) => s.fallbackReason);
  const endReason = useSessionState((s) => s.endReason);

  const connect = useCallback((options?: ConnectOptions) => client.connect({ ...config, ...options }), [client, config]);
  const disconnect = useCallback(() => client.disconnect(), [client]);
  const startMicrophone = useCallback(() => client.startMicrophone(), [client]);
  const stopMicrophone = useCallback(() => client.stopMicrophone(), [client]);
  const sendText = useCallback((text: string) => client.sendText(text), [client]);
  const sendAppEvent = useCallback<typeof client.sendAppEvent>((name, payload) => client.sendAppEvent(name, payload), [client]);
  const enableAudioOutput = useCallback(() => client.enableAudioOutput(), [client]);

  return {
    connect, disconnect, startMicrophone, stopMicrophone, sendText, sendAppEvent, enableAudioOutput,
    status, sessionId, mode, effectiveMode, fallbackReason, endReason, agentState, micActive,
    /** The user is speaking right now (server-side voice activity detection). */
    isListening: userSpeaking,
    isSpeaking: agentState === "speaking",
    transcript, partial,
    error: errors.length ? errors[errors.length - 1] : null,
    errors,
  };
}

/**
 * Agent-to-application actions (spec §5, §12.2).
 *
 * `registerAction(name, handler)` wires an action name to application code and
 * returns an unregister function. Pass `handlers` to register a set for the
 * lifetime of the component; they are unregistered on unmount.
 */
export function useAgentActions(handlers?: Record<string, ActionHandler>) {
  const client = useVoiceClient();
  const registry = useActionRegistry();
  const actions: ActionState[] = useSessionState((s) => s.actions);
  const rejected = useSessionState((s) => s.rejectedActions);

  useEffect(() => {
    if (!handlers) return;
    const unregister = Object.entries(handlers).map(([name, handler]) => registry.register(name, handler));
    return () => unregister.forEach((off) => off());
  }, [registry, handlers]);

  const registerAction = useCallback((name: string, handler: ActionHandler) => registry.register(name, handler), [registry]);
  const executeAction = useCallback((name: string, payload: Record<string, unknown> = {}) => registry.execute(name, payload), [registry]);
  const confirm = useCallback((actionId: string, approved: boolean) => client.confirm(actionId, approved), [client]);
  const pendingConfirmations = useMemo(() => actions.filter((a) => a.status === "awaiting_confirmation"), [actions]);

  return { actions, rejected, pendingConfirmations, registerAction, executeAction, confirm };
}

/** Background tasks delegated to the Reasoning Agent (spec §4.3, §12.2). */
export function useBackgroundTasks() {
  const client = useVoiceClient();
  const byId = useSessionState((s) => s.tasks);
  const order = useSessionState((s) => s.taskOrder);
  const tools = useSessionState((s) => s.tools);
  const tasks: TaskState[] = useMemo(() => order.map((id) => byId[id]).filter(Boolean), [byId, order]);
  const cancelTask = useCallback((taskId: string) => client.cancelTask(taskId), [client]);
  const getTask = useCallback((taskId: string): TaskState | undefined => byId[taskId], [byId]);
  const active = useMemo(() => tasks.filter((t) => !["completed", "failed", "cancelled"].includes(t.status)), [tasks]);
  return { tasks, active, tools, cancelTask, getTask };
}
