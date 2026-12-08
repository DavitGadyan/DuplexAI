"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Icon } from "./icons";

export type Tone = "accent" | "teal" | "ok" | "warn" | "danger" | "info" | "muted";

/** Title plus, at most, one short line (keep it under ~8 words). */
export function PageHeader({ title, subtitle, icon, children }: { title: string; subtitle?: string; icon?: ReactNode; children?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="flex items-center gap-3 text-[32px] font-bold sm:text-[40px]">
          {icon && <span className="grid h-10 w-10 place-items-center rounded-xl border border-stroke bg-tint/5 text-accent">{icon}</span>}
          {title}
        </h1>
        {subtitle && <p className="mt-2 text-[15px] text-muted">{subtitle}</p>}
      </div>
      {children}
    </header>
  );
}

export function SectionHead({ title, href, linkLabel = "View all", children }: { title: string; href?: string; linkLabel?: string; children?: ReactNode }) {
  return (
    <div className="mb-3 mt-7 flex flex-wrap items-center justify-between gap-3">
      <h2 className="text-2xl font-medium">{title}</h2>
      {href ? (
        <Link href={href} className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
          {linkLabel} <Icon.arrowUpRight size={14} />
        </Link>
      ) : (
        children
      )}
    </div>
  );
}

export interface Kpi {
  id?: string;
  /** Small icon shown before the label. */
  icon?: ReactNode;
  value: string;
  label: string;
  note?: string;
  noteTone?: Tone;
  highlight?: boolean;
  onClick?: () => void;
  selected?: boolean;
}

/** Four equal cards: big value top-left, small note top-right, muted label below. */
export function KpiRow({ items }: { items: Kpi[] }) {
  return (
    // Columns follow the row's own width, not the viewport: beside the right rail the
    // row can be narrow on a wide screen, and a note must never leave its card.
    <div className="@container">
    <div className="grid grid-cols-2 gap-3 @min-[680px]:grid-cols-4">
      {items.map((kpi) => {
        const body = (
          <>
            <div className="flex flex-wrap items-start justify-between gap-x-2 gap-y-1">
              <span className="font-[family-name:var(--font-display)] text-2xl font-bold leading-none @min-[736px]:text-[28px]">{kpi.value}</span>
              {kpi.note && (
                <span className="max-w-full text-xs" style={{ color: kpi.noteTone ? `var(--color-${kpi.noteTone === "teal" ? "accent2" : kpi.noteTone})` : "var(--color-ink)" }}>
                  {kpi.note}
                </span>
              )}
            </div>
            <div className="mt-3 flex items-center gap-1.5 text-[13px] text-muted">
              {kpi.icon && <span className="text-accent" aria-hidden="true">{kpi.icon}</span>}
              {kpi.label}
            </div>
          </>
        );
        const className = "card flex min-h-[100px] min-w-0 flex-col items-stretch p-4 text-left transition-[border-color,box-shadow] duration-200";
        return kpi.onClick ? (
          <button key={kpi.label} type="button" onClick={kpi.onClick} aria-pressed={kpi.selected} data-highlight={kpi.highlight || undefined}
            className={`${className} hover:border-stroke-strong ${kpi.selected ? "!border-accent2" : ""}`}>
            {body}
          </button>
        ) : (
          <div key={kpi.label} className={className} data-highlight={kpi.highlight || undefined}>{body}</div>
        );
      })}
    </div>
    </div>
  );
}

export function Segmented<T extends string>({ value, onChange, options, label, stretch }: {
  value: T; onChange: (value: T) => void; label: string; stretch?: boolean;
  options: { value: T; label: string; disabled?: boolean; title?: string }[];
}) {
  return (
    <div className={`segmented ${stretch ? "is-stretch" : ""}`} role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} disabled={o.disabled} title={o.title} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Chip({ tone, children, live }: { tone?: Tone; children: ReactNode; live?: boolean }) {
  return (
    <span className="chip" data-tone={tone}>
      {live && <span className="dot" data-tone={tone} data-live="true" />}
      {children}
    </span>
  );
}

export function StatusText({ tone, children }: { tone: Tone; children: ReactNode }) {
  const color = tone === "teal" ? "accent2" : tone;
  return <span style={{ color: `var(--color-${color})` }}>{children}</span>;
}

export interface Column<T> {
  header: string;
  cell: (row: T) => ReactNode;
  className?: string;
}

export function DataTable<T>({ columns, rows, empty, rowKey, onRowClick, isSelected, compact }: {
  columns: Column<T>[]; rows: T[]; empty: ReactNode; rowKey: (row: T) => string;
  onRowClick?: (row: T) => void; isSelected?: (row: T) => boolean; compact?: boolean;
}) {
  return (
    <div className="card overflow-x-auto">
      <table className={`w-full border-collapse ${compact ? "min-w-[400px] [&_td]:!px-3 [&_th]:!px-3" : "min-w-[560px]"}`}>
        <thead>
          <tr>{columns.map((c) => (<th key={c.header} scope="col" className={`table-head ${c.className ?? ""}`}>{c.header}</th>))}</tr>
        </thead>
        <tbody>
          {rows.length === 0 && (<tr><td colSpan={columns.length} className="table-cell py-10 text-center text-muted">{empty}</td></tr>)}
          {rows.map((row) => {
            const selected = isSelected?.(row);
            return (
              <tr key={rowKey(row)} data-highlight={selected || undefined}
                className={`${onRowClick ? "cursor-pointer hover:bg-tint/[0.03]" : ""} ${selected ? "bg-tint/[0.04]" : ""}`}
                tabIndex={onRowClick ? 0 : undefined}
                onKeyDown={onRowClick ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onRowClick(row); } } : undefined}
                onClick={onRowClick ? () => onRowClick(row) : undefined}>
                {columns.map((c) => (<td key={c.header} className={`table-cell ${c.className ?? ""}`}>{c.cell(row)}</td>))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function EmptyState({ title, body, children }: { title: string; body: string; children?: ReactNode }) {
  return (
    <div className="card flex flex-col items-start gap-2 p-6">
      <h3 className="text-lg font-medium">{title}</h3>
      <p className="max-w-[60ch] text-sm text-muted">{body}</p>
      {children && <div className="mt-2 flex flex-wrap gap-2">{children}</div>}
    </div>
  );
}

export function ErrorNotice({ code, message, hint }: { code: string; message: string; hint?: string }) {
  return (
    <div role="alert" className="card flex items-start gap-3 border-danger/40 p-4">
      <span className="mt-0.5 text-danger"><Icon.alert /></span>
      <div>
        <p className="text-sm">{message}</p>
        {hint && <p className="mt-1 text-sm text-muted">{hint}</p>}
        <p className="mono mt-2 text-muted">{code}</p>
      </div>
    </div>
  );
}

/**
 * Modal in the template's accent-tinted glass style. Focus moves in on open,
 * Tab stays inside, Escape and the backdrop close it, focus returns on close.
 */
export function Modal({ open, onClose, title, children, footer, tone = "accent", wide }: {
  open: boolean; onClose: () => void; title: string; children: ReactNode; footer?: ReactNode; tone?: "accent" | "plain"; wide?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const node = ref.current;
    const focusables = () => Array.from(node?.querySelectorAll<HTMLElement>('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])') ?? []).filter((el) => !el.hasAttribute("disabled"));
    (focusables()[1] ?? focusables()[0] ?? node)?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { event.preventDefault(); onClose(); }
      if (event.key !== "Tab") return;
      const items = focusables();
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("keydown", onKey); previous?.focus?.(); };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center p-4">
      <div className="absolute inset-0 bg-scrim backdrop-blur-[2px]" onClick={onClose} aria-hidden="true" />
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}
        className={`${tone === "accent" ? "card-accent" : "card !bg-surface"} relative max-h-[86vh] w-full overflow-y-auto p-6 ${wide ? "max-w-[760px]" : "max-w-[640px]"}`}
        style={{ animation: "modal-in var(--dur-base) var(--ease-out) both" }}>
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 id={titleId} className="text-2xl font-medium">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="-mr-1 -mt-1 grid h-8 w-8 place-items-center rounded-lg text-ink/80 hover:bg-tint/10 hover:text-ink">
            <Icon.close />
          </button>
        </div>
        {children}
        {footer && <div className="mt-5 grid grid-cols-2 gap-3">{footer}</div>}
      </div>
    </div>
  );
}

/** Three-dot stepper from the template's modal. */
export function Stepper({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="mb-5 flex items-start" aria-label="Progress">
      {steps.map((step, i) => {
        const state = i < current ? "done" : i === current ? "current" : "todo";
        return (
          <li key={step} className="flex flex-1 items-start last:flex-none" aria-current={state === "current" ? "step" : undefined}>
            <div className="flex flex-col items-center gap-1.5">
              <span className={`grid h-8 w-8 place-items-center rounded-full border ${state === "todo" ? "border-tint/30 text-tint/50" : state === "current" ? "border-accent text-accent" : "border-ink bg-ink text-ground"}`}>
                {state === "done" ? <Icon.check size={14} /> : <span className="h-1.5 w-1.5 rounded-full bg-current" />}
              </span>
              <span className={`text-xs ${state === "current" ? "text-accent" : state === "done" ? "text-ink" : "text-muted"}`}>{step}</span>
            </div>
            {i < steps.length - 1 && <span className="mx-2 mt-4 h-px flex-1 bg-tint/20" aria-hidden="true" />}
          </li>
        );
      })}
    </ol>
  );
}

export function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (next: boolean) => void; label: string }) {
  return (
    <label className="flex cursor-pointer items-center gap-3 text-sm">
      <button type="button" role="switch" aria-checked={checked} className="toggle" onClick={() => onChange(!checked)} />
      {label}
    </label>
  );
}

export function NoteBox({ title, children, tone = "accent" }: { title: string; children: ReactNode; tone?: "accent" | "teal" }) {
  const color = tone === "accent" ? "var(--color-accent)" : "var(--color-accent2)";
  return (
    <div className="rounded-xl p-3" style={{ border: `1px solid color-mix(in srgb, ${color} 55%, transparent)`, background: `color-mix(in srgb, ${color} 14%, transparent)` }}>
      <div className="flex items-center gap-2 text-sm font-medium"><span style={{ color }}><Icon.shield size={16} /></span>{title}</div>
      <div className="mt-1 pl-6 text-[13px] text-ink/80">{children}</div>
    </div>
  );
}

/**
 * Full-width row cards (the template's "Recent Reports" list): accent icon, title,
 * one meta line, chips, and square icon actions on the right.
 */
export function RowList({ children, empty }: { children: ReactNode[]; empty: ReactNode }) {
  if (children.length === 0) return <div className="card p-5 text-sm text-muted">{empty}</div>;
  return <ul className="space-y-2">{children}</ul>;
}

export function RowItem({ icon, title, meta, chips, actions }: { icon: ReactNode; title: ReactNode; meta: ReactNode; chips?: ReactNode; actions?: ReactNode }) {
  return (
    <li className="card enter flex flex-wrap items-start justify-between gap-3 p-4">
      <div className="flex min-w-0 items-start gap-3">
        <span className="mt-0.5 flex-none text-accent">{icon}</span>
        <div className="min-w-0">
          <p className="text-[15px]">{title}</p>
          <p className="mt-1 text-[13px] text-muted">{meta}</p>
          {chips && <div className="mt-2.5 flex flex-wrap gap-1.5">{chips}</div>}
        </div>
      </div>
      {actions && <div className="flex flex-none items-center gap-2">{actions}</div>}
    </li>
  );
}

/** A chip with a leading icon; `title` carries the long explanation as a tooltip. */
export function IconChip({ icon, children, tone, title }: { icon?: ReactNode; children: ReactNode; tone?: Tone; title?: string }) {
  return (
    <span className="chip inline-flex items-center gap-1" data-tone={tone} title={title}>
      {icon && <span aria-hidden="true" className="inline-flex">{icon}</span>}
      {children}
    </span>
  );
}

/** Long text cut to a few lines, with a toggle. Use for answers, personas and descriptions. */
export function Clamp({ children, lines = 2, className = "" }: { children: ReactNode; lines?: 1 | 2 | 3; className?: string }) {
  const [open, setOpen] = useState(false);
  const clamp = lines === 1 ? "line-clamp-1" : lines === 2 ? "line-clamp-2" : "line-clamp-3";
  return (
    <div className={className}>
      <div className={open ? "" : clamp}>{children}</div>
      <button type="button" className="mt-1 text-xs text-accent hover:underline" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        {open ? "Less" : "More"}
      </button>
    </div>
  );
}

/** Section that starts folded: a one-line summary, details on demand. */
export function Fold({ summary, children, defaultOpen = false }: { summary: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  return (
    <details className="card group" open={defaultOpen}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 p-4 text-sm">
        <span className="flex items-center gap-2">{summary}</span>
        <Icon.chevronRight size={16} className="text-muted transition-transform group-open:rotate-90" />
      </summary>
      <div className="border-t border-stroke p-4">{children}</div>
    </details>
  );
}
