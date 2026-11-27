import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  Briefcase,
  Building2,
  Clock,
  Download,
  ExternalLink,
  Globe,
  Pause,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  Users,
} from 'lucide-react';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import {
  Badge,
  Button,
  CompanyAvatar,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  ScoreBar,
  SlideOver,
  Spinner,
  StatusPill,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  TestTag,
} from '../components/ui';
import { API_BASE, api } from '../lib/api';
import { getProspectLocalClock, toExternalUrl } from '../lib/format';
import type { Campaign, CompanyDetail, CompanyListItem } from '../lib/types';

type StatusTab = 'all' | 'qualified' | 'needs_review' | 'disqualified';

export function CompaniesPage() {
  const { campaignId: campaignIdParam } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const runIdParam = searchParams.get('runId');
  const queryParam = searchParams.get('q') ?? '';

  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string>(campaignIdParam ?? '');
  const [companies, setCompanies] = useState<CompanyListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [search, setSearch] = useState(queryParam);
  const [statusTab, setStatusTab] = useState<StatusTab>('all');
  const [minFit, setMinFit] = useState<number>(0);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());

  // Live SSE run streaming state
  const [activeRunId, setActiveRunId] = useState<number | null>(
    runIdParam ? Number(runIdParam) : null,
  );
  const [runStatus, setRunStatus] = useState<string | null>(null);
  const [runPaused, setRunPaused] = useState(false);
  const [liveProgress, setLiveProgress] = useState<{ current: number; total: number; msg: string } | null>(null);
  const [launching, setLaunching] = useState(false);

  // Apollo-style slide-over quick inspector
  const [drawerCompanyId, setDrawerCompanyId] = useState<number | null>(null);
  const [drawerDetail, setDrawerDetail] = useState<CompanyDetail | null>(null);
  const [drawerLoading, setDrawerLoading] = useState(false);

  const activeCampaignId = campaignIdParam ?? selectedCampaignId;

  const triggerReload = useCallback(() => setReloadTick((n) => n + 1), []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.listCampaigns(),
      api.listAllCompanies({
        campaign_id: activeCampaignId ? Number(activeCampaignId) : undefined,
      }),
    ])
      .then(([camps, comps]) => {
        if (cancelled) return;
        setCampaigns(camps);
        setCompanies(comps);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Failed to load companies');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeCampaignId, reloadTick]);

  // Live SSE subscription when a pipeline run is active
  useEffect(() => {
    if (!activeRunId) return;
    const url = `${API_BASE}/api/runs/${activeRunId}/stream`;
    const es = new EventSource(url);
    es.onmessage = (evt) => {
      try {
        const data = JSON.parse(evt.data);
        if (data.type === 'progress' || data.type === 'stage' || data.type === 'company_updated') {
          setLiveProgress({
            current: Number(data.progress_current ?? data.current ?? 0),
            total: Number(data.progress_total ?? data.total ?? 0),
            msg: String(data.message ?? data.stage ?? 'Processing accounts…'),
          });
          setRunStatus('running');
          triggerReload();
        } else if (data.type === 'paused') {
          setRunPaused(true);
        } else if (data.type === 'resumed') {
          setRunPaused(false);
        } else if (data.type === 'completed' || data.type === 'finished' || data.type === 'error') {
          setRunStatus(data.type === 'error' ? 'failed' : 'completed');
          triggerReload();
          es.close();
        }
      } catch {
        // ignore keepalive comments
      }
    };
    es.onerror = () => {
      es.close();
    };
    return () => es.close();
  }, [activeRunId, triggerReload]);

  // Load slide-over detail on click
  useEffect(() => {
    if (!drawerCompanyId) return;
    let cancelled = false;
    api
      .getCompany(drawerCompanyId)
      .then((detail) => {
        if (!cancelled) setDrawerDetail(detail);
      })
      .catch(() => {
        if (!cancelled) setDrawerDetail(null);
      })
      .finally(() => {
        if (!cancelled) setDrawerLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [drawerCompanyId]);

  function openDrawer(companyId: number) {
    setDrawerDetail(null);
    setDrawerLoading(true);
    setDrawerCompanyId(companyId);
  }

  function closeDrawer() {
    setDrawerCompanyId(null);
    setDrawerDetail(null);
  }

  const counts = useMemo(() => {
    const c = { all: companies.length, qualified: 0, needs_review: 0, disqualified: 0 };
    for (const comp of companies) {
      if (comp.qualification_status === 'qualified') c.qualified += 1;
      else if (comp.qualification_status === 'needs_review') c.needs_review += 1;
      else if (comp.qualification_status === 'disqualified') c.disqualified += 1;
    }
    return c;
  }, [companies]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return companies.filter((c) => {
      if (statusTab !== 'all' && c.qualification_status !== statusTab) return false;
      if (minFit > 0 && (c.lead_fit_score ?? 0) < minFit) return false;
      if (!q) return true;
      const hay = [
        c.canonical_name,
        c.website_domain,
        c.sector,
        c.hq_city,
        c.country,
        c.email_provider,
        c.ats_platform,
        ...(c.tech_stack ?? []),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [companies, statusTab, minFit, search]);

  const allVisibleSelected =
    filtered.length > 0 && filtered.every((c) => selectedIds.has(c.id));

  function toggleSelectAll() {
    if (allVisibleSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(filtered.map((c) => c.id)));
    }
  }

  function toggleRow(id: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function handleLaunchForCampaign() {
    const cid = activeCampaignId ? Number(activeCampaignId) : campaigns[0]?.id;
    if (!cid) return;
    setLaunching(true);
    try {
      const res = await api.launchCampaignPipeline(cid, 8, true);
      setActiveRunId(res.id);
      setRunStatus('running');
      setRunPaused(false);
      setSearchParams({ runId: String(res.id) });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to launch pipeline');
    } finally {
      setLaunching(false);
    }
  }

  async function handlePauseResume() {
    if (!activeRunId) return;
    if (runPaused) {
      await api.resumeRun(activeRunId);
      setRunPaused(false);
    } else {
      await api.pauseRun(activeRunId);
      setRunPaused(true);
    }
  }

  function handleExportCsv(onlySelected = false) {
    if (!onlySelected && activeCampaignId) {
      window.open(api.exportCampaignCsvUrl(Number(activeCampaignId)), '_blank');
      return;
    }
    const rows = onlySelected ? filtered.filter((c) => selectedIds.has(c.id)) : filtered;
    const headers = [
      'Company',
      'Domain',
      'HQ',
      'Employees',
      'Fit Score',
      'Confidence %',
      'Status',
      'Email Provider',
      'ATS',
      'Open Roles',
      'Tech Stack',
    ];
    const lines = [
      headers.join(','),
      ...rows.map((c) =>
        [
          c.canonical_name,
          c.website_domain ?? '',
          c.hq_city ?? c.country ?? '',
          c.employee_min ?? '',
          c.lead_fit_score,
          c.evidence_confidence,
          c.qualification_status,
          c.email_provider ?? '',
          c.ats_platform ?? '',
          c.open_roles_count ?? 0,
          (c.tech_stack ?? []).join('; '),
        ]
          .map((v) => `"${String(v).replace(/"/g, '""')}"`)
          .join(','),
      ),
    ];
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `leadengine-accounts-${rows.length}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const activeCampaign = campaigns.find((c) => String(c.id) === activeCampaignId);

  return (
    <div>
      <PageHeader
        title={activeCampaign ? activeCampaign.name : 'Lead Explorer'}
        description="Filter verified B2B accounts, inspect live buying signals in the quick drawer, or open the full Caller Cockpit."
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => handleExportCsv(false)}
              disabled={filtered.length === 0}
            >
              <Download className="h-3.5 w-3.5" />
              Export CSV
            </Button>
            <Button variant="secondary" size="sm" onClick={triggerReload} disabled={loading}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
            {campaigns.length > 0 ? (
              <Button
                variant="primary"
                size="sm"
                loading={launching}
                onClick={() => void handleLaunchForCampaign()}
              >
                <Play className="h-3.5 w-3.5" />
                Run live enrichment
              </Button>
            ) : null}
          </>
        }
      />

      {/* Live SSE Pipeline Banner */}
      {activeRunId && runStatus !== 'completed' ? (
        <div className="mb-5 flex flex-wrap items-center justify-between gap-4 rounded-xl border border-accent-200 bg-accent-50/70 px-5 py-3.5">
          <div className="flex items-center gap-3">
            {runPaused ? (
              <Pause className="h-4 w-4 text-accent-700" />
            ) : (
              <Spinner className="h-4 w-4 text-accent-600" />
            )}
            <div>
              <p className="text-xs font-semibold text-accent-700">
                {runPaused
                  ? `Pipeline run #${activeRunId} paused`
                  : `Live pipeline run #${activeRunId} in progress`}
              </p>
              <p className="text-xs text-ink-muted">
                {liveProgress?.msg ?? 'Discovering and enriching companies from public sources…'}
                {liveProgress && liveProgress.total > 0
                  ? ` (${liveProgress.current}/${liveProgress.total})`
                  : ''}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => void handlePauseResume()}>
              {runPaused ? (
                <>
                  <Play className="h-3.5 w-3.5" /> Resume
                </>
              ) : (
                <>
                  <Pause className="h-3.5 w-3.5" /> Pause
                </>
              )}
            </Button>
            <Link to={`/runs/${activeRunId}`}>
              <Button variant="ghost" size="sm">
                View run log
              </Button>
            </Link>
          </div>
        </div>
      ) : null}

      {/* Clean Hunter/Apollo Filter Toolbar */}
      <div className="mb-4 rounded-xl border border-line bg-surface p-3.5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* Status tabs */}
          <div className="inline-flex flex-wrap items-center gap-1 rounded-lg bg-surface-muted p-1">
            {(
              [
                ['all', 'All accounts', counts.all],
                ['qualified', 'Qualified', counts.qualified],
                ['needs_review', 'Needs review', counts.needs_review],
                ['disqualified', 'Disqualified', counts.disqualified],
              ] as const
            ).map(([key, label, count]) => {
              const active = statusTab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setStatusTab(key)}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-all cursor-pointer ${
                    active
                      ? 'bg-surface text-ink shadow-xs font-semibold'
                      : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  {label}
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[10px] font-semibold ${
                      active ? 'bg-accent-50 text-accent-700' : 'bg-surface-subtle text-ink-subtle'
                    }`}
                  >
                    {count}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Search & Dropdown filters */}
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle"
                aria-hidden="true"
              />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter by company, domain, stack…"
                aria-label="Filter leads"
                className="h-8 w-56 rounded-lg border border-line-strong bg-surface pl-8 pr-3 text-xs text-ink placeholder:text-ink-subtle focus:border-accent-600 focus:outline-none focus:ring-2 focus:ring-accent-600/15"
              />
            </div>

            <select
              aria-label="Filter by campaign"
              value={activeCampaignId}
              onChange={(e) => setSelectedCampaignId(e.target.value)}
              className="h-8 rounded-lg border border-line-strong bg-surface px-2.5 text-xs text-ink focus:border-accent-600 focus:outline-none"
            >
              <option value="">All campaigns</option>
              {campaigns.map((camp) => (
                <option key={camp.id} value={String(camp.id)}>
                  {camp.name}
                </option>
              ))}
            </select>

            <select
              aria-label="Minimum fit score"
              value={String(minFit)}
              onChange={(e) => setMinFit(Number(e.target.value))}
              className="h-8 rounded-lg border border-line-strong bg-surface px-2.5 text-xs text-ink focus:border-accent-600 focus:outline-none"
            >
              <option value="0">Any fit score</option>
              <option value="60">Fit ≥ 60</option>
              <option value="75">Fit ≥ 75</option>
              <option value="85">Fit ≥ 85</option>
            </select>
          </div>
        </div>
      </div>

      {/* Bulk action bar when rows selected */}
      {selectedIds.size > 0 ? (
        <div className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-accent-200 bg-accent-50 px-4 py-2.5 text-xs">
          <span className="font-semibold text-accent-700">
            {selectedIds.size} account{selectedIds.size === 1 ? '' : 's'} selected
          </span>
          <div className="flex items-center gap-2">
            <Button variant="primary" size="sm" onClick={() => handleExportCsv(true)}>
              <Download className="h-3.5 w-3.5" />
              Export selected CSV
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setSelectedIds(new Set())}>
              Clear
            </Button>
          </div>
        </div>
      ) : null}

      {/* Main Leads Data Table */}
      {loading && companies.length === 0 ? (
        <LoadingState label="Loading discovered accounts…" />
      ) : error ? (
        <ErrorState message={error} onRetry={triggerReload} />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Building2 className="h-5 w-5" />}
          title={companies.length === 0 ? 'No accounts discovered yet' : 'No accounts match these filters'}
          description={
            companies.length === 0
              ? 'Pick one of the 1-click industry presets on Campaigns to discover and enrich real B2B companies.'
              : 'Try clearing the search query or switching back to All accounts.'
          }
          action={
            companies.length === 0 ? (
              <Link to="/campaigns">
                <Button variant="primary">Open Campaigns</Button>
              </Link>
            ) : (
              <Button
                variant="secondary"
                onClick={() => {
                  setSearch('');
                  setStatusTab('all');
                  setMinFit(0);
                }}
              >
                Reset filters
              </Button>
            )
          }
        />
      ) : (
        <>
          <Table caption="Discovered B2B accounts">
            <TableHeader>
              <TableRow>
                <TableHead className="w-10">
                  <input
                    type="checkbox"
                    checked={allVisibleSelected}
                    onChange={toggleSelectAll}
                    aria-label="Select all visible accounts"
                    className="h-3.5 w-3.5 rounded border-line-strong text-accent-600 focus:ring-accent-500"
                  />
                </TableHead>
                <TableHead>Account</TableHead>
                <TableHead>Location &amp; Size</TableHead>
                <TableHead>Fit &amp; Confidence</TableHead>
                <TableHead>Live Buying Signals</TableHead>
                <TableHead>Status</TableHead>
                <TableHead align="right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((company) => {
                const checked = selectedIds.has(company.id);
                const extUrl = toExternalUrl(company.website_domain);
                const stackCount = company.tech_stack?.length ?? 0;
                return (
                  <TableRow
                    key={company.id}
                    onClick={() => openDrawer(company.id)}
                    className={checked ? 'bg-accent-50/40' : ''}
                  >
                    <TableCell>
                      <input
                        type="checkbox"
                        checked={checked}
                        onClick={(e) => e.stopPropagation()}
                        onChange={() => toggleRow(company.id)}
                        aria-label={`Select ${company.canonical_name}`}
                        className="h-3.5 w-3.5 rounded border-line-strong text-accent-600 focus:ring-accent-500"
                      />
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-3">
                        <CompanyAvatar name={company.canonical_name} size="md" />
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="truncate font-semibold text-ink">
                              {company.canonical_name}
                            </span>
                            {company.record_kind === 'test' ? <TestTag /> : null}
                          </div>
                          {company.website_domain ? (
                            <a
                              href={extUrl}
                              target="_blank"
                              rel="noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              className="mt-0.5 inline-flex items-center gap-1 font-mono text-xs text-ink-subtle hover:text-accent-600"
                            >
                              {company.website_domain}
                              <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : (
                            <span className="text-xs text-ink-subtle">No domain</span>
                          )}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="text-xs text-ink">
                        {company.hq_city ?? company.country ?? 'Unknown'}
                      </div>
                      <div className="mt-0.5 text-[11px] text-ink-subtle">
                        {company.employee_min
                          ? `${company.employee_min}${company.employee_max && company.employee_max !== company.employee_min ? `–${company.employee_max}` : ''} employees`
                          : 'Headcount unknown'}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="w-32">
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
                    </TableCell>
                    <TableCell>
                      <div className="flex max-w-xs flex-wrap items-center gap-1.5">
                        {company.open_roles_count ? (
                          <Badge color="accent">
                            <Briefcase className="h-3 w-3" />
                            {company.open_roles_count} roles
                            {company.ats_platform ? ` · ${company.ats_platform}` : ''}
                          </Badge>
                        ) : null}
                        {company.email_provider ? (
                          <Badge color="neutral">{company.email_provider}</Badge>
                        ) : null}
                        {stackCount > 0 ? (
                          <span className="text-[11px] text-ink-subtle">
                            +{stackCount} stack
                          </span>
                        ) : null}
                        {!company.open_roles_count && !company.email_provider && stackCount === 0 ? (
                          <span className="text-xs text-ink-subtle">Pending enrichment</span>
                        ) : null}
                      </div>
                    </TableCell>
                    <TableCell>
                      <StatusPill status={company.qualification_status} />
                    </TableCell>
                    <TableCell align="right">
                      <div
                        className="inline-flex items-center gap-1.5"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => openDrawer(company.id)}
                        >
                          Quick view
                        </Button>
                        <Link to={`/caller/${company.id}`}>
                          <Button variant="secondary" size="sm">
                            Cockpit
                            <ArrowRight className="h-3.5 w-3.5" />
                          </Button>
                        </Link>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>

          <div className="mt-3 flex items-center justify-between text-xs text-ink-subtle">
            <span>
              Showing <strong className="font-semibold text-ink">{filtered.length}</strong> of{' '}
              {companies.length} accounts · Click any row to preview signals &amp; drafts
            </span>
          </div>
        </>
      )}

      {/* Apollo-style Right-Hand Quick Preview Slide-Over */}
      <SlideOver
        open={drawerCompanyId !== null}
        onClose={closeDrawer}
        title={
          drawerDetail ? (
            <div className="flex items-center gap-3">
              <CompanyAvatar name={drawerDetail.canonical_name} size="md" />
              <div>
                <div className="flex items-center gap-2">
                  <span>{drawerDetail.canonical_name}</span>
                  <StatusPill status={drawerDetail.qualification_status} />
                </div>
                {drawerDetail.website_domain ? (
                  <a
                    href={toExternalUrl(drawerDetail.website_domain) ?? '#'}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 font-mono text-xs font-normal text-ink-subtle hover:text-accent-600"
                  >
                    {drawerDetail.website_domain}
                    <ExternalLink className="h-3 w-3" />
                  </a>
                ) : null}
              </div>
            </div>
          ) : (
            'Account preview'
          )
        }
        headerActions={
          drawerDetail ? (
            <Link to={`/caller/${drawerDetail.id}`}>
              <Button variant="primary" size="sm">
                Full Cockpit
                <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </Link>
          ) : null
        }
      >
        {drawerLoading || !drawerDetail ? (
          <LoadingState label="Loading account intelligence…" />
        ) : (
          <div className="space-y-5">
            {/* Compact key metrics */}
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-lg border border-line bg-surface-muted p-3">
                <p className="text-[11px] font-medium text-ink-subtle">Fit Score</p>
                <p className="mt-1 text-lg font-bold text-ink">{drawerDetail.lead_fit_score ?? 0}/100</p>
                <ScoreBar value={drawerDetail.lead_fit_score ?? 0} className="mt-1.5" />
              </div>
              <div className="rounded-lg border border-line bg-surface-muted p-3">
                <p className="text-[11px] font-medium text-ink-subtle">Confidence</p>
                <p className="mt-1 text-lg font-bold text-ink">
                  {drawerDetail.evidence_confidence ?? 0}%
                </p>
                <ScoreBar value={drawerDetail.evidence_confidence ?? 0} tone="accent" className="mt-1.5" />
              </div>
              <div className="rounded-lg border border-line bg-surface-muted p-3">
                <p className="text-[11px] font-medium text-ink-subtle">Open Roles</p>
                <p className="mt-1 text-lg font-bold text-ink">
                  {drawerDetail.open_roles_count ?? 0}
                </p>
                <p className="mt-1 truncate text-[11px] text-ink-subtle">
                  {drawerDetail.ats_platform ?? 'No ATS detected'}
                </p>
              </div>
            </div>

            {/* Prospect local clock & location */}
            {(() => {
              const clock = getProspectLocalClock(drawerDetail.timezone_name);
              return (
                <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface px-3.5 py-2.5 text-xs text-ink-muted">
                  <span className="inline-flex items-center gap-1.5">
                    <Globe className="h-3.5 w-3.5 text-ink-subtle" />
                    {drawerDetail.hq_city ?? drawerDetail.country ?? 'Location unknown'}
                  </span>
                  {drawerDetail.employee_min ? (
                    <span className="inline-flex items-center gap-1.5">
                      <Users className="h-3.5 w-3.5 text-ink-subtle" />
                      {drawerDetail.employee_min} employees
                    </span>
                  ) : null}
                  {clock ? (
                    <span className="inline-flex items-center gap-1.5 font-medium text-ink">
                      <Clock className="h-3.5 w-3.5 text-accent-600" />
                      {clock.timeLabel} · {clock.windowLabel}
                    </span>
                  ) : null}
                </div>
              );
            })()}

            {/* Why Now trigger */}
            {drawerDetail.research_profile?.why_now_trigger ? (
              <div className="rounded-xl border border-accent-200 bg-accent-50/60 p-4">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-accent-700">
                  <Sparkles className="h-3.5 w-3.5" />
                  Why now trigger
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-ink">
                  {drawerDetail.research_profile.why_now_trigger}
                </p>
              </div>
            ) : null}

            {/* Tech Stack & Email Infrastructure */}
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
                Tech stack &amp; mail infrastructure
              </h3>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {drawerDetail.email_provider ? (
                  <Badge color="accent">{drawerDetail.email_provider}</Badge>
                ) : null}
                {(drawerDetail.tech_stack ?? []).map((tech) => (
                  <Badge key={tech} color="neutral">
                    {tech}
                  </Badge>
                ))}
                {!drawerDetail.email_provider && (drawerDetail.tech_stack ?? []).length === 0 ? (
                  <span className="text-xs text-ink-subtle">No stack signals detected yet.</span>
                ) : null}
              </div>
            </div>

            {/* Email draft preview */}
            {drawerDetail.drafts && drawerDetail.drafts.length > 0 ? (
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
                  Drafted outreach ({drawerDetail.drafts.length} channels)
                </h3>
                {(() => {
                  const emailDraft =
                    drawerDetail.drafts.find((d) => d.channel === 'email') ??
                    drawerDetail.drafts[0];
                  return (
                    <div className="mt-2 rounded-xl border border-line bg-surface-muted p-4">
                      {emailDraft.subject ? (
                        <p className="text-xs font-semibold text-ink">
                          Subject: {emailDraft.subject}
                        </p>
                      ) : null}
                      <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-ink-muted">
                        {emailDraft.body.slice(0, 420)}
                        {emailDraft.body.length > 420 ? '…' : ''}
                      </p>
                    </div>
                  );
                })()}
              </div>
            ) : null}

            <div className="flex items-center justify-end gap-2 border-t border-line pt-4">
              <Button variant="ghost" size="sm" onClick={closeDrawer}>
                Close
              </Button>
              <Link to={`/caller/${drawerDetail.id}`}>
                <Button variant="primary" size="sm">
                  Open full Caller Cockpit
                  <ArrowRight className="h-3.5 w-3.5" />
                </Button>
              </Link>
            </div>
          </div>
        )}
      </SlideOver>
    </div>
  );
}
