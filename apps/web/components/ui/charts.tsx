"use client";

import { useEffect, useRef, useState } from "react";

/*
 * Small single-series charts for the console pages. One hue (the accent, or a
 * status colour when the bar *is* a status), thin marks with a 4px rounded end
 * anchored to the baseline, recessive axes, values in text ink, and a hover
 * tooltip on every mark. Single series, so no legend: the section title names it.
 * Every chart here sits next to the table or list it summarises (its table view).
 */

export interface BarDatum {
  label: string;
  value: number;
  /** Text shown for the value, e.g. "12.3 s". Defaults to the number. */
  display?: string;
  /** CSS colour for this bar; defaults to the accent. */
  color?: string;
  /** Extra line in the tooltip. */
  hint?: string;
}

function useWidth(min = 200) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(480);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => setW(Math.max(min, Math.round(entry.contentRect.width))));
    observer.observe(node);
    return () => observer.disconnect();
  }, [min]);
  return [ref, w] as const;
}

function Tooltip({ x, y, title, value, hint, width }: { x: number; y: number; title: string; value: string; hint?: string; width: number }) {
  const left = Math.min(Math.max(x, 70), width - 70);
  return (
    <div className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full rounded-lg border border-stroke-strong bg-surface px-2.5 py-1.5 text-xs shadow-lg"
      style={{ left, top: y - 6 }} role="status">
      <div className="font-medium">{value}</div>
      <div className="text-muted">{title}</div>
      {hint && <div className="text-muted">{hint}</div>}
    </div>
  );
}

/** Horizontal bars, sorted as given. For "how much of each" comparisons. */
export function BarList({ data, label, max }: { data: BarDatum[]; label: string; max?: number }) {
  const [ref, W] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const top = max ?? Math.max(...data.map((d) => d.value), 1);
  const rowH = 30, valueW = 76;
  // Label column sized to the longest label (about 7 px per character at 12 px), within 30–45% of the width.
  const longest = Math.max(...data.map((d) => d.label.length), 4);
  const labelW = Math.round(Math.min(Math.max(longest * 7 + 10, W * 0.3), W * 0.45));
  const maxChars = Math.max(6, Math.floor((labelW - 10) / 7));
  const barW = Math.max(40, W - labelW - valueW - 8);
  const H = data.length * rowH;
  return (
    <div ref={ref} className="relative" role="img" aria-label={`${label}: ${data.map((d) => `${d.label} ${d.display ?? d.value}`).join(", ")}`}>
      <svg width={W} height={H} className="block">
        {data.map((d, i) => {
          const w = Math.max(3, (d.value / top) * barW);
          const y = i * rowH;
          return (
            <g key={d.label} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={0} y={y} width={W} height={rowH} fill="transparent" />
              <text x={0} y={y + rowH / 2 + 4} className="fill-[var(--color-ink)] text-[12px]">
                {d.label.length > maxChars ? `${d.label.slice(0, maxChars - 1)}…` : d.label}
              </text>
              <rect x={labelW} y={y + 9} width={barW} height={12} rx={4} fill="var(--color-tint)" opacity={0.05} />
              <rect x={labelW} y={y + 9} width={w} height={12} rx={4} fill={d.color ?? "var(--color-accent)"} opacity={hover === null || hover === i ? 1 : 0.45} />
              <text x={labelW + barW + 8} y={y + rowH / 2 + 4} className="fill-[var(--color-ink)] text-[12px] tabular-nums">{d.display ?? d.value}</text>
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <Tooltip x={labelW + Math.max(3, (data[hover].value / top) * barW)} y={hover * rowH + 9} width={W}
          title={data[hover].label} value={data[hover].display ?? String(data[hover].value)} hint={data[hover].hint} />
      )}
    </div>
  );
}

/** Vertical columns over a sequence (time order). For runs, sessions, turns. */
export function Columns({ data, label, height = 120, unit = "" , reference }: {
  data: BarDatum[]; label: string; height?: number; unit?: string;
  /** Optional dashed target line, e.g. a latency budget. */
  reference?: { value: number; label: string };
}) {
  const [ref, W] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const PAD = { top: 14, bottom: 18, left: 34, right: 6 };
  // Axis top on a clean value (1, 2, 2.5, 5 × 10^k per half), so the ticks read 0 / 50 / 100, not 0 / 101 / 201.
  const raw = Math.max(...data.map((d) => d.value), reference?.value ?? 0, 0.001) * 1.05;
  const mag = 10 ** Math.floor(Math.log10(raw / 2));
  const half = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((h) => h * 2 >= raw) ?? raw / 2;
  const top = half * 2;
  const innerW = W - PAD.left - PAD.right, innerH = height - PAD.top - PAD.bottom;
  const slot = innerW / Math.max(data.length, 1);
  const barW = Math.max(4, Math.min(28, slot - 4));
  const y = (v: number) => PAD.top + innerH - (v / top) * innerH;
  const ticks = [0, top / 2, top].map((t) => Number(t.toPrecision(3)));
  return (
    <div ref={ref} className="relative" role="img" aria-label={`${label}: ${data.map((d) => `${d.label} ${d.display ?? d.value}`).join(", ")}`}>
      <svg width={W} height={height} className="block">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} stroke="var(--color-stroke)" />
            <text x={PAD.left - 6} y={y(t) + 4} textAnchor="end" className="fill-[var(--color-muted)] text-[10px] tabular-nums">{t}{unit}</text>
          </g>
        ))}
        {reference && (
          <g>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(reference.value)} y2={y(reference.value)} stroke="var(--color-muted)" strokeDasharray="4 4" />
            <text x={W - PAD.right} y={y(reference.value) - 4} textAnchor="end" className="fill-[var(--color-muted)] text-[10px]">{reference.label}</text>
          </g>
        )}
        {data.map((d, i) => {
          const x = PAD.left + i * slot + (slot - barW) / 2;
          const h = Math.max(2, PAD.top + innerH - y(d.value));
          return (
            <g key={`${d.label}-${i}`} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={PAD.left + i * slot} y={PAD.top} width={slot} height={innerH} fill="transparent" />
              {/* 4px rounded top, square foot on the baseline */}
              <path d={`M${x},${PAD.top + innerH} v${-(h - 4)} q0,-4 4,-4 h${barW - 8} q4,0 4,4 v${h - 4} z`}
                fill={d.color ?? "var(--color-accent)"} opacity={hover === null || hover === i ? 1 : 0.45} />
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <Tooltip x={PAD.left + hover * slot + slot / 2} y={y(data[hover].value)} width={W}
          title={data[hover].label} value={data[hover].display ?? `${data[hover].value}${unit}`} hint={data[hover].hint} />
      )}
    </div>
  );
}

/** One horizontal bar split into status parts (done / failed / …), each labelled. */
export function StatusBar({ parts }: { parts: { label: string; value: number; color: string }[] }) {
  const total = parts.reduce((a, p) => a + p.value, 0) || 1;
  return (
    <div>
      <div className="flex h-2.5 w-full gap-[2px] overflow-hidden rounded-full" role="img"
        aria-label={parts.map((p) => `${p.label} ${p.value}`).join(", ")}>
        {parts.filter((p) => p.value > 0).map((p) => (
          <span key={p.label} title={`${p.label}: ${p.value}`} style={{ width: `${(p.value / total) * 100}%`, background: p.color }} className="h-full first:rounded-l-full last:rounded-r-full" />
        ))}
      </div>
      <div className="mt-2 flex flex-wrap gap-3 text-xs text-muted">
        {parts.map((p) => (
          <span key={p.label} className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full" style={{ background: p.color }} />{p.label} <span className="text-ink tabular-nums">{p.value}</span>
          </span>
        ))}
      </div>
    </div>
  );
}
