"use client";

import { useEffect, useRef, useState } from "react";

export interface RevenueRow {
  quarter: string;
  segment: string;
  revenue_usd_k: number;
  customers: number;
  renewal_rate: number;
  churned_arr_usd_k: number;
}

export const SEGMENTS = ["enterprise", "mid-market", "smb"] as const;
export type Segment = (typeof SEGMENTS)[number];

export const SEGMENT_LABEL: Record<string, string> = { enterprise: "Enterprise", "mid-market": "Mid-market", smb: "SMB" };
// Colour follows the segment, never its position: filtering never repaints a series.
export const SEGMENT_COLOR: Record<string, string> = {
  enterprise: "var(--color-series-1)", "mid-market": "var(--color-series-2)", smb: "var(--color-series-3)",
};

export const usd = (k: number) => (k >= 1000 ? `$${(k / 1000).toFixed(2)}M` : `$${Math.round(k)}k`);

const H = 170, PAD = { top: 22, right: 12, bottom: 30, left: 40 };

/**
 * Grouped bars: quarter on the x-axis, one bar per segment, one y-scale.
 * Bars are thin with a 4px rounded top and a 2px gap; grid and axes are
 * recessive; values are direct-labelled only on the focused series. The
 * quarterly table next to the chart is its accessible table view.
 */
export function RevenueChart({ rows, focus, onSelect }: { rows: RevenueRow[]; focus: Segment | null; onSelect: (segment: Segment, quarter: string) => void }) {
  const [hover, setHover] = useState<{ quarter: string; segment: string } | null>(null);
  // Draw at the container's real width (1 SVG unit = 1 CSS pixel) so text never scales down.
  const frame = useRef<HTMLElement>(null);
  const [W, setW] = useState(560);
  useEffect(() => {
    const node = frame.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => setW(Math.max(260, Math.round(entry.contentRect.width))));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const quarters = [...new Set(rows.map((r) => r.quarter))].sort();
  const max = Math.max(...rows.map((r) => r.revenue_usd_k), 1);
  const top = Math.ceil(max / 2000) * 2000;
  const ticks = [0, top / 4, top / 2, (top * 3) / 4, top];
  const innerW = W - PAD.left - PAD.right, innerH = H - PAD.top - PAD.bottom;
  const groupW = innerW / Math.max(quarters.length, 1);
  const barW = Math.max(8, Math.min(40, (groupW - (W < 420 ? 16 : 36)) / SEGMENTS.length - 2));
  const y = (v: number) => PAD.top + innerH - (v / top) * innerH;
  const active = hover ? rows.find((r) => r.quarter === hover.quarter && r.segment === hover.segment) : null;

  return (
    <figure ref={frame} className="relative m-0">
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="block max-w-full" role="group" aria-label="Revenue by segment and quarter, in US dollars. The same data is in the table beside this chart.">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} stroke="color-mix(in srgb, var(--color-tint) 7%, transparent)" strokeWidth={1} />
            <text x={PAD.left - 8} y={y(t) + 4} textAnchor="end" fontSize={11} fill="var(--color-muted)">{t === 0 ? "0" : `${t / 1000}M`}</text>
          </g>
        ))}
        {quarters.map((quarter, qi) => {
          const groupX = PAD.left + qi * groupW + (groupW - SEGMENTS.length * (barW + 2)) / 2;
          return (
            <g key={quarter}>
              <text x={PAD.left + qi * groupW + groupW / 2} y={H - 9} textAnchor="middle" fontSize={12} fill="var(--color-muted)">{quarter}</text>
              {SEGMENTS.map((segment, si) => {
                const row = rows.find((r) => r.quarter === quarter && r.segment === segment);
                if (!row) return null;
                const x = groupX + si * (barW + 2);
                const barY = y(row.revenue_usd_k);
                const h = PAD.top + innerH - barY;
                const dim = focus !== null && focus !== segment;
                const isHover = hover?.quarter === quarter && hover.segment === segment;
                const r = Math.min(4, barW / 2, h);
                return (
                  <g key={segment}>
                    <path d={`M${x},${barY + h} V${barY + r} Q${x},${barY} ${x + r},${barY} H${x + barW - r} Q${x + barW},${barY} ${x + barW},${barY + r} V${barY + h} Z`}
                      fill={SEGMENT_COLOR[segment]} opacity={dim ? 0.28 : isHover ? 1 : 0.92}
                      style={{ transition: "opacity 160ms var(--ease-out)" }} />
                    {focus === segment && (
                      <text x={x + barW / 2} y={barY - 6} textAnchor="middle" fontSize={11} fill="var(--color-ink)">{usd(row.revenue_usd_k)}</text>
                    )}
                    {/* Hit target larger than the mark; keyboard reachable. */}
                    <rect x={x - 1} y={PAD.top} width={barW + 2} height={innerH} fill="transparent" tabIndex={0} role="button" style={{ cursor: "pointer", outlineOffset: -2 }}
                      aria-label={`${SEGMENT_LABEL[segment]}, ${quarter}: ${usd(row.revenue_usd_k)}, renewal rate ${Math.round(row.renewal_rate * 100)} percent. Select to tell the assistant.`}
                      onMouseEnter={() => setHover({ quarter, segment })} onMouseLeave={() => setHover(null)}
                      onFocus={() => setHover({ quarter, segment })} onBlur={() => setHover(null)}
                      onClick={() => onSelect(segment, quarter)}
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(segment, quarter); } }} />
                  </g>
                );
              })}
            </g>
          );
        })}
        <line x1={PAD.left} x2={W - PAD.right} y1={PAD.top + innerH} y2={PAD.top + innerH} stroke="color-mix(in srgb, var(--color-tint) 22%, transparent)" strokeWidth={1} />
      </svg>
      {active && hover && (
        <div role="status" className="pointer-events-none absolute right-2 top-0 rounded-lg border border-stroke-strong bg-surface-2 px-3 py-2 text-[13px] shadow-none">
          <div className="flex items-center gap-2 font-medium">
            <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: SEGMENT_COLOR[active.segment] }} />
            {SEGMENT_LABEL[active.segment]} · {active.quarter}
          </div>
          <div className="mt-1 text-muted">Revenue <span className="text-ink">{usd(active.revenue_usd_k)}</span></div>
          <div className="text-muted">Renewal rate <span className="text-ink">{Math.round(active.renewal_rate * 100)}%</span></div>
          <div className="text-muted">Churned ARR <span className="text-ink">{usd(active.churned_arr_usd_k)}</span></div>
        </div>
      )}
      <figcaption className="mt-1 flex flex-wrap gap-x-4 gap-y-1 pl-10 text-[13px] text-muted">
        {SEGMENTS.map((segment) => (
          <span key={segment} className={`flex items-center gap-1.5 ${focus && focus !== segment ? "opacity-50" : "text-ink"}`}>
            <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: SEGMENT_COLOR[segment] }} />
            {SEGMENT_LABEL[segment]}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
