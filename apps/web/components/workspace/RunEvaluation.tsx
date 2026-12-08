"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Icon } from "../ui/icons";

/** Starts the scripted scenarios and refreshes the page while a run is in progress. */
export function RunEvaluation({ running }: { running: boolean }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => router.refresh(), 4000);
    return () => window.clearInterval(timer);
  }, [running, router]);
  const run = async () => {
    setBusy(true);
    setError(null);
    const response = await fetch("/api/evaluations", { method: "POST" });
    if (!response.ok) setError((await response.json().catch(() => ({}))).error?.message ?? "The evaluation could not be started.");
    setBusy(false);
    router.refresh();
  };
  return (
    <div className="flex items-center gap-3">
      {error && <span role="alert" className="text-[13px] text-danger">{error}</span>}
      <button type="button" className="btn btn-primary" onClick={run} disabled={busy || running} title="Run the scripted scenarios against the running stack">
        {running || busy ? <Icon.clock size={15} /> : <Icon.play size={15} />} {running ? "Running…" : busy ? "Starting…" : "Run"}
      </button>
    </div>
  );
}
