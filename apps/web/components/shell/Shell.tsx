"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useSessionState } from "@duplexai/react";
import { Icon, Logo } from "../ui/icons";
import { ThemeToggle } from "./ThemeToggle";

const NAV: { href: string; label: string; icon: keyof typeof Icon; match?: (path: string) => boolean; group?: string }[] = [
  { href: "/", label: "Workspace", icon: "dashboard", match: (p) => p === "/" },
  { href: "/conversation", label: "Conversation", icon: "chat" },
  { href: "/reports", label: "Reports", icon: "reports" },
  { href: "/listener", label: "Listener", icon: "ear" },
  { href: "/console/sessions", label: "Sessions", icon: "sessions", group: "Console" },
  { href: "/console/tasks", label: "Tasks", icon: "tasks" },
  { href: "/console/agents", label: "Agents", icon: "agent" },
  { href: "/console/models", label: "Models", icon: "cpu" },
  { href: "/console/tools", label: "Tools", icon: "tools" },
  { href: "/console/evaluations", label: "Evaluations", icon: "flask" },
];

function NavList({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Main" className={`mt-4 flex flex-col gap-2 ${collapsed ? "pl-3.5" : "pl-7"}`}>
      {NAV.map((item) => {
        const active = item.match ? item.match(pathname) : pathname.startsWith(item.href);
        const I = Icon[item.icon];
        return (
          <div key={item.href}>
            {item.group && !collapsed && <div className="mb-2 mt-3 px-3 text-[11px] uppercase tracking-[0.12em] text-muted/70">{item.group}</div>}
            {item.group && collapsed && <div className="my-3 mr-3.5 h-px bg-stroke" />}
            <Link href={item.href} className="nav-item" aria-current={active ? "page" : undefined} title={collapsed ? item.label : undefined} onClick={onNavigate}
              style={collapsed ? { paddingInline: 11, marginRight: 14, justifyContent: "center" } : undefined}>
              <I size={17} />
              {!collapsed && <span>{item.label}</span>}
            </Link>
          </div>
        );
      })}
    </nav>
  );
}

function Brand({ collapsed }: { collapsed: boolean }) {
  return (
    <Link href="/" className={`flex h-[var(--topbar-h)] items-center gap-2.5 ${collapsed ? "pl-6" : "pl-7"}`} aria-label="DuplexAI workspace">
      <Logo />
      {!collapsed && <span className="font-[family-name:var(--font-display)] text-[19px] font-bold tracking-tight">DUPLEX<span className="text-accent">AI</span></span>}
    </Link>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const pathname = usePathname();
  const sessionId = useSessionState((s) => s.sessionId);
  const status = useSessionState((s) => s.status);
  const errors = useSessionState((s) => s.errors.length);

  useEffect(() => {
    try { setCollapsed(window.localStorage.getItem("duplex.sidebar") === "collapsed"); } catch { /* storage unavailable */ }
  }, []);
  useEffect(() => setDrawer(false), [pathname]);
  const drawerRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!drawer) return;
    drawerRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setDrawer(false); return; }
      if (event.key !== "Tab") return;
      // Keep focus inside the drawer while it is open: the page behind it is inert to a pointer, so it must be to the keyboard too.
      const items = Array.from(drawerRef.current?.querySelectorAll<HTMLElement>("button, [href]") ?? []);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1], active = document.activeElement;
      if (event.shiftKey && (active === first || active === drawerRef.current)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && active === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawer]);
  const toggle = () => {
    setCollapsed((value) => {
      try { window.localStorage.setItem("duplex.sidebar", value ? "open" : "collapsed"); } catch { /* ignore */ }
      return !value;
    });
  };
  const width = collapsed ? "76px" : "var(--sidebar-w)";

  return (
    <div className="min-h-dvh lg:grid" style={{ gridTemplateColumns: `${width} minmax(0, 1fr)` }}>
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[70] focus:rounded-lg focus:bg-ink focus:px-3 focus:py-2 focus:text-ground">Skip to content</a>

      <aside className="sidebar sticky top-0 hidden h-dvh flex-col overflow-y-auto lg:flex">
        <Brand collapsed={collapsed} />
        <NavList collapsed={collapsed} />
      </aside>

      {drawer && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-scrim" onClick={() => setDrawer(false)} aria-hidden="true" />
          <aside ref={drawerRef} tabIndex={-1} role="dialog" aria-modal="true" aria-label="Navigation" className="sidebar relative h-full w-[280px] overflow-y-auto outline-none">
            <button type="button" className="icon-btn is-top absolute right-3 top-3.5" aria-label="Close navigation" onClick={() => setDrawer(false)}><Icon.close size={16} /></button>
            <Brand collapsed={false} />
            <NavList collapsed={false} onNavigate={() => setDrawer(false)} />
          </aside>
        </div>
      )}

      <div className="grid-bg flex min-h-dvh min-w-0 flex-col">
        <div className="sticky top-0 z-30 flex h-[var(--topbar-h)] items-center justify-between gap-3 border-b border-stroke bg-ground/85 px-4 backdrop-blur-md sm:px-7">
          <div className="flex items-center gap-2">
            <button type="button" className="icon-btn is-top lg:hidden" aria-label="Open navigation" aria-expanded={drawer} onClick={() => setDrawer(true)}><Icon.dashboard /></button>
            <button type="button" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}
              className="-ml-11 hidden h-8 w-8 place-items-center rounded-lg border border-stroke bg-ground text-ink/80 hover:bg-surface-2 hover:text-ink lg:grid">
              {collapsed ? <Icon.chevronRight size={16} /> : <Icon.chevronLeft size={16} />}
            </button>
            <span className="font-[family-name:var(--font-display)] text-[17px] font-bold lg:hidden">DUPLEX<span className="text-accent">AI</span></span>
          </div>
          <div className="flex items-center gap-2.5">
            <ThemeToggle />
            <Link href={sessionId ? `/console/sessions/${sessionId}` : "/console/sessions"} className="icon-btn is-top relative" aria-label={errors ? `Session events, ${errors} problems reported` : "Session events"} title="Session events">
              <Icon.bell />
              {status === "connected" && <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full" style={{ background: errors ? "var(--color-danger)" : "var(--color-ok)" }} />}
            </Link>
            <Link href="/console/agents" className="icon-btn is-top" aria-label="Agent configuration" title="Signed in as analyst"><Icon.user /></Link>
          </div>
        </div>
        <main id="main" className="min-w-0 flex-1 px-4 pb-16 pt-7 sm:px-7">{children}</main>
      </div>
    </div>
  );
}

/**
 * Two-column page: content plus the persistent right rail (stacks below 1280px).
 * `header` spans both columns, so the rail starts level with the first content block.
 */
export function WithRail({ children, rail, header }: { children: ReactNode; rail: ReactNode; header?: ReactNode }) {
  return (
    <>
    {header}
    <div className="grid grid-cols-[minmax(0,1fr)] gap-7 xl:grid-cols-[minmax(0,1fr)_var(--rail-w)]">
      <div className="min-w-0">{children}</div>
      <aside aria-label="Voice assistant" className="space-y-5 xl:sticky xl:top-[calc(var(--topbar-h)+28px)] xl:max-h-[calc(100dvh-var(--topbar-h)-44px)] xl:self-start xl:overflow-y-auto xl:pr-1">
        {rail}
      </aside>
    </div>
    </>
  );
}
