"use client";

import { useCallback, useEffect, useSyncExternalStore } from "react";
import { Icon } from "../ui/icons";

export type Theme = "dark" | "light";
const KEY = "duplex.theme";

function saved(): Theme | null {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null; // storage blocked: the choice lasts for this page only
  }
}

function current(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function apply(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  window.dispatchEvent(new Event("duplex:theme"));
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("duplex:theme", onChange);
  return () => window.removeEventListener("duplex:theme", onChange);
}

/** The theme on <html>. `null` on the server and during hydration, so markup matches. */
export function useTheme(): Theme | null {
  return useSyncExternalStore(subscribe, current, () => null);
}

/**
 * Switches between the dark and the light theme. The choice is saved in this
 * browser. Until a choice is made the app follows the operating system, and
 * keeps following it when the system setting changes.
 */
export function ThemeToggle() {
  const theme = useTheme();

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const onSystem = () => { if (!saved()) apply(media.matches ? "light" : "dark"); };
    // Another tab changed the choice: follow it.
    const onStorage = (event: StorageEvent) => { if (event.key === KEY) apply(saved() ?? (media.matches ? "light" : "dark")); };
    media.addEventListener("change", onSystem);
    window.addEventListener("storage", onStorage);
    return () => { media.removeEventListener("change", onSystem); window.removeEventListener("storage", onStorage); };
  }, []);

  const toggle = useCallback(() => {
    const next: Theme = current() === "light" ? "dark" : "light";
    try { window.localStorage.setItem(KEY, next); } catch { /* not saved, still applied */ }
    apply(next);
  }, []);

  const label = theme === "light" ? "Switch to the dark theme" : "Switch to the light theme";
  return (
    <button type="button" className="icon-btn is-top" onClick={toggle} aria-label={label} title={label}>
      {theme === "light" ? <Icon.moon /> : <Icon.sun />}
    </button>
  );
}
