import type { ReactNode } from "react";
import { BarList } from "@/components/ui/charts";
import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, Fold, IconChip, KpiRow, PageHeader, SectionHead } from "@/components/ui/primitives";
import { api, load } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Models" };

interface Model {
  model_id: string; capability: string; model_family: string; checkpoint: string; model_revision: string; runtime: string; quantization: string;
  license_weights: string; license_code: string; license_url: string | null; commercial_use_reviewed: boolean; streaming_mode: string;
  is_mock: boolean; enabled: boolean; active_as: string | null; weights_present: boolean | null; notes: string; adapter: string;
  capabilities: Record<string, boolean>; languages_tested: string[]; files?: { name: string; size: number }[];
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
const CAPABILITY_ICON: Record<string, (p: { size?: number }) => ReactNode> = {
  voice_llm: Icon.wave, reasoning_llm: Icon.brain, speech_to_text: Icon.mic, text_to_speech: Icon.play,
  speech_to_speech: Icon.refresh, embeddings: Icon.layers, reranker: Icon.route, vad: Icon.ear,
};
/** What a model declares it can do, as a small icon with the words in a tooltip. */
const FEATURE: Record<string, { icon: (p: { size?: number }) => ReactNode; label: string }> = {
  streaming_output: { icon: Icon.bolt, label: "Streams output" },
  streaming_input: { icon: Icon.wave, label: "Streams input" },
  tool_calling: { icon: Icon.tools, label: "Tool calling" },
  structured_output: { icon: Icon.database, label: "Structured output" },
  barge_in: { icon: Icon.stop, label: "Barge-in" },
  voice_selection: { icon: Icon.user, label: "Voice selection" },
  input_transcription: { icon: Icon.mic, label: "Input transcription" },
  output_transcription: { icon: Icon.chat, label: "Output transcription" },
  language_detection: { icon: Icon.search, label: "Language detection" },
  turn_detection: { icon: Icon.clock, label: "Turn detection" },
};

const bytes = (m: Model) => (m.files ?? []).reduce((sum, f) => sum + (f.size || 0), 0);
const gb = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);

function licence(m: Model) {
  if (m.is_mock) return "n/a";
  return m.license_weights;
}

function status(m: Model): { tone: "ok" | "warn" | "muted" | "danger"; label: string } {
  if (m.is_mock) return { tone: "warn", label: "mock" };
  if (!m.enabled) return { tone: "muted", label: "disabled" };
  if (m.adapter === "not_implemented") return { tone: "muted", label: "no adapter" };
  return { tone: "muted", label: "available" };
}

export default async function ModelsPage() {
  const result = await load(() => api<Providers>("/v1/providers", { query: { health: true } }));
  if (result.error) return (<><PageHeader title="Models" icon={<Icon.cpu size={22} />} /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const data = result.data;
  const health = Object.fromEntries((data.health ?? []).map((h) => [h.model_id, h]));
  const active = data.models.filter((m) => m.active_as && !m.active_as.endsWith("_fallback"));
  const others = data.models.filter((m) => !active.includes(m));
  const healthy = active.filter((m) => health[m.model_id]?.healthy).length;
  const mock = active.some((m) => m.is_mock);
  const modes = Object.entries(data.modes);
  const sized = active.filter((m) => bytes(m) > 0).sort((a, b) => bytes(b) - bytes(a));
  const totalBytes = sized.reduce((sum, m) => sum + bytes(m), 0);

  const card = (m: Model) => {
    const h = health[m.model_id];
    const CapIcon = CAPABILITY_ICON[m.capability] ?? Icon.cpu;
    const features = Object.entries(m.capabilities).filter(([, on]) => on).map(([k]) => k);
    const reviewed = m.commercial_use_reviewed ? "commercial use reviewed" : "commercial use not reviewed";
    return (
      <li key={m.model_id} className="card flex flex-col gap-3 p-4">
        <div className="flex items-start gap-3">
          <span className="grid h-9 w-9 flex-none place-items-center rounded-lg border border-stroke bg-tint/5 text-accent" title={CAPABILITY[m.capability] ?? m.capability}>
            <CapIcon size={18} />
          </span>
          <div className="min-w-0 flex-1">
            <h3 className="truncate text-[15px] font-medium leading-snug" title={`${m.model_id} · ${m.checkpoint}`}>{m.model_id}</h3>
            <p className="text-[12px] text-muted">{CAPABILITY[m.capability] ?? m.capability}</p>
          </div>
          <span className="flex flex-none items-center gap-1.5 text-[12px]" role="status" title={h?.healthy ? "Healthy" : `Not ready: ${h?.detail ?? "unknown"}`}>
            <span className="dot" data-tone={h?.healthy ? "ok" : "danger"} />
            {h?.healthy ? (h.latency_ms != null ? `${h.latency_ms} ms` : "ready") : "down"}
          </span>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <IconChip icon={<Icon.cpu size={12} />} title={`Runtime: ${m.runtime}`}>{m.runtime}</IconChip>
          {m.quantization !== "none" && <Chip>{m.quantization}</Chip>}
          <IconChip icon={<Icon.shield size={12} />} tone={m.commercial_use_reviewed ? "ok" : "muted"}
            title={`Weights ${m.license_weights}, code ${m.license_code}; ${reviewed}`}>{licence(m)}</IconChip>
          {bytes(m) > 0 && <IconChip icon={<Icon.database size={12} />} title="Weights on disk">{gb(bytes(m))}</IconChip>}
        </div>
        <div className="mt-auto flex items-center justify-between gap-2 border-t border-stroke pt-3">
          <ul className="flex flex-wrap gap-2 text-muted" aria-label="Declared capabilities">
            {features.map((k) => {
              const f = FEATURE[k];
              const FIcon = f?.icon ?? Icon.check;
              const label = f?.label ?? k.replaceAll("_", " ");
              return <li key={k} title={label} aria-label={label}><FIcon size={15} /></li>;
            })}
          </ul>
          {m.license_url && (
            <a className="icon-btn" href={m.license_url} target="_blank" rel="noopener noreferrer" aria-label={`Open the upstream model card for ${m.model_id} (leaves this app)`} title="Upstream model card"><Icon.arrowUpRight size={16} /></a>
          )}
        </div>
      </li>
    );
  };

  return (
    <>
      <PageHeader title="Models" icon={<Icon.cpu size={22} />} subtitle={`Profile ${data.profile} · local only`} />
      {mock && <div className="mb-4 rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm" role="status">This profile uses <strong>mock adapters</strong>, not models.</div>}
      <KpiRow items={[
        { icon: <Icon.gauge size={14} />, value: `${healthy}/${active.length}`, label: "Ready", noteTone: healthy === active.length ? "ok" : "danger", note: healthy === active.length ? "all healthy" : "check below" },
        { icon: <Icon.globeOff size={14} />, value: data.deployment.external_model_apis ? "On" : "Off", label: "Cloud APIs", note: "local only", noteTone: "ok" },
        { icon: <Icon.lock size={14} />, value: data.deployment.runtime_model_downloads ? "On" : "Off", label: "Runtime downloads", note: "pinned" },
        { icon: <Icon.layers size={14} />, value: String(modes.filter(([, m]) => m.available).length), label: "Modes", note: modes.filter(([, m]) => !m.available).map(([k]) => `${k} off`).join(", ") || undefined, noteTone: "warn" },
      ]} />

      <SectionHead title="Active" />
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <ul className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">{active.map(card)}</ul>
        {sized.length > 0 && (
          <section className="card h-fit p-4" aria-label="Weights on disk">
            <div className="mb-3 flex items-baseline justify-between gap-2">
              <h3 className="flex items-center gap-2 text-[15px] font-medium"><Icon.database size={16} /> Weights on disk</h3>
              <span className="text-[12px] text-muted">{gb(totalBytes)} total</span>
            </div>
            <BarList label="Weights on disk (GB)" data={sized.map((m) => ({ label: CAPABILITY[m.capability] ?? m.capability, value: Number((bytes(m) / 1e9).toFixed(3)), display: gb(bytes(m)), hint: m.model_id }))} />
          </section>
        )}
      </div>

      <div className="mt-7">
        <Fold summary={<><Icon.layers size={16} /> <span className="font-medium">Registered, not active</span> <Chip tone="muted">{others.length}</Chip></>}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] border-collapse text-[13px]">
              <thead><tr>{["Model", "Role", "Runtime", "Status"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
              <tbody>
                {others.map((m) => {
                  const CapIcon = CAPABILITY_ICON[m.capability] ?? Icon.cpu;
                  const s = status(m);
                  return (
                    <tr key={m.model_id}>
                      <td className="table-cell"><span className="truncate" title={m.checkpoint}>{m.model_id}</span></td>
                      <td className="table-cell"><span className="inline-flex items-center gap-1.5 text-muted"><CapIcon size={14} />{CAPABILITY[m.capability] ?? m.capability}</span></td>
                      <td className="table-cell text-muted">{m.runtime}{m.quantization !== "none" ? ` · ${m.quantization}` : ""}</td>
                      <td className="table-cell"><Chip tone={s.tone}>{s.label}</Chip></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Fold>
      </div>
    </>
  );
}
