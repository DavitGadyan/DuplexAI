import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, KpiRow, PageHeader, SectionHead } from "@/components/ui/primitives";
import { api, load } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Models" };

interface Model {
  model_id: string; capability: string; model_family: string; checkpoint: string; model_revision: string; runtime: string; quantization: string;
  license_weights: string; license_code: string; license_url: string | null; commercial_use_reviewed: boolean; streaming_mode: string;
  is_mock: boolean; enabled: boolean; active_as: string | null; weights_present: boolean | null; notes: string; adapter: string;
  capabilities: Record<string, boolean>; languages_tested: string[];
}
interface Providers {
  profile: string; deployment: Record<string, boolean | string | string[]>;
  modes: Record<string, { available: boolean; missing: string[] }>; models: Model[];
  health?: { model_id: string; healthy: boolean; detail: string; latency_ms: number | null }[];
}
const CAPABILITY: Record<string, string> = {
  voice_llm: "Voice dialogue", reasoning_llm: "Reasoning", speech_to_text: "Speech to text", text_to_speech: "Text to speech",
  speech_to_speech: "Speech to speech", embeddings: "Embeddings", reranker: "Reranker", vad: "Voice activity",
};

export default async function ModelsPage() {
  const result = await load(() => api<Providers>("/v1/providers", { query: { health: true } }));
  if (result.error) return (<><PageHeader title="Models" subtitle="Local model registry." /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const data = result.data;
  const health = Object.fromEntries((data.health ?? []).map((h) => [h.model_id, h]));
  const active = data.models.filter((m) => m.active_as && !m.active_as.endsWith("_fallback"));
  const others = data.models.filter((m) => !active.includes(m));
  const healthy = active.filter((m) => health[m.model_id]?.healthy).length;
  const mock = active.some((m) => m.is_mock);
  const card = (m: Model) => {
    const h = health[m.model_id];
    const features = Object.entries(m.capabilities).filter(([, on]) => on).map(([k]) => k.replaceAll("_", " "));
    return (
      <li key={m.model_id} className="card flex flex-col p-4">
        <div className="flex items-start gap-2.5">
          <span className={m.active_as ? "mt-0.5 text-accent" : "mt-0.5 text-muted"}><Icon.cpu size={20} /></span>
          <div className="min-w-0">
            <h3 className="break-all text-[15px] font-medium leading-snug">{m.model_id}</h3>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              <Chip>{CAPABILITY[m.capability] ?? m.capability}</Chip>
              {m.is_mock && <Chip tone="warn">MOCK</Chip>}
              {!m.enabled && <Chip tone="muted">disabled</Chip>}
              {m.adapter === "not_implemented" && <Chip tone="muted">no adapter yet</Chip>}
            </div>
          </div>
        </div>
        <p className="mt-3 line-clamp-2 text-[13px] text-muted">{m.checkpoint}{m.notes ? `. ${m.notes}` : ""}</p>
        <div className="mt-3 flex items-center justify-between gap-3 text-[13px]">
          <span className="flex min-w-0 items-center gap-1.5"><Icon.tools size={14} /><span className="truncate">{m.runtime}{m.quantization !== "none" ? ` · ${m.quantization}` : ""}</span></span>
          <span className="flex flex-none items-center gap-1.5"><Icon.wave size={14} /> {m.streaming_mode.replaceAll("_", " ")}</span>
        </div>
        <div className="mt-1.5 flex items-center justify-between gap-3 text-[13px]">
          <span className="flex min-w-0 items-center gap-1.5"><Icon.shield size={14} /><span className="truncate">{m.license_weights}{!m.is_mock && m.license_weights !== "verify" && !m.commercial_use_reviewed ? ", not reviewed" : ""}</span></span>
          <span className="mono flex-none text-muted" title={`Pinned revision ${m.model_revision}`}>{m.model_revision.slice(0, 12)}</span>
        </div>
        {features.length > 0 && <p className="mt-2 line-clamp-1 text-[12px] text-muted" title={features.join(", ")}>Declares: {features.join(", ")}</p>}
        <div className="mt-auto flex items-center gap-2 pt-4">
          <span className="flex h-12 min-w-0 flex-1 items-center gap-2 border-t border-stroke text-[13px]" role="status">
            <span className="dot" data-tone={!m.active_as ? "muted" : h?.healthy ? "ok" : "danger"} />
            <span className="truncate">{!m.active_as ? "Not in this profile" : h?.healthy ? `Ready${h.latency_ms != null ? ` · ${h.latency_ms} ms` : ""}` : `Not ready: ${h?.detail ?? "unknown"}`}</span>
          </span>
          {m.license_url && (
            <a className="icon-btn" href={m.license_url} target="_blank" rel="noopener noreferrer" aria-label={`Open the upstream model card for ${m.model_id} (leaves this app)`} title="Upstream model card"><Icon.arrowUpRight /></a>
          )}
        </div>
      </li>
    );
  };
  return (
    <>
      <PageHeader title="Models" subtitle={`Local model registry. Active hardware profile: ${data.profile}. Nothing here calls a hosted inference API.`} />
      {mock && <div className="mb-4 rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm" role="status">This profile uses <strong>mock adapters</strong>. They are deterministic stand-ins for tests and UI work, not models.</div>}
      <KpiRow items={[
        { value: `${healthy}/${active.length}`, label: "Active models ready", noteTone: healthy === active.length ? "ok" : "danger", note: healthy === active.length ? "all healthy" : "check below" },
        { value: data.deployment.external_model_apis ? "On" : "Off", label: "External model APIs", note: "local only", noteTone: "ok" },
        { value: data.deployment.runtime_model_downloads ? "On" : "Off", label: "Runtime model downloads", note: "weights pinned at setup" },
        { value: String(Object.values(data.modes).filter((m) => m.available).length), label: "Execution modes available", note: Object.entries(data.modes).filter(([, m]) => !m.available).map(([k]) => `${k} unavailable`).join(", ") || undefined, noteTone: "warn" },
      ]} />
      <SectionHead title="Active in this profile" />
      <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{active.map(card)}</ul>
      <SectionHead title="Registered, not active" />
      <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{others.map(card)}</ul>
    </>
  );
}
