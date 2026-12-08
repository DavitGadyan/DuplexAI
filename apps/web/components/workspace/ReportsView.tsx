"use client";

import { useBackgroundTasks, useSessionState, useVoiceClient } from "@duplexai/react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Icon } from "../ui/icons";
import { Chip, KpiRow, PageHeader, RowItem, RowList, SectionHead, Segmented } from "../ui/primitives";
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
      <PageHeader title="Reports" subtitle="The document library the reasoning agent searches. Retrieval and reranking run on local models." />
      <div className="grid gap-3 sm:grid-cols-3 xl:grid-cols-[minmax(0,2.55fr)_repeat(3,minmax(0,1fr))]">
        <div className="relative min-w-0 sm:col-span-3 xl:col-span-1">
          <span className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted"><Icon.search size={16} /></span>
          <label htmlFor="report-search" className="sr-only">Filter reports, or ask the assistant</label>
          <input id="report-search" className="field !pl-10" placeholder="Filter reports, or type a question for the assistant" value={query} onChange={(e) => setQuery(e.target.value)} autoComplete="off" />
        </div>
        <button type="button" className="btn btn-primary is-teal" disabled={!connected} onClick={ask} title={connected ? undefined : "Start a voice session first"}>Ask the assistant</button>
        <Link href="/" className="btn btn-light">Workspace</Link>
        <Link href="/console/models" className="btn btn-light">Models</Link>
      </div>

      <div className="mt-4">
        <KpiRow items={[
          { value: String(reports.length), label: "Documents indexed" },
          { value: String(reports.reduce((n, r) => n + r.sections.length, 0)), label: "Sections", note: "citable units" },
          { value: index ? `v${index.index_version}` : "–", label: "Index version", note: index?.embedding_model },
          { value: String(totalCited), label: "Citations this session", note: totalCited ? "from completed tasks" : "none yet", noteTone: totalCited ? "teal" : "muted" },
        ]} />
      </div>

      <SectionHead title="Report library">
        <div className="w-full sm:w-[45%]">
          <Segmented stretch label="Document type" value={kind} onChange={setKind}
            options={[{ value: "all", label: "All" }, { value: "quarterly", label: "Quarterly" }, { value: "memo", label: "Memos" }, { value: "review", label: "Reviews" }]} />
        </div>
      </SectionHead>
      {reports.length === 0 ? (
        <div className="card p-6 text-sm text-muted">No documents are indexed for this project. Run <code className="mono text-ink">make seed</code> to ingest the demo corpus.</div>
      ) : shown.length === 0 ? (
        <div className="card p-6 text-sm text-muted">No report matches “{query}”. Clear the filter, or send it to the assistant as a question.</div>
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
                    <h3 className="text-[15px] font-medium leading-snug">{report.title.replace(/^Halden Systems /, "")}</h3>
                    <div className="mt-1.5"><Chip>{KIND_LABEL[k]}</Chip></div>
                  </div>
                </div>
                <p className="mt-3 line-clamp-2 text-[13px] text-muted">{report.excerpt}</p>
                <div className="mt-3 flex items-center justify-between text-[13px]">
                  <span className="flex items-center gap-1.5"><Icon.tasks size={14} /> {report.sections.length} sections</span>
                  <span className="flex items-center gap-1.5"><Icon.sessions size={14} /> ~{Math.max(1, Math.round(report.words / 220))} min read</span>
                </div>
                <div className="mt-1.5 flex items-center justify-between text-[13px]">
                  <span className="flex items-center gap-1.5"><Icon.brain size={14} /> Cited by the agent</span>
                  <span>{cited} {cited === 1 ? "time" : "times"}</span>
                </div>
                <div className="meter mt-2" data-tone="teal" aria-hidden="true"><i style={{ width: `${(cited / maxCited) * 100}%` }} /></div>
                <div className="mt-auto flex items-center gap-2 pt-4">
                  <Link href={`/reports/${report.source_id}`} className="btn btn-primary flex-1">Open</Link>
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
      <RowList empty="Nothing cited yet. When the reasoning agent finishes a task, the passages it relied on are listed here with a link to the exact section.">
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
          <ul className="space-y-2">
            {[
              ["Embedding model", index?.embedding_model ?? "–", "Runs locally. Changing it creates a new index version."],
              ["Vector size and metric", index ? `${index.dimension} dimensions, ${index.metric}` : "–", "Recorded with the index so vectors from two models are never mixed."],
              ["Search", "Dense retrieval, then a cross-encoder rerank", "Both steps run on the private inference network."],
            ].map(([label, value, note]) => (
              <li key={label} className="card p-4">
                <div className="flex flex-wrap items-baseline justify-between gap-2"><span className="text-[15px]">{label}</span><span className="mono text-ink/85">{value}</span></div>
                <p className="mt-1 text-[13px] text-muted">{note}</p>
              </li>
            ))}
          </ul>
        </section>
        <section aria-label="Ask the reasoning agent">
          <h2 className="mb-3 text-2xl font-medium">Ask the reasoning agent</h2>
          <div className="card p-4">
            <p className="flex items-start gap-2 rounded-xl bg-tint/[0.05] px-3 py-2.5 text-sm"><span className="mt-0.5 text-accent2"><Icon.brain size={16} /></span>I search these reports and answer with the sections I used. What should I look into?</p>
            <label htmlFor="assistant-question" className="sr-only">Question for the reasoning agent</label>
            <textarea id="assistant-question" className="field mt-3 !h-24 resize-none py-3" placeholder="Example: what changed in enterprise renewals between the first and third quarter?" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={400} />
            <p className="mb-2 mt-3 text-[13px] text-muted">Quick suggestions</p>
            <div className="flex flex-wrap gap-2">
              {["Why did enterprise revenue fall?", "What does the pricing memo commit to?", "How did support response times change?", "Summarise the Q3 report"].map((suggestion) => (
                <button key={suggestion} type="button" className="chip hover:border-accent2 hover:text-accent2" onClick={() => setQuestion(suggestion)}>{suggestion}</button>
              ))}
            </div>
            <button type="button" className="btn btn-primary is-teal mt-4 w-full" disabled={!connected || !question.trim()}
              onClick={() => { if (client.sendText(question)) { setQuestion(""); ui.toast({ level: "info", title: "Sent to the assistant", message: "Follow the task in the workspace or the conversation page." }); } }}>
              {connected ? "Ask the reasoning agent" : "Start a voice session to ask"}
            </button>
          </div>
        </section>
      </div>
    </>
  );
}
