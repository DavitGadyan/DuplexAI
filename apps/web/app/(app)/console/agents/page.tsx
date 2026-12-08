import { Icon } from "@/components/ui/icons";
import { Chip, Clamp, ErrorNotice, IconChip, PageHeader, SectionHead } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/format";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Agents" };

interface Agent {
  agent_id: string; name: string; version: number; updated_at: string;
  config: { persona?: string; default_mode?: string; fallback_mode?: string | null; pages?: Record<string, string>; allowed_tools?: string[]; background_agent?: { type?: string; endpoint?: string }; language?: string; features?: Record<string, boolean> };
}
interface Action { name: string; description: string; kind: string; requires_confirmation: boolean; allowed_roles: string[] }

const TOOL_ICON: Record<string, typeof Icon.tools> = { reports: Icon.reports, analytics: Icon.gauge, calendar: Icon.calendar, mcp: Icon.link };
const PAGE_ICON: Record<string, typeof Icon.tools> = { dashboard: Icon.dashboard, reports: Icon.reports, listener: Icon.ear, console: Icon.sessions };
const ACTION_ICON: Record<string, typeof Icon.tools> = {
  "notification.show": Icon.bell, "ui.highlight": Icon.eye, "ui.navigate": Icon.route, "ui.open_modal": Icon.layers, "ui.populate_form": Icon.tasks,
  "ui.request_confirmation": Icon.shield, "ui.show_card": Icon.reports, "ui.update_component": Icon.refresh, "workflow.start": Icon.play, "workflow.cancel": Icon.stop,
};

function Row({ icon, label, children }: { icon: React.ReactNode; label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="flex w-[92px] flex-none items-center gap-1.5 text-[13px] text-muted"><span className="text-accent">{icon}</span>{label}</span>
      <div className="flex min-w-0 flex-1 flex-wrap gap-1.5">{children}</div>
    </div>
  );
}

export default async function AgentsPage() {
  const ws = workspace();
  const result = await load(async () => ({
    agents: await api<Agent[]>("/v1/agents", { query: { project_id: ws.projectId } }),
    actions: await api<Action[]>("/v1/actions", { query: { project_id: ws.projectId } }),
  }));
  if (result.error) return (<><PageHeader title="Agents" icon={<Icon.agent size={22} />} /><ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} /></>);
  const { agents, actions } = result.data;
  const groups = [
    { kind: "presentation", title: "Presentation", icon: <Icon.eye size={15} />, items: actions.filter((a) => a.kind !== "side_effect") },
    { kind: "side_effect", title: "Side effect", icon: <Icon.bolt size={15} />, items: actions.filter((a) => a.kind === "side_effect") },
  ].filter((g) => g.items.length);
  return (
    <>
      <PageHeader title="Agents" subtitle="Versioned agent configuration" icon={<Icon.agent size={22} />} />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3 2xl:grid-cols-2">
        {agents.map((agent) => {
          const bg = agent.config.background_agent;
          return (
            <article key={agent.agent_id} className="card min-w-0 p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-center gap-2.5"><span className="text-accent"><Icon.agent size={22} /></span><h2 className="text-lg font-medium">{agent.name}</h2></div>
                <div className="flex gap-2">
                  <IconChip icon={<Icon.layers size={12} />} title={`Last change ${formatDateTime(agent.updated_at)}`}>v{agent.version}</IconChip>
                  {agent.agent_id === ws.agentId && <IconChip tone="ok" icon={<Icon.checkCircle size={12} />}>in use</IconChip>}
                </div>
              </div>
              {agent.config.persona && (
                <div className="mt-3 flex gap-2 text-sm text-ink/85">
                  <Icon.quote size={14} className="mt-0.5 flex-none text-muted" />
                  <Clamp lines={2}>{agent.config.persona}</Clamp>
                </div>
              )}
              <div className="mt-4 space-y-2.5">
                <Row icon={<Icon.route size={14} />} label="Modes">
                  <IconChip icon={<Icon.brain size={12} />} title="Default mode">{agent.config.default_mode ?? "hybrid"}</IconChip>
                  <IconChip tone="muted" icon={<Icon.refresh size={12} />} title="Fallback mode">{agent.config.fallback_mode ?? "no fallback"}</IconChip>
                  <IconChip tone="teal" icon={<Icon.brain size={12} />} title={bg?.type === "http" ? `HTTP background agent: ${bg.endpoint}` : "Built-in LangGraph background agent"}>
                    {bg?.type === "http" ? "HTTP agent" : "LangGraph"}
                  </IconChip>
                </Row>
                <Row icon={<Icon.tools size={14} />} label="Tools">
                  {(agent.config.allowed_tools ?? []).map((t) => {
                    const I = TOOL_ICON[t.split(".")[0]] ?? Icon.tools;
                    return <IconChip key={t} icon={<I size={12} />} title={t}><span className="mono">{t.split(".").slice(1).join(".") || t}</span></IconChip>;
                  })}
                  {!agent.config.allowed_tools?.length && <span className="text-sm text-muted">none</span>}
                </Row>
                <Row icon={<Icon.dashboard size={14} />} label="Pages">
                  {Object.entries(agent.config.pages ?? {}).map(([k, v]) => {
                    const I = PAGE_ICON[k] ?? Icon.link;
                    return <IconChip key={k} icon={<I size={12} />} title={`${k} → ${v}`}>{k}</IconChip>;
                  })}
                </Row>
              </div>
              <p className="mono mt-4 truncate text-muted" title={`${agent.agent_id} · PATCH /v1/agents/{id} creates a new version`}>
                {agent.agent_id.slice(-10)} · PATCH /v1/agents/&#123;id&#125;
              </p>
            </article>
          );
        })}
      </div>

      <SectionHead title="Actions">
        <span className="flex items-center gap-1.5 text-[13px] text-muted"><Icon.shield size={14} /> schema-checked on the server</span>
      </SectionHead>
      <div className="grid gap-3 lg:grid-cols-2">
        {groups.map((g) => (
          <section key={g.kind} className="card p-4" aria-label={g.title}>
            <h3 className="mb-3 flex items-center gap-2 text-sm font-medium"><span className="text-accent">{g.icon}</span>{g.title}<Chip tone="muted">{g.items.length}</Chip></h3>
            <ul className="grid gap-2 sm:grid-cols-2">
              {g.items.map((a) => {
                const I = ACTION_ICON[a.name] ?? Icon.bolt;
                return (
                  <li key={a.name} className="flex min-w-0 items-center gap-2 rounded-lg border border-stroke px-2.5 py-2" title={`${a.description} Roles: ${a.allowed_roles.join(", ")}.`}>
                    <span className="flex-none text-accent"><I size={15} /></span>
                    <span className="mono min-w-0 flex-1 truncate">{a.name}</span>
                    {a.requires_confirmation && <IconChip tone="warn" icon={<Icon.lock size={11} />}>approval</IconChip>}
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </>
  );
}
