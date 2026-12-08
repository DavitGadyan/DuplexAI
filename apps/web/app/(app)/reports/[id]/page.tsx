import Link from "next/link";
import { notFound } from "next/navigation";
import { Icon } from "@/components/ui/icons";
import { ErrorNotice, PageHeader } from "@/components/ui/primitives";
import { Markdown } from "@/components/voice/VoiceRoot";
import { api, load, workspace } from "@/lib/server/api";

export const dynamic = "force-dynamic";

export default async function ReportPage({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ section?: string }> }) {
  const { id } = await params;
  const { section } = await searchParams;
  const result = await load(() => api<{ source_id: string; title: string; content: string }>(`/v1/demo/reports/${encodeURIComponent(id)}`, { query: { project_id: workspace().projectId } }));
  if (result.error?.status === 404) notFound();
  if (result.error) return <ErrorNotice code={result.error.code} message={result.error.message} hint={result.error.hint} />;
  const doc = result.data;
  const sections = doc.content.split("\n").filter((line) => line.startsWith("## ")).map((line) => line.slice(3).trim());
  return (
    <>
      <Link href="/reports" className="mb-4 inline-flex items-center gap-1 text-sm text-muted hover:text-ink"><Icon.chevronLeft size={14} /> All reports</Link>
      <PageHeader title={doc.title.replace(/^Halden Systems /, "")} icon={<Icon.reports size={20} />} subtitle={`${sections.length} sections · demo data`} />
      <div className="grid gap-6 xl:grid-cols-[220px_minmax(0,68ch)]">
        <nav aria-label="Sections" className="card h-fit p-3 xl:sticky xl:top-[calc(var(--topbar-h)+28px)]">
          <p className="flex items-center gap-1.5 px-2 pb-1 text-[13px] text-muted"><Icon.layers size={13} /> Sections</p>
          <ul>
            {sections.map((s) => (
              <li key={s}>
                <Link href={`/reports/${doc.source_id}?section=${encodeURIComponent(s)}#${encodeURIComponent(s)}`} aria-current={section === s ? "true" : undefined}
                  className={`block rounded-lg px-2 py-1.5 text-sm hover:bg-tint/5 ${section === s ? "text-accent2" : "text-ink/85"}`}>{s}</Link>
              </li>
            ))}
          </ul>
        </nav>
        <article className="card p-6"><Markdown content={doc.content} highlight={section} /></article>
      </div>
    </>
  );
}
