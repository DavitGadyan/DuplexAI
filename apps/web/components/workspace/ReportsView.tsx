"use client";

import { useBackgroundTasks, useSessionState, useVoiceClient } from "@duplexai/react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Icon } from "../ui/icons";
import { Chip, IconChip, KpiRow, PageHeader, RowItem, RowList, SectionHead, Segmented } from "../ui/primitives";
import { useUi } from "../voice/ui-store";

export interface ReportMeta {
  source_id: string;
  title: string;
  sections: string[];
  excerpt: string;
  words: number;
  index: { embedding_model: string; index_version: number; dimension: number; metric: string };
}

type Kind = "all" | "quarterly" | "memo" | "review";
const kindOf = (id: string): Exclude<Kind, "all"> => (id.includes("report") ? "quarterly" : id.includes("memo") ? "memo" : "review");
const KIND_LABEL = { quarterly: "Quarterly report", memo: "Internal memo", review: "Team review" } as const;

export function ReportsView({ reports }: { reports: ReportMeta[] }) {
  const client = useVoiceClient();
  const ui = useUi();
  const connected = useSessionState((s) => s.status) === "connected";
  const { tasks } = useBackgroundTasks();
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<Kind>("all");
  const [question, setQuestion] = useState("");

  // How often each document was cited by the reasoning agent in this session.
  const citations = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const task of tasks) {
      for (const c of ((task.result as { citations?: { source_id: string }[] } | undefined)?.citations ?? [])) counts[c.source_id] = (counts[c.source_id] ?? 0) + 1;
    }
    return counts;
  }, [tasks]);
  const titles = useMemo(() => Object.fromEntries(reports.map((r) => [r.source_id, r.title])), [reports]);
  const recent = useMemo(() => tasks.flatMap((task) =>
    ((task.result as { citations?: { source_id: string; locator?: string }[] } | undefined)?.citations ?? []).map((c, i) => ({
      key: `${task.taskId}-${i}`, source_id: c.source_id, locator: c.locator ?? "", title: titles[c.source_id] ?? c.source_id, query: task.query,
    }))).reverse().slice(0, 6), [tasks, titles]);
  const maxCited = Math.max(1, ...Object.values(citations));
  const totalCited = Object.values(citations).reduce((a, b) => a + b, 0);

  const shown = reports.filter((r) => (kind === "all" || kindOf(r.source_id) === kind) && (!query.trim() || `${r.title} ${r.excerpt} ${r.sections.join(" ")}`.toLowerCase().includes(query.trim().toLowerCase())));
  const index = reports[0]?.index;
  const ask = () => {
    if (client.sendText(query.trim() ? `Find what the reports say about: ${query.trim()}` : "Summarise the most recent quarterly report.")) {
      ui.toast({ level: "info", title: "Sent to the assistant", message: "Follow the task in the workspace or the conversation page." });
    }
  };

  return (
    <>
      <PageHeader title="Reports" icon={<Icon.reports size={20} />} subtitle="Searched and cited by the agent">
        <div className="flex items-center gap-2">
          <Link href="/" className="icon-btn" aria-label="Workspace" title="Workspace"><Icon.dashboard size={16} /></Link>
          <Link href="/console/models" className="icon-btn" aria-label="Models" title="Models"><Icon.cpu size={16} /></Link>
        </div>
      </PageHeader>
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
        <div className="relative min-w-0 sm:col-span-3 xl:col-span-1">
          <span className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted"><Icon.search size={16} /></span>
          <label htmlFor="report-search" className="sr-only">Filter reports, or ask the assistant</label>
          <input id="report-search" className="field !pl-10" placeholder="Filter reports, or type a question for the assistant" value={query} onChange={(e) => setQuery(e.target.value)} autoComplete="off" />
        </div>
        <button type="button" className="btn btn-primary is-teal inline-flex items-center gap-1.5" disabled={!connected} onClick={ask}
          title={connected ? "Ask the assistant about this" : "Start a voice session first"}><Icon.brain size={15} /> Ask</button>
      </div>

      <div className="mt-4">
        <KpiRow items={[
          { value: String(reports.length), label: "Documents", icon: <Icon.reports size={14} /> },
          { value: String(reports.reduce((n, r) => n + r.sections.length, 0)), label: "Sections", icon: <Icon.layers size={14} /> },
          { value: index ? `v${index.index_version}` : "–", label: "Index", note: index?.embedding_model, icon: <Icon.database size={14} /> },
          { value: String(totalCited), label: "Citations", icon: <Icon.quote size={14} />, note: totalCited ? "this session" : undefined, noteTone: "teal" },
        ]} />
      </div>

      <SectionHead title="Report library">
        <div className="w-full sm:w-[45%]">
          <Segmented stretch label="Document type" value={kind} onChange={setKind}
            options={[{ value: "all", label: "All" }, { value: "quarterly", label: "Quarterly" }, { value: "memo", label: "Memos" }, { value: "review", label: "Reviews" }]} />
        </div>
      </SectionHead>
      {reports.length === 0 ? (
        <div className="card p-6 text-sm text-muted">No documents. Run <code className="mono text-ink">make seed</code>.</div>
      ) : shown.length === 0 ? (
        <div className="card p-6 text-sm text-muted">No match for “{query}”.</div>
      ) : (
        <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {shown.map((report) => {
            const cited = citations[report.source_id] ?? 0;
            const k = kindOf(report.source_id);
            return (
              <li key={report.source_id} className="card flex flex-col p-4">
                <div className="flex items-start gap-2.5">
                  <span className="mt-0.5 text-accent"><Icon.reports size={20} /></span>
                  <div className="min-w-0">
                    <h3 className="text-[15px] font-medium leading-snug" title={report.excerpt}>{report.title.replace(/^Halden Systems /, "")}</h3>
                    <div className="mt-1.5"><Chip>{KIND_LABEL[k]}</Chip></div>
                  </div>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-muted">
                  <span className="flex items-center gap-1" title={`${report.sections.length} sections`}><Icon.layers size={14} /> {report.sections.length}</span>
                  <span className="flex items-center gap-1" title="Reading time"><Icon.clock size={14} /> {Math.max(1, Math.round(report.words / 220))} min</span>
                  <span className={`flex items-center gap-1 ${cited ? "text-accent2" : ""}`} title={`Cited by the agent ${cited} ${cited === 1 ? "time" : "times"} this session`}><Icon.quote size={14} /> {cited}</span>
                </div>
                <div className="meter mt-2" data-tone="teal" aria-hidden="true"><i style={{ width: `${(cited / maxCited) * 100}%` }} /></div>
                <div className="mt-auto flex items-center gap-2 pt-4">
                  <Link href={`/reports/${report.source_id}`} className="btn btn-primary btn-sm flex-1 inline-flex items-center justify-center gap-1.5">Open <Icon.arrowUpRight size={14} /></Link>
                  <button type="button" className="icon-btn" aria-label={`Preview ${report.title}`} title="Preview" onClick={() => ui.openModal("source-viewer", { source_id: report.source_id })}><Icon.eye /></button>
                  <button type="button" className="icon-btn" disabled={!connected} aria-label={`Ask the assistant to summarise ${report.title}`} title="Ask the assistant to summarise"
                    onClick={() => client.sendText(`Summarise the document "${report.title}".`)}><Icon.brain /></button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <SectionHead title="Cited in this session" />
      <RowList empty={<span className="inline-flex items-center gap-2"><Icon.quote size={14} /> Nothing cited yet.</span>}>
        {recent.map((c) => (
          <RowItem key={c.key} icon={<Icon.reports size={18} />}
            title={`${c.title.replace(/^Halden Systems /, "")}${c.locator ? `: ${c.locator}` : ""}`}
            meta={`Used for “${c.query.slice(0, 90)}${c.query.length > 90 ? "…" : ""}”`}
            chips={<><Chip tone="teal">cited</Chip><Chip tone="muted">{c.source_id}</Chip></>}
            actions={<>
              <button type="button" className="icon-btn" aria-label="Preview the cited section" title="Preview" onClick={() => ui.openModal("source-viewer", { source_id: c.source_id, locator: c.locator })}><Icon.eye /></button>
              <Link className="icon-btn" aria-label="Open the report at this section" title="Open" href={`/reports/${c.source_id}?section=${encodeURIComponent(c.locator)}#${encodeURIComponent(c.locator)}`}><Icon.arrowUpRight /></Link>
            </>} />
        ))}
      </RowList>

      <div className="mt-7 grid grid-cols-[minmax(0,1fr)] gap-x-7 gap-y-6 xl:grid-cols-2">
        <section aria-label="Retrieval index">
          <h2 className="mb-3 text-2xl font-medium">Retrieval index</h2>
          <div className="card flex flex-wrap gap-2 p-4">
            <IconChip icon={<Icon.database size={12} />} title="Embedding model. Runs locally; changing it creates a new index version.">{index?.embedding_model ?? "–"}</IconChip>
            <IconChip icon={<Icon.layers size={12} />} title="Vector size and metric, recorded with the index so vectors from two models are never mixed.">{index ? `${index.dimension}-d · ${index.metric}` : "–"}</IconChip>
            <IconChip icon={<Icon.route size={12} />} title="Dense retrieval, then a cross-encoder rerank.">dense → rerank</IconChip>
            <IconChip icon={<Icon.globeOff size={12} />} tone="ok" title="Both steps run on the private inference network.">local only</IconChip>
          </div>
        </section>
        <section aria-label="Ask the reasoning agent">
          <h2 className="mb-3 text-2xl font-medium">Ask the reasoning agent</h2>
          <div className="card p-4">
            <label htmlFor="assistant-question" className="sr-only">Question for the reasoning agent</label>
            <textarea id="assistant-question" className="field !h-20 resize-none py-3" placeholder="What changed in enterprise renewals?" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={400} />
            <div className="mt-3 flex flex-wrap gap-2">
              {["Why did enterprise revenue fall?", "What does the pricing memo commit to?", "How did support response times change?", "Summarise the Q3 report"].map((suggestion) => (
                <button key={suggestion} type="button" className="chip hover:border-accent2 hover:text-accent2" onClick={() => setQuestion(suggestion)}>{suggestion}</button>
              ))}
            </div>
            <button type="button" className="btn btn-primary is-teal mt-4 inline-flex w-full items-center justify-center gap-1.5" disabled={!connected || !question.trim()}
              onClick={() => { if (client.sendText(question)) { setQuestion(""); ui.toast({ level: "info", title: "Sent to the assistant", message: "Follow the task in the workspace or the conversation page." }); } }}>
              {connected ? <><Icon.brain size={15} /> Ask</> : <><Icon.micOff size={15} /> Start a session first</>}
            </button>
          </div>
        </section>
      </div>
    </>
  );
}
