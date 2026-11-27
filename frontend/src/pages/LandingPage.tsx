import { useState, type FormEvent } from 'react';
import {
  ArrowRight,
  Briefcase,
  CheckCircle2,
  Clock,
  Database,
  FileCheck2,
  Globe,
  Layers,
  Lock,
  Play,
  Search,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';

import { BrandMark, Button, CompanyAvatar, ScoreBar, Spinner, StatusPill } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { api } from '../lib/api';

const DATA_SOURCES = [
  'YC Open Dataset',
  'Ashby ATS',
  'Greenhouse',
  'Lever',
  'Workable',
  'SmartRecruiters',
  'DNS / RDAP',
  'GLEIF LEI',
  'SEC EDGAR',
  'Google News RSS',
  'Wikidata SPARQL',
];

const CAPABILITIES = [
  {
    icon: Globe,
    title: 'Multi-source discovery & hygiene',
    description:
      'Pulls real B2B accounts from public startup directories, job feeds, and web search while automatically stripping 150+ listicle and aggregator domains.',
  },
  {
    icon: Briefcase,
    title: '5-ATS hiring & DNS tech fingerprinting',
    description:
      'Queries Greenhouse, Lever, Ashby, Workable, and SmartRecruiters alongside local DNS/MX/DMARC and RDAP lookups to surface real buying triggers.',
  },
  {
    icon: CheckCircle2,
    title: 'Two-source fact verification',
    description:
      'Tracks every retrieved fact with its source URL and timestamp. Facts require two independent sources to mark verified; conflicts route to human review.',
  },
  {
    icon: Sparkles,
    title: 'Grounded AI dossiers & drafts',
    description:
      'Generates executive briefs and 4-channel drafts (email, LinkedIn, phone script, web form) anchored to real database Source IDs — never invented claims.',
  },
  {
    icon: Clock,
    title: 'Caller cockpit & prospect clock',
    description:
      'Gives reps the live local time at the prospect’s HQ, score breakdown, tech stack, open roles, editable drafts, and 1-click call outcome logging.',
  },
  {
    icon: ShieldCheck,
    title: 'Global DNC & dry-run safety gate',
    description:
      'Enforces suppression checks, GDPR/CCPA jurisdiction tagging, and a hard backend dry-run lock so zero messages are ever sent accidentally.',
  },
];

const WORKFLOW_STEPS = [
  {
    step: '01',
    title: 'Pick an ICP or preset',
    body: 'Choose from 5 ready-made B2B industry presets or configure custom countries, sectors, headcount, and value proposition.',
  },
  {
    step: '02',
    title: 'Discover & deduplicate',
    body: 'Candidates are normalized by root domain, stripped of aggregators, and checked against your global suppression list.',
  },
  {
    step: '03',
    title: 'Enrich, verify & score',
    body: 'Website crawl, DNS/RDAP, 5-ATS job boards, news, and registries populate a fact ledger with separate fit, confidence, and safety scores.',
  },
  {
    step: '04',
    title: 'Approve & brief callers',
    body: 'Review cited multi-channel drafts, resolve any conflicting facts, log call outcomes, or queue verified records to your CRM outbox.',
  },
];

export function LandingPage() {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [launchingPreset, setLaunchingPreset] = useState<string | null>(null);
  const [launchError, setLaunchError] = useState<string | null>(null);

  const { data: overview } = useAsync(() => api.overview(), []);
  const { data: presets } = useAsync(() => api.listPresets(), []);
  const { data: companies, loading: companiesLoading } = useAsync(
    () => api.listAllCompanies(),
    [],
  );

  function handleSearch(e: FormEvent) {
    e.preventDefault();
    const q = query.trim();
    navigate(q ? `/leads?q=${encodeURIComponent(q)}` : '/leads');
  }

  async function handleQuickPreset(presetId: string) {
    const preset = (presets ?? []).find((p) => p.id === presetId);
    if (!preset) return;
    setLaunchingPreset(presetId);
    setLaunchError(null);
    try {
      const created = await api.createCampaign({
        name: preset.campaign_name,
        settings: preset.settings,
      });
      const launched = await api.launchCampaignPipeline(created.id, 8, true);
      navigate(`/campaigns/${created.id}/companies?runId=${launched.id}`);
    } catch (err) {
      setLaunchError(err instanceof Error ? err.message : 'Unable to launch preset pipeline.');
      setLaunchingPreset(null);
    }
  }

  const liveAccounts = overview?.counts.companies ?? 0;
  const activeSources = overview
    ? overview.sources.filter((s) => s.status === 'configured').length
    : 0;
  const totalSources = overview?.sources.length ?? 5;

  return (
    <div className="min-h-screen bg-surface text-ink">
      {/* Top sticky glass navbar — Hunter.io / Apollo.io clarity */}
      <header className="sticky top-0 z-40 border-b border-line bg-surface/90 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-6">
          <Link to="/" className="flex items-center gap-2.5 text-ink no-underline">
            <BrandMark size={30} />
            <span className="font-[family-name:var(--font-display)] text-[17px] font-bold tracking-tight">
              LeadEngine
            </span>
          </Link>

          <nav className="hidden items-center gap-7 text-sm font-medium text-ink-muted md:flex" aria-label="Marketing">
            <a href="#platform" className="transition-colors hover:text-ink">
              Platform
            </a>
            <a href="#sources" className="transition-colors hover:text-ink">
              Data sources
            </a>
            <a href="#how-it-works" className="transition-colors hover:text-ink">
              How it works
            </a>
            <a href="#safety" className="transition-colors hover:text-ink">
              Compliance
            </a>
          </nav>

          <div className="flex items-center gap-2.5">
            <span
              role="status"
              className="hidden items-center gap-1.5 rounded-full border border-warn/25 bg-warn-bg px-2.5 py-1 text-[11px] font-semibold text-warn sm:inline-flex"
            >
              <Lock className="h-3 w-3" aria-hidden="true" />
              Dry run — no messages sent
            </span>
            <Link to="/overview">
              <Button variant="ghost" size="sm">
                Dashboard
              </Button>
            </Link>
            <Link to="/leads">
              <Button variant="primary" size="sm">
                Open Workspace
                <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </Link>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <section className="border-b border-line bg-gradient-to-b from-surface to-canvas/70 pb-16 pt-14 md:pt-20">
        <div className="mx-auto max-w-6xl px-6">
          <div className="mx-auto max-w-3xl text-center">
            <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-accent-200 bg-accent-50 px-3 py-1 text-xs font-semibold text-accent-700">
              <Database className="h-3.5 w-3.5" aria-hidden="true" />
              Real-time B2B account intelligence · Zero paid data APIs
            </div>

            <h1 className="text-3xl font-extrabold tracking-tight text-ink sm:text-5xl sm:leading-[1.12]">
              Find verified B2B accounts, live buying signals, and call-ready briefs.
            </h1>

            <p className="mx-auto mt-5 max-w-2xl text-base leading-relaxed text-ink-muted sm:text-[17px]">
              Discover real companies from open datasets and public job boards, inspect live DNS
              stacks and 5-ATS hiring signals, verify facts across multiple sources, and draft
              cited multi-channel outreach — all behind a strict dry-run safety gate.
            </p>

            {/* Hunter-style interactive search bar */}
            <form
              onSubmit={handleSearch}
              className="mx-auto mt-8 flex max-w-xl flex-col gap-2 rounded-xl border border-line-strong bg-surface p-2 shadow-sm sm:flex-row sm:items-center"
            >
              <div className="relative flex flex-1 items-center">
                <Search
                  className="pointer-events-none absolute left-3 h-4 w-4 text-ink-subtle"
                  aria-hidden="true"
                />
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search discovered accounts, domains, or tech stack (e.g. infisical.com)…"
                  aria-label="Search accounts or domains"
                  className="h-10 w-full rounded-lg bg-transparent pl-9 pr-3 text-sm text-ink placeholder:text-ink-subtle focus:outline-none"
                />
              </div>
              <Button type="submit" variant="primary" size="md" className="h-10 shrink-0 px-5">
                Search leads
                <ArrowRight className="h-4 w-4" />
              </Button>
            </form>

            {/* 1-click industry preset launcher pills */}
            <div className="mt-5">
              <p className="text-xs font-medium text-ink-subtle">
                Or launch a live end-to-end campaign in one click:
              </p>
              <div className="mt-2.5 flex flex-wrap items-center justify-center gap-2">
                {(presets ?? []).map((preset) => {
                  const busy = launchingPreset === preset.id;
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      disabled={launchingPreset !== null}
                      onClick={() => void handleQuickPreset(preset.id)}
                      className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-muted shadow-xs transition-all hover:border-accent-300 hover:bg-accent-50 hover:text-accent-700 disabled:opacity-50 cursor-pointer"
                    >
                      {busy ? <Spinner className="h-3 w-3" /> : <Play className="h-3 w-3 text-accent-600" />}
                      {preset.label}
                    </button>
                  );
                })}
              </div>
              {launchError ? (
                <p className="mt-2 text-xs font-medium text-danger" role="alert">
                  {launchError}
                </p>
              ) : null}
            </div>
          </div>

          {/* Live Workspace Preview Window (100% real data from backend) */}
          <div className="mt-14 overflow-hidden rounded-2xl border border-line bg-surface shadow-md">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-surface-muted/80 px-5 py-3">
              <div className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-slate-300" aria-hidden="true" />
                <span className="h-2.5 w-2.5 rounded-full bg-slate-300" aria-hidden="true" />
                <span className="h-2.5 w-2.5 rounded-full bg-slate-300" aria-hidden="true" />
                <span className="ml-2 font-mono text-xs text-ink-subtle">
                  LeadEngine · Live Workspace Preview
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-4 text-xs text-ink-muted">
                <span>
                  <strong className="font-semibold text-ink">{liveAccounts}</strong> accounts in workspace
                </span>
                <span className="text-line-strong">·</span>
                <span>
                  <strong className="font-semibold text-ink">
                    {activeSources}/{totalSources}
                  </strong>{' '}
                  source groups active
                </span>
                <span className="text-line-strong">·</span>
                <span className="font-medium text-ok">0 messages sent</span>
              </div>
            </div>

            {companiesLoading ? (
              <div className="flex items-center justify-center gap-2 py-12 text-sm text-ink-muted">
                <Spinner className="text-accent-600" />
                Loading live workspace accounts…
              </div>
            ) : companies && companies.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-line bg-surface-muted/50 text-[11px] font-semibold uppercase tracking-wider text-ink-subtle">
                      <th className="px-5 py-3">Account</th>
                      <th className="px-4 py-3">Location</th>
                      <th className="px-4 py-3">Buying Signals</th>
                      <th className="px-4 py-3">Fit &amp; Confidence</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-5 py-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line/80">
                    {companies.slice(0, 5).map((company) => (
                      <tr
                        key={company.id}
                        className="transition-colors hover:bg-surface-muted/70"
                      >
                        <td className="px-5 py-3.5">
                          <div className="flex items-center gap-3">
                            <CompanyAvatar name={company.canonical_name} size="sm" />
                            <div className="min-w-0">
                              <p className="truncate font-semibold text-ink">
                                {company.canonical_name}
                              </p>
                              <p className="truncate font-mono text-xs text-ink-subtle">
                                {company.website_domain ?? 'No domain'}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-4 py-3.5 text-xs text-ink-muted">
                          {company.hq_city ?? company.country ?? 'Unknown'}
                        </td>
                        <td className="px-4 py-3.5">
                          <div className="flex flex-wrap items-center gap-1.5">
                            {company.open_roles_count ? (
                              <span className="inline-flex items-center rounded-md border border-accent-200 bg-accent-50 px-2 py-0.5 text-[11px] font-medium text-accent-700">
                                {company.open_roles_count} roles
                                {company.ats_platform ? ` · ${company.ats_platform}` : ''}
                              </span>
                            ) : null}
                            {company.email_provider ? (
                              <span className="inline-flex items-center rounded-md border border-line bg-surface-muted px-2 py-0.5 text-[11px] text-ink-muted">
                                {company.email_provider}
                              </span>
                            ) : null}
                            {!company.open_roles_count && !company.email_provider ? (
                              <span className="text-xs text-ink-subtle">Enriched profile</span>
                            ) : null}
                          </div>
                        </td>
                        <td className="px-4 py-3.5">
                          <div className="w-28">
                            <div className="mb-1 flex items-center justify-between text-xs">
                              <span className="font-semibold text-ink">
                                {company.lead_fit_score ?? 0}/100
                              </span>
                              <span className="text-[11px] text-ink-subtle">
                                {company.evidence_confidence ?? 0}% conf
                              </span>
                            </div>
                            <ScoreBar value={company.lead_fit_score ?? 0} />
                          </div>
                        </td>
                        <td className="px-4 py-3.5">
                          <StatusPill status={company.qualification_status} />
                        </td>
                        <td className="px-5 py-3.5 text-right">
                          <Link
                            to={`/caller/${company.id}`}
                            className="inline-flex items-center gap-1 text-xs font-semibold text-accent-600 hover:text-accent-700"
                          >
                            Inspect brief
                            <ArrowRight className="h-3.5 w-3.5" />
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="px-6 py-12 text-center">
                <p className="text-sm font-semibold text-ink">No live accounts in this workspace yet</p>
                <p className="mx-auto mt-1 max-w-md text-xs text-ink-muted">
                  Pick any industry preset above or open Campaigns to discover and enrich real B2B accounts.
                </p>
                <div className="mt-4">
                  <Link to="/campaigns">
                    <Button variant="primary" size="sm">
                      Launch your first campaign
                    </Button>
                  </Link>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-surface-muted/50 px-5 py-3 text-xs text-ink-muted">
              <span>All rows shown above are live records from your local SQLite database.</span>
              <Link
                to="/leads"
                className="inline-flex items-center gap-1 font-semibold text-accent-600 hover:text-accent-700"
              >
                Open full Lead Explorer
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Public Data Sources Strip */}
      <section id="sources" className="border-b border-line bg-surface py-8">
        <div className="mx-auto max-w-6xl px-6">
          <p className="text-center text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-subtle">
            Powered by verifiable public &amp; free-tier intelligence sources
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2.5">
            {DATA_SOURCES.map((source) => (
              <span
                key={source}
                className="rounded-lg border border-line bg-surface-muted px-3 py-1.5 text-xs font-medium text-ink-muted"
              >
                {source}
              </span>
            ))}
          </div>
        </div>
      </section>

      {/* Capabilities Grid */}
      <section id="platform" className="border-b border-line bg-canvas py-16 md:py-20">
        <div className="mx-auto max-w-6xl px-6">
          <div className="max-w-2xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-accent-600">
              Platform capabilities
            </p>
            <h2 className="mt-2 text-2xl font-bold tracking-tight text-ink sm:text-3xl">
              Built like a production revenue workbench — without paid data lock-in.
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-ink-muted sm:text-base">
              Every discovery, enrichment, verification, and drafting stage runs through an explicit
              LangGraph workflow with structured run logs and full evidence provenance.
            </p>
          </div>

          <div className="mt-10 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {CAPABILITIES.map((cap) => {
              const Icon = cap.icon;
              return (
                <div
                  key={cap.title}
                  className="rounded-xl border border-line bg-surface p-6 shadow-xs transition-shadow hover:shadow-sm"
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-accent-100 bg-accent-50 text-accent-600">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 text-base font-bold text-ink">{cap.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-ink-muted">{cap.description}</p>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* How It Works */}
      <section id="how-it-works" className="border-b border-line bg-surface py-16 md:py-20">
        <div className="mx-auto max-w-6xl px-6">
          <div className="max-w-2xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-accent-600">
              End-to-end pipeline
            </p>
            <h2 className="mt-2 text-2xl font-bold tracking-tight text-ink sm:text-3xl">
              From raw ICP to cited caller brief in four auditable stages.
            </h2>
          </div>

          <div className="mt-10 grid gap-5 md:grid-cols-4">
            {WORKFLOW_STEPS.map((item) => (
              <div
                key={item.step}
                className="rounded-xl border border-line bg-surface-muted/60 p-5"
              >
                <span className="font-mono text-xs font-semibold text-accent-600">
                  STEP {item.step}
                </span>
                <h3 className="mt-2 text-[15px] font-bold text-ink">{item.title}</h3>
                <p className="mt-2 text-xs leading-relaxed text-ink-muted">{item.body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Compliance & CTA Band */}
      <section id="safety" className="bg-canvas py-16">
        <div className="mx-auto max-w-6xl px-6">
          <div className="flex flex-col items-start justify-between gap-8 rounded-2xl border border-line bg-surface p-8 shadow-xs md:flex-row md:items-center md:p-10">
            <div className="max-w-2xl">
              <div className="inline-flex items-center gap-1.5 rounded-full border border-ok/20 bg-ok-bg px-2.5 py-1 text-xs font-semibold text-ok">
                <FileCheck2 className="h-3.5 w-3.5" />
                Strict evidence &amp; dry-run architecture
              </div>
              <h2 className="mt-3 text-2xl font-bold tracking-tight text-ink">
                Ready to inspect your live accounts and caller briefings?
              </h2>
              <p className="mt-2 text-sm text-ink-muted">
                Every external claim retains its URL and retrieval timestamp. Global DNC suppression,
                conflict resolution, and the backend dry-run lock stay enforced at all times.
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-3">
              <Link to="/campaigns">
                <Button variant="secondary" size="lg">
                  <Layers className="h-4 w-4" />
                  Manage Campaigns
                </Button>
              </Link>
              <Link to="/leads">
                <Button variant="primary" size="lg">
                  Open Lead Workspace
                  <ArrowRight className="h-4 w-4" />
                </Button>
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Clean Footer */}
      <footer className="border-t border-line bg-surface py-8">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 text-xs text-ink-subtle">
          <div className="flex items-center gap-2">
            <BrandMark size={22} />
            <span className="font-semibold text-ink">LeadEngine</span>
            <span>· Evidence-Backed B2B Sales Intelligence</span>
          </div>
          <div className="flex flex-wrap items-center gap-5">
            <Link to="/overview" className="hover:text-ink">Overview</Link>
            <Link to="/leads" className="hover:text-ink">Lead Explorer</Link>
            <Link to="/campaigns" className="hover:text-ink">Campaigns</Link>
            <Link to="/review" className="hover:text-ink">Review Queue</Link>
            <Link to="/runs" className="hover:text-ink">Workflow Runs</Link>
            <Link to="/compliance" className="hover:text-ink">Compliance</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
