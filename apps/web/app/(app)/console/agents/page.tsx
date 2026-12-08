import { Icon } from "@/components/ui/icons";
import { Chip, ErrorNotice, PageHeader, SectionHead } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Agents" };

interface Agent {
  agent_id: string; name: string; version: number; updated_at: string;
  config: { persona?: string; default_mode?: string; fallback_mode?: string | null; pages?: Record<string, string>; allowed_tools?: string[]; background_agent?: { type?: string; endpoint?: string }; language?: string; features?: Record<string, boolean> };
}
interface Action { name: string; description: string; kind: string; requires_confirmation: boolean; allowed_roles: string[] }

export default async function AgentsPage() {
  const ws = workspace();
  const result = await load(async () => ({
    agents: await api<Agent[]>("/v1/agents", { query: { project_id: ws.projectId } }),
    actions: await api<Action[]>("/v1/actions", { query: { project_id: ws.projectId } }),
  }));
  if (result.error) return (<><PageHeader title="Agents" subtitle="Agent configuration." /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const { agents, actions } = result.data;
  return (
    <>
      <PageHeader title="Agents" subtitle="Versioned configuration: persona, modes, the tools a task may use and the pages the agent may open." />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3 2xl:grid-cols-2">
        {agents.map((agent) => (
          <article key={agent.agent_id} className="card min-w-0 p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex items-center gap-2.5"><span className="text-accent"><Icon.agent size={22} /></span><h2 className="text-lg font-medium">{agent.name}</h2></div>
              <div className="flex gap-2">
                <Chip>version {agent.version}</Chip>
                {agent.agent_id === ws.agentId && <Chip tone="ok">used by this app</Chip>}
              </div>
            </div>
            <p className="mt-3 text-sm text-ink/85">{agent.config.persona ?? "No persona set."}</p>
            <dl className="mt-4 grid grid-cols-[104px_minmax(0,1fr)] gap-x-3 gap-y-2.5 text-sm sm:grid-cols-[150px_minmax(0,1fr)] sm:gap-x-4">
              <dt className="text-muted">Default mode</dt><dd>{agent.config.default_mode ?? "hybrid"}</dd>
              <dt className="text-muted">Fallback mode</dt><dd>{agent.config.fallback_mode ?? "none (fails with a clear error)"}</dd>
              <dt className="text-muted">Background agent</dt><dd>{agent.config.background_agent?.type === "http" ? `HTTP · ${agent.config.background_agent.endpoint}` : "Built-in LangGraph agent"}</dd>
              <dt className="text-muted">Allowed tools</dt>
              <dd className="flex flex-wrap gap-1.5">{(agent.config.allowed_tools ?? []).map((t) => (<span key={t} className="chip mono !h-auto min-h-6 max-w-full !whitespace-normal break-all py-1">{t}</span>))}{!agent.config.allowed_tools?.length && "none"}</dd>
              <dt className="text-muted">Pages it may open</dt>
              <dd className="flex flex-wrap gap-1.5">{Object.entries(agent.config.pages ?? {}).map(([k, v]) => (<span key={k} className="chip mono !h-auto min-h-6 max-w-full !whitespace-normal break-all py-1">{k} → {v}</span>))}</dd>
              <dt className="text-muted">Last change</dt><dd>{formatDateTime(agent.updated_at)}</dd>
            </dl>
            <p className="mono mt-4 break-all text-muted">{agent.agent_id} · change with PATCH /v1/agents/&#123;id&#125;; each change creates a new version</p>
          </article>
        ))}
      </div>

      <SectionHead title="Action schema" />
      <p className="mb-3 max-w-[75ch] text-sm text-muted">Everything an agent may ask this application to do. A payload that does not match the schema is rejected on the server and never reaches the browser. Consequential actions wait for the user.</p>
      <div className="card overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse">
          <thead><tr>{["Action", "What it does", "Kind", "Confirmation", "Roles"].map((h) => (<th key={h} scope="col" className="table-head">{h}</th>))}</tr></thead>
          <tbody>
            {actions.map((a) => (
              <tr key={a.name}>
                <td className="table-cell mono whitespace-nowrap">{a.name}</td>
                <td className="table-cell">{a.description}</td>
                <td className="table-cell">{a.kind === "side_effect" ? <Chip tone="warn">side effect</Chip> : <Chip tone="muted">presentation</Chip>}</td>
                <td className="table-cell">{a.requires_confirmation ? "required" : "–"}</td>
                <td className="table-cell text-muted">{a.allowed_roles.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
