"use client";

import { useSessionState, useVoiceClient } from "@duplexai/react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { WithRail } from "../shell/Shell";
import { Icon } from "../ui/icons";
import { DataTable, KpiRow, PageHeader, SectionHead, Segmented, StatusText, type Kpi } from "../ui/primitives";
import { AgentCards, Conversation, EventLog, ResultCards, SessionControls, TaskCards } from "../voice/panels";
import { useUi } from "../voice/ui-store";
import { RevenueChart, SEGMENTS, SEGMENT_COLOR, SEGMENT_LABEL, usd, type RevenueRow, type Segment } from "./RevenueChart";

interface Review {
  review_id: string;
  title: string;
  scheduled_for: string;
  attendees: string[];
  notes: string;
}

type Focus = "all" | Segment;
const FORM_ID = "schedule-review";

export function WorkspaceView({ rows, initialReviews }: { rows: RevenueRow[]; initialReviews: Review[] }) {
  const client = useVoiceClient();
  const ui = useUi();
  const connected = useSessionState((s) => s.status) === "connected";
  const [focus, setFocus] = useState<Focus>("all");
  const [selected, setSelected] = useState<{ segment: string; quarter: string } | null>(null);
  const [reviews, setReviews] = useState(initialReviews);

  // Agent -> page: ui.update_component { component_id: "revenue-chart", props: { focus_segment } }
  const agentFocus = ui.state.componentProps["revenue-chart"]?.focus_segment;
  useEffect(() => {
    if (typeof agentFocus === "string" && (SEGMENTS as readonly string[]).includes(agentFocus)) setFocus(agentFocus as Segment);
  }, [agentFocus]);

  // Agent -> page: ui.update_component { component_id: "reviews-list", props: { refresh } }
  const reviewsRefresh = ui.state.componentProps["reviews-list"]?.refresh;
  useEffect(() => {
    if (reviewsRefresh === undefined) return;
    fetch("/api/demo/reviews").then((r) => (r.ok ? r.json() : Promise.reject())).then(setReviews).catch(() => undefined);
  }, [reviewsRefresh]);

  const quarters = useMemo(() => [...new Set(rows.map((r) => r.quarter))].sort(), [rows]);
  const first = quarters[0], last = quarters[quarters.length - 1], previous = quarters[quarters.length - 2];
  const total = useCallback((quarter: string, segment?: string) => rows.filter((r) => r.quarter === quarter && (!segment || r.segment === segment)).reduce((sum, r) => sum + r.revenue_usd_k, 0), [rows]);

  // Page -> agent: a selection becomes context for the next request.
  const select = useCallback((segment: string, quarter: string) => {
    setSelected({ segment, quarter });
    setFocus(segment as Segment);
    client.sendAppEvent("app.user_selection", { entity_type: "revenue_segment", entity_id: segment, quarter, selected: true });
  }, [client]);

  const kpis: Kpi[] = useMemo(() => {
    if (!last) return [];
    const delta = (now: number, before: number) => `${now >= before ? "+" : ""}${(((now - before) / before) * 100).toFixed(1)}%`;
    const card = (label: string, segment?: string): Kpi => {
      const now = total(last, segment), before = total(previous ?? last, segment);
      return {
        value: usd(now), label, note: previous ? delta(now, before) : undefined, noteTone: now >= before ? "ok" : "danger",
        highlight: Boolean(segment && ui.state.highlights[`segment:${segment}`]),
        onClick: segment ? () => select(segment, last) : undefined, selected: Boolean(segment && focus === segment),
      };
    };
    return [card(`Total revenue, ${last}`), card("Enterprise", "enterprise"), card("Mid-market", "mid-market"), card("SMB", "smb")];
  }, [last, previous, total, select, focus, ui.state.highlights]);

  const tableRows = useMemo(() => rows.filter((r) => focus === "all" || r.segment === focus).sort((a, b) => a.quarter.localeCompare(b.quarter) || a.segment.localeCompare(b.segment)), [rows, focus]);
  const highlightNote = Object.entries(ui.state.highlights).find(([key]) => key.startsWith("segment:"))?.[1].note;

  // Per-segment summary for the legend card: latest quarter, change since the first quarter, renewal rate.
  const segmentSummary = useMemo(() => SEGMENTS.map((segment) => {
    const firstRow = rows.find((r) => r.quarter === first && r.segment === segment);
    const lastRow = rows.find((r) => r.quarter === last && r.segment === segment);
    const change = firstRow && lastRow ? ((lastRow.revenue_usd_k - firstRow.revenue_usd_k) / firstRow.revenue_usd_k) * 100 : 0;
    return { segment, revenue: lastRow?.revenue_usd_k ?? 0, change, renewal: lastRow?.renewal_rate ?? 0 };
  }), [rows, first, last]);

  return (
    <WithRail
      header={<PageHeader title="Analyst workspace" subtitle={`Halden Systems, fiscal 2026. Revenue by customer segment, ${first ?? "–"} to ${last ?? "–"}; changes are against the previous quarter. Ask the assistant about it out loud.`} />}
      rail={<><SessionControls compact /><AgentCards /><Conversation /><EventLog /><TaskCards /></>}>

      {rows.length === 0 ? (
        <div className="card p-6 text-sm text-muted">No revenue data is loaded. Run <code className="mono text-ink">make seed</code> to load the demo data set.</div>
      ) : (
        <>
          <KpiRow items={kpis} />
          {highlightNote && <p className="mt-2 text-[13px] text-accent2" role="status">Highlighted by the assistant: {highlightNote}</p>}

          <SectionHead title="Revenue by segment">
            <Segmented label="Segment" value={focus} onChange={(value) => { setFocus(value); setSelected(null); }}
              options={[{ value: "all", label: "All segments" }, ...SEGMENTS.map((s) => ({ value: s, label: SEGMENT_LABEL[s] }))]} />
          </SectionHead>
          <div className="grid grid-cols-[minmax(0,1fr)] gap-3 min-[1500px]:grid-cols-2">
            <div className="card min-w-0 p-4">
              <h3 className="text-[15px] font-medium">Quarterly revenue</h3>
              <p className="mb-2 text-[13px] text-muted">US dollars. Select a bar to give the assistant that segment as context.</p>
              <RevenueChart rows={rows} focus={focus === "all" ? null : focus} onSelect={select} />
            </div>
            <div className="card min-w-0 p-4">
              <h3 className="text-[15px] font-medium">Segments, {last}</h3>
              <p className="mb-3 text-[13px] text-muted">Change since {first}. Select a segment to focus the chart and the table.</p>
              <ul className="space-y-2">
                {segmentSummary.map((item) => {
                  const active = focus === item.segment;
                  return (
                    <li key={item.segment}>
                      <button type="button" aria-pressed={active} onClick={() => select(item.segment, last)} data-highlight={ui.state.highlights[`segment:${item.segment}`] ? true : undefined}
                        className={`flex w-full items-center justify-between gap-3 rounded-xl border px-3 py-3 text-left transition-colors hover:bg-tint/[0.04] ${active ? "border-accent2 bg-tint/[0.04]" : "border-stroke"}`}>
                        <span className="flex min-w-0 items-center gap-2.5">
                          <span className="h-2.5 w-2.5 flex-none rounded-[3px]" style={{ background: SEGMENT_COLOR[item.segment] }} />
                          <span className="whitespace-nowrap text-sm">{SEGMENT_LABEL[item.segment]}</span>
                        </span>
                        <span className="flex flex-none items-center gap-3 text-sm tabular-nums">
                          <span>{usd(item.revenue)}</span>
                          <StatusText tone={item.change >= 0 ? "ok" : "danger"}>{item.change >= 0 ? "+" : ""}{item.change.toFixed(1)}%</StatusText>
                          <span className="hidden text-muted min-[1700px]:inline max-[1499px]:sm:inline">renewal {Math.round(item.renewal * 100)}%</span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>

          <SectionHead title="Quarterly detail" href="/reports" linkLabel="View all reports" />
          <DataTable
            rows={tableRows}
            rowKey={(r) => `${r.quarter}-${r.segment}`}
            empty="No rows for this segment."
            onRowClick={(r) => select(r.segment, r.quarter)}
            isSelected={(r) => selected?.segment === r.segment && selected.quarter === r.quarter}
            columns={[
              { header: "Quarter", cell: (r) => r.quarter },
              { header: "Segment", cell: (r) => (<span className="flex items-center gap-2 whitespace-nowrap"><span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: SEGMENT_COLOR[r.segment] }} />{SEGMENT_LABEL[r.segment]}</span>) },
              { header: "Revenue", cell: (r) => usd(r.revenue_usd_k), className: "tabular-nums" },
              { header: "Renewal rate", cell: (r) => (<StatusText tone={r.renewal_rate >= 0.88 ? "ok" : r.renewal_rate >= 0.82 ? "warn" : "danger"}>{Math.round(r.renewal_rate * 100)}%</StatusText>), className: "tabular-nums" },
              { header: "Churned ARR", cell: (r) => usd(r.churned_arr_usd_k), className: "tabular-nums" },
            ]}
          />
        </>
      )}

      <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <button type="button" className="btn btn-primary btn-wide" disabled={!connected} title={connected ? undefined : "Start a voice session first"}
          onClick={() => client.sendText("Compare the last three quarterly reports and explain why revenue declined.")}>
          Ask why revenue declined
        </button>
        <div className="flex flex-wrap gap-3">
          <Link href="/reports" className="btn btn-light btn-wide">View all reports</Link>
          <Link href="/console/agents" className="btn btn-light btn-wide">Configure agents</Link>
        </div>
      </div>

      {ui.state.cards.length > 0 && (
        <>
          <SectionHead title="Findings from the reasoning agent" href="/reports" linkLabel="Open the report library" />
          <ResultCards />
        </>
      )}

      <SectionHead title="Schedule a review" />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3 min-[1500px]:grid-cols-2">
        <ReviewForm connected={connected} />
        <div className="card min-w-0 p-4">
          <h3 className="text-[15px] font-medium">Scheduled reviews</h3>
          {reviews.length === 0 ? (
            <p className="mt-2 text-sm text-muted">None yet. A review is only created after you approve it in the confirmation dialog.</p>
          ) : (
            <ul className="mt-2 divide-y divide-stroke">
              {reviews.slice(0, 5).map((review) => (
                <li key={review.review_id} className="enter flex items-start gap-3 py-2.5">
                  <span className="mt-0.5 text-accent2"><Icon.calendar size={16} /></span>
                  <div className="min-w-0">
                    <p className="text-sm">{review.title}</p>
                    <p className="text-[13px] text-muted">{review.scheduled_for}{review.attendees.length ? ` · ${review.attendees.join(", ")}` : ""}</p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </WithRail>
  );
}

function ReviewForm({ connected }: { connected: boolean }) {
  const client = useVoiceClient();
  const ui = useUi();
  const form = ui.state.forms[FORM_ID] ?? { values: {}, filledBy: {} };
  const values = { title: "", when: "", attendees: "", notes: "", ...form.values };
  const timer = useRef<number | null>(null);

  const set = (key: string, value: string) => {
    ui.setForm(FORM_ID, { [key]: value }, "user");
    // Page -> agent, debounced: the agent sees what the user typed.
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => client.sendAppEvent("app.form_updated", { form_id: FORM_ID, values: { ...values, [key]: value } }), 600);
  };
  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);

  const ready = connected && values.title.trim().length > 2 && values.when.trim().length > 2;
  const ask = () => {
    const who = values.attendees.trim() ? ` with ${values.attendees.trim()}` : "";
    const notes = values.notes.trim() ? ` Notes: ${values.notes.trim()}` : "";
    client.sendText(`Schedule a review titled "${values.title.trim()}" for ${values.when.trim()}${who}.${notes}`);
  };
  const field = (key: keyof typeof values, label: string, placeholder: string) => (
    <div>
      <label className="field-label" htmlFor={`review-${key}`}>{label}</label>
      <input id={`review-${key}`} className="field" value={values[key]} placeholder={placeholder} autoComplete="off" maxLength={200}
        data-filled={form.filledBy[key] === "agent" ? "agent" : undefined} onChange={(e) => set(key, e.target.value)} />
    </div>
  );
  const agentFilled = Object.values(form.filledBy).includes("agent");
  return (
    <form className="card min-w-0 p-4" onSubmit={(e) => { e.preventDefault(); if (ready) ask(); }}>
      <h3 className="text-[15px] font-medium">Review details</h3>
      <p className="mb-3 text-[13px] text-muted">Fill this in, or say “schedule a revenue review with the finance leads on Friday at ten”.</p>
      <div className="grid gap-3 sm:grid-cols-2 min-[1500px]:max-[1799px]:grid-cols-1">
        {field("title", "Title", "Enterprise revenue review")}
        {field("when", "When", "Friday 10:00")}
        {field("attendees", "Attendees", "finance-leads, customer-success")}
        {field("notes", "Notes (optional)", "Bring the renewal pipeline")}
      </div>
      {agentFilled && <p className="mt-2 text-[13px] text-accent2" role="status">Fields outlined in teal were filled in by the assistant.</p>}
      <div className="mt-4 flex items-center justify-between gap-3">
        <span className="text-[13px] text-muted">{connected ? "The assistant asks for your approval before anything is created." : "Start a voice session to use the assistant."}</span>
        <button type="submit" className="btn btn-primary is-teal btn-sm" disabled={!ready}>Ask the assistant to schedule</button>
      </div>
    </form>
  );
}
