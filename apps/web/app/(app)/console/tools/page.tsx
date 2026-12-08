import Link from "next/link";
import { BarList } from "@/components/ui/charts";
import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, Fold, IconChip, KpiRow, PageHeader, SectionHead, StatusText, type Tone } from "@/components/ui/primitives";
import { formatDateTime, formatMs } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Tools" };

interface Tool { tool_id: string; name: string; description: string; kind: string; side_effect: boolean; requires_approval: boolean; timeout_ms: number; enabled: boolean }
interface Server { server_id: string; name: string; transport: string; command: string[]; url: string | null; tool_allowlist: string[]; enabled: boolean; healthy: boolean | null; last_checked_at: string | null }
interface Execution { tool_execution_id: string; tool_name: string; session_id: string | null; status: string; approval_status: string; result_summary: string | null; error: { code?: string } | null; duration_ms: number | null; created_at: string }
const TONE: Record<string, Tone> = { completed: "ok", failed: "danger", rejected: "danger", denied: "warn", running: "teal", requested: "muted", approved: "teal" };
const VISIBLE = 6;

function median(values: number[]): number | null {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

function policy(t: Tool) {
  if (t.requires_approval) return { icon: <Icon.lock size={16} />, label: "Approval required", tone: "warn" as Tone };
  if (t.side_effect) return { icon: <Icon.alert size={16} />, label: "Side effect", tone: "warn" as Tone };
  return { icon: <Icon.eye size={16} />, label: "Read only", tone: "muted" as Tone };
}

function ExecutionRows({ rows }: { rows: Execution[] }) {
  return (
    <>
      {rows.map((e) => (
        <tr key={e.tool_execution_id}>
          <td className="table-cell whitespace-nowrap">{e.session_id ? <Link className="hover:underline" href={`/console/sessions/${e.session_id}`}>{formatDateTime(e.created_at)}</Link> : formatDateTime(e.created_at)}</td>
          <td className="table-cell mono whitespace-nowrap">{e.tool_name}</td>
          <td className="table-cell">
            <span className="inline-flex items-center gap-1.5" title={`Approval: ${e.approval_status.replaceAll("_", " ")}`}>
              {e.status === "completed" ? <Icon.checkCircle size={14} className="text-ok" /> : ["failed", "rejected"].includes(e.status) ? <Icon.xCircle size={14} className="text-danger" /> : null}
              <StatusText tone={TONE[e.status] ?? "muted"}>{e.status}</StatusText>
            </span>
          </td>
          <td className="table-cell max-w-[360px] truncate text-muted" title={e.result_summary ?? e.error?.code ?? undefined}>{e.result_summary ?? e.error?.code ?? "–"}</td>
          <td className="table-cell text-right tabular-nums">{formatMs(e.duration_ms)}</td>
        </tr>
      ))}
    </>
  );
}

function ExecutionTable({ rows }: { rows: Execution[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] border-collapse text-[13px]">
        <thead><tr>{["Time", "Tool", "Outcome", "Result", "Duration"].map((h) => (<th key={h} scope="col" className={`table-head ${h === "Duration" ? "text-right" : ""}`}>{h}</th>))}</tr></thead>
        <tbody>
          {rows.length === 0 && (<tr><td colSpan={5} className="table-cell py-10 text-center text-muted">No tool has run yet.</td></tr>)}
          <ExecutionRows rows={rows} />
        </tbody>
      </table>
    </div>
  );
}

export default async function ToolsPage() {
  const ws = workspace();
  const result = await load(async () => ({
    registry: await api<{ tools: Tool[]; mcp_servers: Server[] }>("/v1/tools", { query: { project_id: ws.projectId } }),
    executions: await api<Execution[]>("/v1/tool-executions", { query: { project_id: ws.projectId, limit: 40 } }),
  }));
  if (result.error) return (<><PageHeader title="Tools" icon={<Icon.tools size={22} />} /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const { registry, executions } = result.data;
  const refused = executions.filter((e) => ["rejected", "denied"].includes(e.status)).length;

  // Charts summarise the same executions listed below (their table view).
  const names = [...new Set(executions.map((e) => e.tool_name))];
  const calls = names.map((n) => ({ label: n, value: executions.filter((e) => e.tool_name === n).length })).sort((a, b) => b.value - a.value);
  const durations = names
    .map((n) => ({ n, med: median(executions.filter((e) => e.tool_name === n && e.duration_ms != null).map((e) => e.duration_ms as number)) }))
    .filter((d): d is { n: string; med: number } => d.med != null)
    .sort((a, b) => b.med - a.med);

  return (
    <>
      <PageHeader title="Tools" icon={<Icon.tools size={22} />} subtitle="Validated, approved, audited" />
      <KpiRow items={[
        { icon: <Icon.tools size={14} />, value: String(registry.tools.filter((t) => t.enabled).length), label: "Enabled", note: `${registry.tools.length} registered` },
        { icon: <Icon.lock size={14} />, value: String(registry.tools.filter((t) => t.requires_approval).length), label: "Need approval", note: "consequential", noteTone: "warn" },
        { icon: <Icon.link size={14} />, value: String(registry.mcp_servers.length), label: "MCP servers", note: registry.mcp_servers.some((s) => s.healthy === false) ? "one unhealthy" : registry.mcp_servers.length ? "connected" : undefined, noteTone: registry.mcp_servers.some((s) => s.healthy === false) ? "danger" : "ok" },
        { icon: <Icon.bolt size={14} />, value: String(executions.length), label: "Recent calls", note: refused ? `${refused} refused` : undefined, noteTone: "warn" },
      ]} />

      <SectionHead title="Registered" />
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-5">
        {registry.tools.map((t) => {
          const p = policy(t);
          return (
            <li key={t.tool_id} className={`card flex flex-col gap-2 p-4 ${t.enabled ? "" : "opacity-50"}`}>
              <div className="flex items-center gap-2.5">
                <span className="grid h-8 w-8 flex-none place-items-center rounded-lg border border-stroke bg-tint/5" title={p.label} aria-label={p.label}
                  style={{ color: p.tone === "warn" ? "var(--color-warn)" : "var(--color-accent)" }}>{p.icon}</span>
                <h3 className="mono min-w-0 truncate text-[13px]" title={t.name}>{t.name}</h3>
              </div>
              <p className="truncate text-[12px] text-muted" title={t.description}>{t.description}</p>
              <div className="mt-auto flex flex-wrap gap-1.5">
                {t.kind === "mcp" ? <IconChip icon={<Icon.link size={12} />} tone="teal">MCP</IconChip> : <Chip tone="muted">built-in</Chip>}
                <IconChip icon={<Icon.clock size={12} />} title="Timeout">{formatMs(t.timeout_ms)}</IconChip>
              </div>
            </li>
          );
        })}
      </ul>

      <SectionHead title="MCP servers" />
      {registry.mcp_servers.length === 0 ? (
        <div className="card p-4 text-sm text-muted">None configured.</div>
      ) : (
        <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {registry.mcp_servers.map((s) => (
            <li key={s.server_id} className="card flex flex-wrap items-center gap-3 p-4" title={s.transport === "stdio" ? s.command.join(" ") : s.url ?? undefined}>
              <span className="grid h-8 w-8 flex-none place-items-center rounded-lg border border-stroke bg-tint/5 text-accent2"><Icon.link size={16} /></span>
              <div className="min-w-0 flex-1">
                <h3 className="text-[15px] font-medium">{s.name}</h3>
                <p className="text-[12px] text-muted">{s.transport} · checked {formatDateTime(s.last_checked_at)}</p>
              </div>
              <span className="flex items-center gap-1.5 text-[13px]" role="status"><span className="dot" data-tone={s.healthy ? "ok" : s.healthy === false ? "danger" : "muted"} />{s.healthy ? "Connected" : s.healthy === false ? "Unreachable" : "Not checked"}</span>
              <div className="flex w-full flex-wrap gap-1.5">
                {s.tool_allowlist.length ? s.tool_allowlist.map((t) => <IconChip key={t} icon={<Icon.tools size={12} />}>{t}</IconChip>) : <Chip tone="muted">all tools</Chip>}
              </div>
            </li>
          ))}
        </ul>
      )}

      <SectionHead title="Audit" />
      {executions.length > 0 && (
        <div className="mb-3 grid gap-3 lg:grid-cols-2">
          <section className="card p-4" aria-label="Calls by tool">
            <h3 className="mb-3 flex items-center gap-2 text-[15px] font-medium"><Icon.bolt size={16} /> Calls by tool</h3>
            <BarList label="Calls by tool" data={calls.map((c) => ({ ...c, display: String(c.value), hint: "calls in the last 40" }))} />
          </section>
          <section className="card p-4" aria-label="Median duration by tool">
            <h3 className="mb-3 flex items-center gap-2 text-[15px] font-medium"><Icon.clock size={16} /> Median duration (ms)</h3>
            <BarList label="Median duration by tool (ms)" data={durations.map((d) => ({ label: d.n, value: d.med, display: formatMs(d.med), color: "var(--color-accent2)" }))} />
          </section>
        </div>
      )}
      <div className="card">
        <ExecutionTable rows={executions.slice(0, VISIBLE)} />
      </div>
      {executions.length > VISIBLE && (
        <div className="mt-3">
          <Fold summary={<><Icon.clock size={16} /> <span className="font-medium">Older calls</span> <Chip tone="muted">{executions.length - VISIBLE}</Chip></>}>
            <ExecutionTable rows={executions.slice(VISIBLE)} />
          </Fold>
        </div>
      )}
    </>
  );
}
