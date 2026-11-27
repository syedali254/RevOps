import { useState, type FormEvent } from 'react';
import {
  Activity,
  Building2,
  ClipboardCheck,
  ExternalLink,
  LayoutDashboard,
  Lock,
  Plus,
  Search,
  ShieldCheck,
  Target,
} from 'lucide-react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';

import { useAsync } from '../hooks/useAsync';
import { api } from '../lib/api';
import { BrandMark, Button, Spinner } from './ui';

const NAV_GROUPS = [
  {
    label: 'Workspace',
    items: [
      { to: '/overview', label: 'Overview', end: true, icon: LayoutDashboard },
      { to: '/leads', label: 'Lead Explorer', end: false, icon: Building2 },
      { to: '/campaigns', label: 'Campaigns', end: false, icon: Target },
    ],
  },
  {
    label: 'Verification',
    items: [
      { to: '/review', label: 'Review Queue', end: false, icon: ClipboardCheck },
      { to: '/runs', label: 'Workflow runs', end: false, icon: Activity },
    ],
  },
  {
    label: 'Governance',
    items: [
      { to: '/compliance', label: 'Compliance & Audit', end: false, icon: ShieldCheck },
    ],
  },
];

function sectionTitle(pathname: string): string {
  if (pathname === '/overview') return 'Overview';
  if (pathname.startsWith('/campaigns') && pathname.includes('/companies/')) return 'Account Cockpit';
  if (pathname.startsWith('/campaigns') && pathname.includes('/companies')) return 'Lead Explorer';
  if (pathname.startsWith('/campaigns')) return 'Campaigns';
  if (pathname.startsWith('/caller')) return 'Account Cockpit';
  if (pathname.startsWith('/leads')) return 'Lead Explorer';
  if (pathname.startsWith('/review')) return 'Review Queue';
  if (pathname.startsWith('/runs') || pathname.startsWith('/discovery')) return 'Workflow runs';
  if (pathname.startsWith('/compliance')) return 'Compliance & Audit';
  return 'LeadEngine';
}

/** Persistent dry-run pill inside the workspace header — always visible, unobtrusive. */
export function DryRunBanner() {
  return (
    <div
      role="status"
      title="Backend enforces DRY_RUN=true. No email, SMS, LinkedIn, or web-form message can be sent."
      className="inline-flex items-center gap-1.5 rounded-full border border-warn/25 bg-warn-bg px-2.5 py-1 text-[11px] font-semibold tracking-wide text-warn"
    >
      <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span className="uppercase">Dry run — no messages sent</span>
    </div>
  );
}

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const [quickSearch, setQuickSearch] = useState('');
  const title = sectionTitle(location.pathname);

  const { data: health, loading: healthLoading, error: healthError } = useAsync(
    () => api.health(),
    [],
  );

  const liveConnectorCount = health
    ? Object.values(health.connectors || {}).filter((s) => s === 'configured').length
    : 0;
  const totalConnectorCount = health ? Object.keys(health.connectors || {}).length : 0;

  function handleQuickSearch(e: FormEvent) {
    e.preventDefault();
    const q = quickSearch.trim();
    navigate(q ? `/leads?q=${encodeURIComponent(q)}` : '/leads');
  }

  return (
    <div className="flex min-h-screen bg-canvas text-ink">
      {/* Crisp light sidebar — Hunter.io & Apollo.io aesthetic */}
      <aside className="flex w-60 shrink-0 flex-col border-r border-line bg-surface">
        <div className="flex h-14 items-center justify-between border-b border-line px-4">
          <Link to="/" className="flex items-center gap-2.5 text-ink no-underline">
            <BrandMark size={28} />
            <div className="flex flex-col leading-none">
              <span className="font-[family-name:var(--font-display)] text-[15px] font-bold tracking-tight text-ink">
                LeadEngine
              </span>
              <span className="mt-0.5 text-[10px] font-medium text-ink-subtle">
                Sales Intelligence
              </span>
            </div>
          </Link>
        </div>

        <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-4" aria-label="Primary">
          {NAV_GROUPS.map((group) => (
            <div key={group.label}>
              <p className="mb-1.5 px-2.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-subtle">
                {group.label}
              </p>
              <ul className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  return (
                    <li key={item.to}>
                      <NavLink
                        to={item.to}
                        end={item.end}
                        className={({ isActive }) =>
                          `flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors ${
                            isActive
                              ? 'bg-accent-50 text-accent-700 font-semibold'
                              : 'text-ink-muted hover:bg-surface-muted hover:text-ink'
                          }`
                        }
                      >
                        {({ isActive }) => (
                          <>
                            <Icon
                              className={`h-4 w-4 shrink-0 ${
                                isActive ? 'text-accent-600' : 'text-ink-subtle'
                              }`}
                              aria-hidden="true"
                            />
                            <span>{item.label}</span>
                          </>
                        )}
                      </NavLink>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>

        {/* Compact system status footer */}
        <div className="border-t border-line p-3">
          <div className="rounded-lg border border-line bg-surface-muted/80 p-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <span
                  className={`h-2 w-2 rounded-full ${
                    healthError ? 'bg-danger' : healthLoading ? 'bg-amber-500' : 'bg-ok'
                  }`}
                />
                <span className="text-[11px] font-semibold text-ink">
                  {healthError ? 'Backend offline' : healthLoading ? 'Connecting…' : 'Engine live'}
                </span>
              </div>
              {health ? (
                <span className="font-mono text-[10px] text-ink-subtle">v{health.version}</span>
              ) : null}
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-ink-subtle">
              {healthError
                ? 'Start FastAPI on port 8000'
                : health
                  ? `${liveConnectorCount}/${totalConnectorCount} source groups · ${
                      health.ai?.status === 'configured'
                        ? (health.ai.provider ?? 'Groq AI')
                        : 'Template AI'
                    }`
                  : 'Checking connectors…'}
            </p>
          </div>
          <Link
            to="/"
            className="mt-2 flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs font-medium text-ink-subtle transition-colors hover:bg-surface-muted hover:text-ink"
          >
            <span>Product home</span>
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      </aside>

      {/* Main Workspace Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center justify-between gap-4 border-b border-line bg-surface/95 px-6 backdrop-blur-sm">
          <div className="flex min-w-0 flex-1 items-center gap-5">
            <span className="shrink-0 text-sm font-semibold text-ink">{title}</span>
            <form onSubmit={handleQuickSearch} className="hidden max-w-sm flex-1 sm:block">
              <div className="relative flex items-center">
                <Search
                  className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-ink-subtle"
                  aria-hidden="true"
                />
                <input
                  type="text"
                  value={quickSearch}
                  onChange={(e) => setQuickSearch(e.target.value)}
                  placeholder="Search accounts, domains, or stacks…"
                  aria-label="Quick search leads"
                  className="h-8 w-full rounded-lg border border-line bg-surface-muted/80 pl-8 pr-3 text-xs text-ink placeholder:text-ink-subtle transition-colors focus:border-accent-600 focus:bg-surface focus:outline-none focus:ring-2 focus:ring-accent-600/15"
                />
              </div>
            </form>
          </div>

          <div className="flex shrink-0 items-center gap-3">
            <DryRunBanner />
            {healthLoading ? (
              <span className="hidden items-center gap-1.5 text-xs text-ink-subtle md:inline-flex">
                <Spinner />
                Checking
              </span>
            ) : healthError ? (
              <span
                title={healthError}
                className="hidden items-center gap-1.5 text-xs font-medium text-danger md:inline-flex"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-danger" aria-hidden="true" />
                Offline
              </span>
            ) : null}
            <Link to="/campaigns">
              <Button variant="primary" size="sm">
                <Plus className="h-3.5 w-3.5" />
                New campaign
              </Button>
            </Link>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] min-w-0 flex-1 px-6 py-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
