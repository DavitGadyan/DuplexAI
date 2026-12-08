"use client";

import { VoiceClient, type SessionState, type VoiceClientOptions } from "@duplexai/voice-sdk";
import { createContext, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { ActionRegistry } from "./registry";

interface VoiceContextValue {
  client: VoiceClient;
  registry: ActionRegistry;
}

const VoiceContext = createContext<VoiceContextValue | null>(null);

export interface VoiceProviderProps {
  /** Pass an existing client, or `options` to have the provider create and own one. */
  client?: VoiceClient;
  options?: VoiceClientOptions;
  children: ReactNode;
}

/**
 * Owns one VoiceClient and one ActionRegistry for the subtree. On unmount it
 * detaches the registry and, if it created the client, disconnects it.
 */
export function VoiceProvider({ client, options, children }: VoiceProviderProps) {
  const owned = useRef(false);
  const [value] = useState<VoiceContextValue>(() => {
    const instance = client ?? new VoiceClient(options);
    owned.current = !client;
    return { client: instance, registry: new ActionRegistry(instance) };
  });

  useEffect(() => {
    value.registry.attach();
    return () => {
      value.registry.detach();
      if (owned.current) void value.client.disconnect();
    };
  }, [value]);

  return <VoiceContext.Provider value={value}>{children}</VoiceContext.Provider>;
}

function useVoiceContext(): VoiceContextValue {
  const value = useContext(VoiceContext);
  if (!value) throw new Error("DuplexAI hooks must be used inside <VoiceProvider>.");
  return value;
}

export function useVoiceClient(): VoiceClient {
  return useVoiceContext().client;
}

export function useActionRegistry(): ActionRegistry {
  return useVoiceContext().registry;
}

/** Subscribe to a slice of session state. The selector should return a stable reference when nothing changed. */
export function useSessionState<T>(selector: (state: SessionState) => T): T {
  const client = useVoiceClient();
  const cache = useRef<{ state: SessionState; value: T } | null>(null);
  const select = useMemo(
    () => () => {
      const state = client.getState();
      if (cache.current?.state === state) return cache.current.value;
      const value = selector(state);
      cache.current = { state, value };
      return value;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [client],
  );
  return useSyncExternalStore(client.subscribe, select, select);
}

/** Microphone and agent output levels (0..1), sampled on animation frames while `active`. */
export function useAudioLevels(active = true): { input: number; output: number } {
  const client = useVoiceClient();
  const [levels, setLevels] = useState({ input: 0, output: 0 });
  useEffect(() => {
    if (!active) {
      setLevels({ input: 0, output: 0 });
      return;
    }
    let frame = 0;
    let last = 0;
    const tick = (time: number) => {
      if (time - last > 50) {
        last = time;
        const next = client.getLevels();
        setLevels((prev) => (Math.abs(prev.input - next.input) + Math.abs(prev.output - next.output) > 0.01 ? next : prev));
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [client, active]);
  return levels;
}
