import Link from "next/link";
import { Chip, ErrorNotice, KpiRow, PageHeader, SectionHead, StatusText, type Tone } from "@/components/ui/primitives";
import { formatDateTime, formatMs } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Tools" };

interface Tool { tool_id: string; name: string; description: string; kind: string; side_effect: boolean; requires_approval: boolean; timeout_ms: number; enabled: boolean }
interface Server { server_id: string; name: string; transport: string; command: string[]; url: string | null; tool_allowlist: string[]; enabled: boolean; healthy: boolean | null; last_checked_at: string | null }
interface Execution { tool_execution_id: string; tool_name: string; session_id: string | null; status: string; approval_status: string; result_summary: string | null; error: { code?: string } | null; duration_ms: number | null; created_at: string }
const TONE: Record<string, Tone> = { completed: "ok", failed: "danger", rejected: "danger", denied: "warn", running: "teal", requested: "muted", approved: "teal" };

export default async function ToolsPage() {
  const ws = workspace();
  const result = await load(async () => ({
    registry: await api<{ tools: Tool[]; mcp_servers: Server[] }>("/v1/tools", { query: { project_id: ws.projectId } }),
    executions: await api<Execution[]>("/v1/tool-executions", { query: { project_id: ws.projectId, limit: 40 } }),
  }));
  if (result.error) return (<><PageHeader title="Tools" subtitle="Tool gateway." /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const { registry, executions } = result.data;
  const refused = executions.filter((e) => ["rejected", "denied"].includes(e.status)).length;
  return (
    <>
      <PageHeader title="Tools" subtitle="The tool gateway: every tool call is validated, authorised, time-limited and audited here. Models never call a tool directly." />
      <KpiRow items={[
        { value: String(registry.tools.filter((t) => t.enabled).length), label: "Tools enabled", note: `${registry.tools.length} registered` },
        { value: String(registry.tools.filter((t) => t.requires_approval).length), label: "Need human approval", note: "consequential", noteTone: "warn" },
        { value: String(registry.mcp_servers.length), label: "MCP servers", note: registry.mcp_servers.some((s) => s.healthy === false) ? "one unhealthy" : registry.mcp_servers.length ? "connected" : undefined, noteTone: registry.mcp_servers.some((s) => s.healthy === false) ? "danger" : "ok" },
        { value: String(executions.length), label: "Recent executions", note: refused ? `${refused} refused or declined` : undefined, noteTone: "warn" },
      ]} />

      <SectionHead title="Registered tools" />
      <div className="card overflow-x-auto">
        <table className="w-full min-w-[680px] border-collapse">
          <thead><tr>{["Tool", "What it does", "Source", "Policy", "Timeout"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
          <tbody>
            {registry.tools.map((t) => (
              <tr key={t.tool_id} className={t.enabled ? "" : "opacity-50"}>
                <td className="table-cell mono whitespace-nowrap">{t.name}</td>
                <td className="table-cell">{t.description}</td>
                <td className="table-cell">{t.kind === "mcp" ? <Chip tone="teal">MCP</Chip> : <Chip tone="muted">built-in</Chip>}</td>
                <td className="table-cell">{t.requires_approval ? <Chip tone="warn">approval required</Chip> : t.side_effect ? <Chip tone="warn">side effect</Chip> : <Chip tone="muted">read only</Chip>}</td>
                <td className="table-cell tabular-nums">{formatMs(t.timeout_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <SectionHead title="MCP servers" />
      {registry.mcp_servers.length === 0 ? (
        <div className="card p-5 text-sm text-muted">No MCP servers are configured for this project.</div>
      ) : (
        <ul className="grid gap-3 md:grid-cols-2">
          {registry.mcp_servers.map((s) => (
            <li key={s.server_id} className="card p-4">
              <div className="flex items-center justify-between gap-3">
                <h3 className="text-[15px] font-medium">{s.name}</h3>
                <span className="flex items-center gap-2 text-[13px]"><span className="dot" data-tone={s.healthy ? "ok" : s.healthy === false ? "danger" : "muted"} />{s.healthy ? "Connected" : s.healthy === false ? "Unreachable" : "Not checked"}</span>
              </div>
              <p className="mono mt-2 break-all text-muted">{s.transport === "stdio" ? s.command.join(" ") : s.url}</p>
              <p className="mt-2 text-[13px]">Allowlisted tools: {s.tool_allowlist.length ? s.tool_allowlist.map((t) => <span key={t} className="chip mono mr-1">{t}</span>) : "all discovered"}</p>
              <p className="mt-2 text-[12px] text-muted">Runs locally over {s.transport}. Last checked {formatDateTime(s.last_checked_at)}.</p>
            </li>
          ))}
        </ul>
      )}

      <SectionHead title="Audit: recent executions" />
      <div className="card overflow-x-auto">
        <table className="w-full min-w-[720px] border-collapse">
          <thead><tr>{["Time", "Tool", "Outcome", "Approval", "Result", "Duration"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
          <tbody>
            {executions.length === 0 && (<tr><td colSpan={6} className="table-cell py-10 text-center text-muted">No tool has run yet.</td></tr>)}
            {executions.map((e) => (
              <tr key={e.tool_execution_id}>
                <td className="table-cell whitespace-nowrap">{e.session_id ? <Link className="hover:underline" href={`/console/sessions/${e.session_id}`}>{formatDateTime(e.created_at)}</Link> : formatDateTime(e.created_at)}</td>
                <td className="table-cell mono whitespace-nowrap">{e.tool_name}</td>
                <td className="table-cell"><StatusText tone={TONE[e.status] ?? "muted"}>{e.status}</StatusText></td>
                <td className="table-cell text-muted">{e.approval_status.replaceAll("_", " ")}</td>
                <td className="table-cell max-w-[320px] truncate text-muted">{e.result_summary ?? e.error?.code ?? "–"}</td>
                <td className="table-cell tabular-nums">{formatMs(e.duration_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
