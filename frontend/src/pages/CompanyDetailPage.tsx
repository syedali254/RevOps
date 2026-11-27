import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Briefcase,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  FileCheck2,
  Globe,
  Lock,
  Mail,
  MessageSquare,
  Newspaper,
  Phone,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Users,
  XCircle,
} from 'lucide-react';
import { Link, useParams } from 'react-router-dom';

import {
  Badge,
  Button,
  CompanyAvatar,
  EmptyState,
  ErrorState,
  LoadingState,
  Panel,
  ScoreBar,
  StatusPill,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  TestTag,
  inputClass,
} from '../components/ui';
import { api } from '../lib/api';
import {
  formatDateTime,
  getProspectLocalClock,
  toExternalUrl,
} from '../lib/format';
import type { CompanyDetail, OutreachDraft } from '../lib/types';

type DetailTab = 'brief' | 'signals' | 'facts' | 'activity';

const CHANNEL_META: Record<string, { label: string; icon: typeof Mail }> = {
  email: { label: 'Email', icon: Mail },
  linkedin: { label: 'LinkedIn', icon: MessageSquare },
  phone: { label: 'Phone script', icon: Phone },
  website_form: { label: 'Website form', icon: Globe },
};

const CALL_OUTCOMES = [
  { value: 'meeting_booked', label: 'Meeting booked' },
  { value: 'connected', label: 'Connected' },
  { value: 'voicemail', label: 'Voicemail' },
  { value: 'no_answer', label: 'No answer' },
  { value: 'not_interested', label: 'Not interested' },
  { value: 'wrong_number', label: 'Wrong number' },
];

export function CompanyDetailPage() {
  const { companyId } = useParams();
  const numericId = Number(companyId);

  const [company, setCompany] = useState<CompanyDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [activeTab, setActiveTab] = useState<DetailTab>('brief');
  const [activeChannel, setActiveChannel] = useState<string>('email');
  const [draftSubject, setDraftSubject] = useState('');
  const [draftBody, setDraftBody] = useState('');
  const [savingDraft, setSavingDraft] = useState(false);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [highlightedSourceId, setHighlightedSourceId] = useState<number | null>(null);

  const [regenerating, setRegenerating] = useState(false);
  const [dncBusy, setDncBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  // Call outcome logger
  const [callOutcome, setCallOutcome] = useState('connected');
  const [callNotes, setCallNotes] = useState('');
  const [loggingCall, setLoggingCall] = useState(false);

  useEffect(() => {
    if (!Number.isFinite(numericId) || numericId <= 0) return;
    let cancelled = false;
    api
      .getCompany(numericId)
      .then((data) => {
        if (cancelled) return;
        setCompany(data);
        setError(null);
        const firstDraft =
          data.drafts?.find((d) => d.channel === 'email') ??
          data.drafts?.[0];
        if (firstDraft) {
          setActiveChannel(firstDraft.channel);
          setDraftSubject(firstDraft.subject ?? '');
          setDraftBody(firstDraft.body ?? '');
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Failed to load company');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [numericId, reloadTick]);

  const triggerReload = () => setReloadTick((n) => n + 1);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3500);
  };

  const drafts = useMemo(() => company?.drafts ?? [], [company]);
  const selectedDraft: OutreachDraft | undefined = useMemo(
    () => drafts.find((d) => d.channel === activeChannel) ?? drafts[0],
    [drafts, activeChannel],
  );

  const hiringRoles = useMemo(() => {
    const roles: string[] = [];
    for (const sr of company?.sources ?? []) {
      const payload = sr.raw_payload as Record<string, unknown> | undefined;
      if (payload && Array.isArray(payload.positions)) {
        for (const p of payload.positions) {
          if (typeof p === 'string' && !roles.includes(p)) roles.push(p);
          else if (typeof p === 'object' && p !== null && typeof (p as Record<string, unknown>).title === 'string') {
            const t = String((p as Record<string, unknown>).title);
            if (!roles.includes(t)) roles.push(t);
          }
        }
      }
    }
    return roles.slice(0, 16);
  }, [company]);

  const newsItems = useMemo(() => {
    const items: Array<{ title: string; url?: string; published?: string; source?: string }> = [];
    for (const sr of company?.sources ?? []) {
      const payload = sr.raw_payload as Record<string, unknown> | undefined;
      if (payload && Array.isArray(payload.articles)) {
        for (const a of payload.articles as Array<Record<string, unknown>>) {
          if (typeof a.title === 'string') {
            items.push({
              title: a.title,
              url: typeof a.url === 'string' ? a.url : sr.source_url ?? undefined,
              published: typeof a.published === 'string' ? a.published : undefined,
              source: typeof a.source === 'string' ? a.source : sr.provider,
            });
          }
        }
      }
    }
    return items.slice(0, 8);
  }, [company]);

  function selectDraftChannel(draft: OutreachDraft) {
    setActiveChannel(draft.channel);
    setDraftSubject(draft.subject ?? '');
    setDraftBody(draft.body ?? '');
  }

  async function handleSaveDraft() {
    if (!selectedDraft) return;
    setSavingDraft(true);
    try {
      await api.updateDraft(selectedDraft.id, {
        subject: draftSubject || undefined,
        body: draftBody,
      });
      showToast('Draft changes saved.');
      triggerReload();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Failed to save draft.');
    } finally {
      setSavingDraft(false);
    }
  }

  async function handleApproveDraft(decision: 'approved' | 'rejected') {
    if (!selectedDraft || !company) return;
    setSavingDraft(true);
    try {
      if (decision === 'approved') {
        await api.approveDraft(selectedDraft.id);
        showToast('Draft approved for dry-run caller briefing.');
      } else {
        await api.rejectCompany(company.id);
        showToast('Account marked rejected.');
      }
      triggerReload();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Action failed.');
    } finally {
      setSavingDraft(false);
    }
  }

  async function handleRegenerate() {
    if (!company) return;
    setRegenerating(true);
    try {
      await api.regenerateResearch(company.id);
      showToast('Research dossier & multi-channel drafts refreshed.');
      triggerReload();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Failed to regenerate research.');
    } finally {
      setRegenerating(false);
    }
  }

  async function handleAddToDnc() {
    if (!company?.website_domain) return;
    setDncBusy(true);
    try {
      await api.addSuppression({
        entity_type: 'domain',
        value: company.website_domain,
        reason: `Suppressed from Caller Cockpit for ${company.canonical_name}`,
      });
      showToast(`${company.website_domain} added to global DNC suppression list.`);
      triggerReload();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Failed to add to DNC.');
    } finally {
      setDncBusy(false);
    }
  }

  async function handleLogCall() {
    if (!company) return;
    setLoggingCall(true);
    try {
      await api.createCallNote(company.id, {
        outcome: callOutcome,
        notes: callNotes.trim() || `Logged outcome: ${callOutcome.replace('_', ' ')}`,
      });
      setCallNotes('');
      showToast('Call outcome recorded.');
      triggerReload();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Failed to log call note.');
    } finally {
      setLoggingCall(false);
    }
  }

  function copyDraft(draft: OutreachDraft) {
    const text = draft.subject ? `Subject: ${draft.subject}\n\n${draftBody}` : draftBody;
    void navigator.clipboard.writeText(text);
    setCopiedId(draft.id);
    setTimeout(() => setCopiedId(null), 1800);
  }

  if (loading) return <LoadingState label="Loading account intelligence cockpit…" />;
  if (error || !company) {
    return (
      <ErrorState
        message={error ?? 'Account not found'}
        onRetry={() => {
          setLoading(true);
          triggerReload();
        }}
      />
    );
  }

  const clock = getProspectLocalClock(company.timezone_name);
  const profile = company.research_profile;
  const factors = company.score_breakdown?.factors ?? [];
  const facts = company.facts ?? [];
  const verifiedFacts = facts.filter((f) => f.status === 'verified').length;
  const conflictFacts = facts.filter((f) => f.status === 'conflicting').length;
  const privacyLabel = (company.privacy_flags ?? []).join(' · ') || 'Standard B2B';

  return (
    <div className="space-y-5">
      {/* Breadcrumb + feedback toast */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          to="/leads"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted hover:text-ink"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Lead Explorer
        </Link>
        {toast ? (
          <span
            role="status"
            className="inline-flex items-center gap-1.5 rounded-full border border-ok/25 bg-ok-bg px-3 py-1 text-xs font-medium text-ok"
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            {toast}
          </span>
        ) : null}
      </div>

      {/* Crisp Apollo/Hunter Account Header */}
      <section className="rounded-xl border border-line bg-surface p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <CompanyAvatar name={company.canonical_name} size="lg" />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-xl font-bold tracking-tight text-ink">
                  {company.canonical_name}
                </h1>
                <StatusPill status={company.qualification_status} />
                {(company.privacy_flags ?? []).length > 0 ? (
                  <Badge color="neutral">{privacyLabel}</Badge>
                ) : null}
                {company.record_kind === 'test' ? <TestTag /> : null}
              </div>

              <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
                {company.website_domain ? (
                  <a
                    href={toExternalUrl(company.website_domain)}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 font-mono text-accent-600 hover:underline"
                  >
                    {company.website_domain}
                    <ExternalLink className="h-3 w-3" />
                  </a>
                ) : null}
                <span className="inline-flex items-center gap-1">
                  <Globe className="h-3.5 w-3.5 text-ink-subtle" />
                  {company.hq_city ?? company.country ?? 'Location unknown'}
                </span>
                {company.employee_min ? (
                  <span className="inline-flex items-center gap-1">
                    <Users className="h-3.5 w-3.5 text-ink-subtle" />
                    {company.employee_min}
                    {company.employee_max && company.employee_max !== company.employee_min
                      ? `–${company.employee_max}`
                      : ''}{' '}
                    employees
                  </span>
                ) : null}
                {clock ? (
                  <span
                    className={`inline-flex items-center gap-1 font-medium ${
                      clock.isBusinessHours ? 'text-ok' : 'text-ink-muted'
                    }`}
                  >
                    <Clock className="h-3.5 w-3.5" />
                    {clock.timeLabel} · {clock.windowLabel}
                  </span>
                ) : null}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              loading={regenerating}
              onClick={() => void handleRegenerate()}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Regenerate brief
            </Button>
            {company.website_domain ? (
              <Button
                variant="danger"
                size="sm"
                loading={dncBusy}
                onClick={() => void handleAddToDnc()}
              >
                <ShieldAlert className="h-3.5 w-3.5" />
                Add to DNC
              </Button>
            ) : null}
          </div>
        </div>

        {/* Workspace Tab Navigation inside header */}
        <div className="mt-5 flex flex-wrap items-center gap-1 border-t border-line pt-3">
          {(
            [
              ['brief', 'Brief & Outreach', drafts.length],
              ['signals', 'Signals & Stack', (company.tech_stack?.length ?? 0) + (company.open_roles_count ?? 0)],
              ['facts', 'Fact Ledger', facts.length],
              ['activity', 'Calls & Timeline', (company.call_notes?.length ?? 0) + (company.outreach_events?.length ?? 0)],
            ] as const
          ).map(([key, label, count]) => {
            const active = activeTab === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setActiveTab(key)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-accent-50 text-accent-700 font-semibold'
                    : 'text-ink-muted hover:bg-surface-muted hover:text-ink'
                }`}
              >
                {label}
                <span
                  className={`rounded-full px-1.5 py-0.2 text-[10px] font-semibold ${
                    active ? 'bg-surface text-accent-700' : 'bg-surface-subtle text-ink-subtle'
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Main 12-col Master-Detail Layout */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left 8 columns — Active Tab Content */}
        <div className="space-y-5 lg:col-span-8">
          {activeTab === 'brief' ? (
            <>
              {/* Account Intelligence Brief */}
              <Panel
                title="Account Intelligence Brief"
                description={
                  company.research_model_version
                    ? `Synthesized via ${company.research_model_version} · Click any [Source #ID] to inspect the raw proof`
                    : 'Grounded in retrieved public source records'
                }
              >
                {profile ? (
                  <div className="space-y-5">
                    {profile.why_now_trigger ? (
                      <div className="rounded-xl border border-accent-200 bg-accent-50/60 p-4">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-accent-700">
                          <Sparkles className="h-3.5 w-3.5" />
                          Why now trigger
                        </div>
                        <p className="mt-1.5 text-sm leading-relaxed text-ink">
                          {profile.why_now_trigger}
                        </p>
                      </div>
                    ) : null}

                    {profile.company_summary ? (
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
                          Executive overview
                        </h3>
                        <p className="mt-1.5 text-sm leading-relaxed text-ink-muted">
                          {profile.company_summary}
                        </p>
                      </div>
                    ) : null}

                    {profile.pain_point_hypotheses && profile.pain_point_hypotheses.length > 0 ? (
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
                          Evidence-backed pain hypotheses
                        </h3>
                        <ul className="mt-2 space-y-2.5">
                          {profile.pain_point_hypotheses.map((item, idx) => (
                            <li
                              key={idx}
                              className="rounded-lg border border-line bg-surface-muted/70 p-3 text-xs leading-relaxed text-ink"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-semibold text-ink">
                                  Hypothesis {idx + 1}
                                </span>
                                <div className="flex flex-wrap items-center gap-1">
                                  {(item.evidence_ids ?? []).map((sid) => (
                                    <button
                                      key={sid}
                                      type="button"
                                      onClick={() => setHighlightedSourceId(sid)}
                                      className={`rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-medium transition-colors cursor-pointer ${
                                        highlightedSourceId === sid
                                          ? 'border-accent-600 bg-accent-600 text-white'
                                          : 'border-accent-200 bg-accent-50 text-accent-700 hover:bg-accent-100'
                                      }`}
                                    >
                                      Source #{sid}
                                    </button>
                                  ))}
                                </div>
                              </div>
                              <p className="mt-1 text-ink-muted">{item.hypothesis}</p>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}

                    {profile.opening_line ? (
                      <div className="rounded-lg border-l-2 border-accent-600 bg-surface-muted/80 px-4 py-3">
                        <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-subtle">
                          Recommended opening line
                        </p>
                        <p className="mt-1 text-sm font-medium text-ink">
                          “{profile.opening_line}”
                        </p>
                      </div>
                    ) : null}

                    {profile.suggested_questions && profile.suggested_questions.length > 0 ? (
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
                          Discovery questions
                        </h3>
                        <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-xs text-ink-muted">
                          {profile.suggested_questions.map((q, idx) => (
                            <li key={idx}>{q}</li>
                          ))}
                        </ol>
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <EmptyState
                    title="No research brief generated yet"
                    description="Click Regenerate brief above to synthesize a grounded dossier and multi-channel drafts from retrieved evidence."
                  />
                )}
              </Panel>

              {/* Multi-Channel Draft Studio */}
              <Panel
                title="Multi-Channel Outreach Studio"
                description="Edit, copy, or approve drafts. All sends remain hard-blocked in dry-run mode."
                actions={
                  selectedDraft ? <StatusPill status={selectedDraft.status} /> : null
                }
              >
                {drafts.length === 0 ? (
                  <EmptyState
                    title="No outreach drafts yet"
                    description="Regenerate the research brief to create cited email, LinkedIn, phone, and website form drafts."
                  />
                ) : (
                  <div className="space-y-4">
                    {/* Channel selector pills */}
                    <div className="flex flex-wrap items-center gap-1.5 border-b border-line pb-3">
                      {drafts.map((d) => {
                        const meta = CHANNEL_META[d.channel] ?? {
                          label: d.channel,
                          icon: Mail,
                        };
                        const Icon = meta.icon;
                        const active = selectedDraft?.id === d.id;
                        return (
                          <button
                            key={d.id}
                            type="button"
                            onClick={() => selectDraftChannel(d)}
                            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                              active
                                ? 'border-accent-200 bg-accent-50 text-accent-700 font-semibold'
                                : 'border-line bg-surface text-ink-muted hover:bg-surface-muted hover:text-ink'
                            }`}
                          >
                            <Icon className="h-3.5 w-3.5" />
                            {meta.label}
                          </button>
                        );
                      })}
                    </div>

                    {selectedDraft ? (
                      <div className="space-y-3.5">
                        {selectedDraft.channel === 'email' ? (
                          <div>
                            <label
                              htmlFor="draft-subject"
                              className="mb-1 block text-xs font-semibold text-ink"
                            >
                              Subject line
                            </label>
                            <input
                              id="draft-subject"
                              type="text"
                              value={draftSubject}
                              onChange={(e) => setDraftSubject(e.target.value)}
                              className={inputClass}
                            />
                          </div>
                        ) : null}

                        <div>
                          <label
                            htmlFor="draft-body"
                            className="mb-1 block text-xs font-semibold text-ink"
                          >
                            Message body
                          </label>
                          <textarea
                            id="draft-body"
                            rows={7}
                            value={draftBody}
                            onChange={(e) => setDraftBody(e.target.value)}
                            className="block w-full rounded-lg border border-line-strong bg-surface p-3 text-[13px] leading-relaxed text-ink shadow-xs focus:border-accent-600 focus:outline-none focus:ring-2 focus:ring-accent-600/15"
                          />
                        </div>

                        {/* Cited evidence chips */}
                        {selectedDraft.evidence_ids && selectedDraft.evidence_ids.length > 0 ? (
                          <div className="flex flex-wrap items-center gap-1.5 text-xs">
                            <span className="text-ink-subtle">Cited sources:</span>
                            {selectedDraft.evidence_ids.map((sid) => (
                              <button
                                key={sid}
                                type="button"
                                onClick={() => setHighlightedSourceId(sid)}
                                className={`rounded-md border px-2 py-0.5 font-mono text-[11px] font-medium transition-colors cursor-pointer ${
                                  highlightedSourceId === sid
                                    ? 'border-accent-600 bg-accent-600 text-white'
                                    : 'border-accent-200 bg-accent-50 text-accent-700 hover:bg-accent-100'
                                }`}
                              >
                                Source #{sid}
                              </button>
                            ))}
                          </div>
                        ) : null}

                        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              variant="secondary"
                              size="sm"
                              loading={savingDraft}
                              onClick={() => void handleSaveDraft()}
                            >
                              Save edits
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              onClick={() => copyDraft(selectedDraft)}
                            >
                              {copiedId === selectedDraft.id ? (
                                <>
                                  <Check className="h-3.5 w-3.5 text-ok" /> Copied
                                </>
                              ) : (
                                <>
                                  <Copy className="h-3.5 w-3.5" /> Copy text
                                </>
                              )}
                            </Button>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              variant="ghost"
                              size="sm"
                              disabled={savingDraft}
                              onClick={() => void handleApproveDraft('rejected')}
                            >
                              <XCircle className="h-3.5 w-3.5" />
                              Reject
                            </Button>
                            <Button
                              variant="primary"
                              size="sm"
                              disabled={savingDraft}
                              onClick={() => void handleApproveDraft('approved')}
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" />
                              Approve (dry-run)
                            </Button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </div>
                )}
              </Panel>
            </>
          ) : null}

          {activeTab === 'signals' ? (
            <>
              {/* Tech Stack & DNS Infrastructure */}
              <Panel
                title="Tech Stack & Email Infrastructure"
                description="Detected live from DNS MX/TXT/DMARC records, RDAP, and public website HTML."
              >
                <div className="grid gap-4 sm:grid-cols-3">
                  <div className="rounded-lg border border-line bg-surface-muted p-3.5">
                    <p className="text-[11px] font-medium text-ink-subtle">Email Provider</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {company.email_provider ?? 'Not detected'}
                    </p>
                  </div>
                  <div className="rounded-lg border border-line bg-surface-muted p-3.5">
                    <p className="text-[11px] font-medium text-ink-subtle">ATS Platform</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {company.ats_platform ?? 'Not detected'}
                    </p>
                  </div>
                  <div className="rounded-lg border border-line bg-surface-muted p-3.5">
                    <p className="text-[11px] font-medium text-ink-subtle">Phone System</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {company.phone_system ?? 'Not detected'}
                    </p>
                  </div>
                </div>

                <div className="mt-4">
                  <p className="text-xs font-semibold text-ink">Detected tools ({company.tech_stack?.length ?? 0})</p>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {(company.tech_stack ?? []).length > 0 ? (
                      (company.tech_stack ?? []).map((t) => (
                        <Badge key={t} color="neutral">
                          {t}
                        </Badge>
                      ))
                    ) : (
                      <span className="text-xs text-ink-subtle">No tools fingerprinted yet.</span>
                    )}
                  </div>
                </div>
              </Panel>

              {/* Live Hiring Board */}
              <Panel
                title={`Active Hiring Signals (${company.open_roles_count ?? 0} open roles)`}
                description={
                  company.ats_platform
                    ? `Live public postings retrieved from ${company.ats_platform}`
                    : 'Checked across Greenhouse, Lever, Ashby, Workable, and SmartRecruiters'
                }
              >
                {hiringRoles.length > 0 ? (
                  <div className="grid gap-2 sm:grid-cols-2">
                    {hiringRoles.map((role, idx) => (
                      <div
                        key={idx}
                        className="flex items-center gap-2 rounded-lg border border-line bg-surface-muted/70 px-3 py-2 text-xs text-ink"
                      >
                        <Briefcase className="h-3.5 w-3.5 shrink-0 text-accent-600" />
                        <span className="truncate font-medium">{role}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-ink-subtle">
                    No active public job postings detected across supported ATS boards.
                  </p>
                )}
              </Panel>

              {/* Public Leadership & News */}
              <div className="grid gap-5 sm:grid-cols-2">
                <Panel title={`Public Contacts (${company.people?.length ?? 0})`}>
                  {(company.people ?? []).length > 0 ? (
                    <ul className="space-y-2.5">
                      {(company.people ?? []).map((p) => (
                        <li
                          key={p.id}
                          className="rounded-lg border border-line bg-surface-muted/60 p-3 text-xs"
                        >
                          <p className="font-semibold text-ink">{p.full_name}</p>
                          {p.title_as_found ? (
                            <p className="text-ink-muted">{p.title_as_found}</p>
                          ) : null}
                          {p.work_email ? (
                            <p className="mt-1 font-mono text-[11px] text-accent-600">
                              {p.work_email}
                            </p>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-xs text-ink-subtle">
                      No named leadership or public emails published on retrieved pages.
                    </p>
                  )}
                </Panel>

                <Panel title={`Recent News (${newsItems.length})`}>
                  {newsItems.length > 0 ? (
                    <ul className="space-y-2.5">
                      {newsItems.map((n, idx) => (
                        <li key={idx} className="text-xs">
                          <a
                            href={n.url ?? '#'}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-start gap-1.5 font-medium text-ink hover:text-accent-600"
                          >
                            <Newspaper className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" />
                            <span>{n.title}</span>
                          </a>
                          {n.published ? (
                            <p className="ml-5 mt-0.5 text-[11px] text-ink-subtle">{n.published}</p>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-xs text-ink-subtle">No recent matched news articles.</p>
                  )}
                </Panel>
              </div>
            </>
          ) : null}

          {activeTab === 'facts' ? (
            <Panel
              title="Verified Fact Ledger"
              description={`${verifiedFacts} two-source verified · ${conflictFacts} conflicting · ${facts.length} total facts`}
              noPadding
            >
              {facts.length === 0 ? (
                <div className="p-6">
                  <EmptyState
                    title="No facts recorded yet"
                    description="Run enrichment on this company to populate the verifiable fact ledger."
                  />
                </div>
              ) : (
                <Table caption="Company facts">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Field</TableHead>
                      <TableHead>Observed Value</TableHead>
                      <TableHead>Verification</TableHead>
                      <TableHead align="right">Confidence</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {facts.map((fact) => (
                      <TableRow key={fact.id}>
                        <TableCell>
                          <span className="font-mono text-xs font-medium text-ink">
                            {fact.field_name}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span className="text-xs text-ink">{fact.field_value}</span>
                        </TableCell>
                        <TableCell>
                          <StatusPill status={fact.status} />
                        </TableCell>
                        <TableCell align="right">
                          <span className="font-mono text-xs text-ink-muted">
                            {fact.confidence}%
                          </span>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </Panel>
          ) : null}

          {activeTab === 'activity' ? (
            <>
              <Panel
                title="Log Call Outcome"
                description="Record real sales call outcomes for this account without triggering any automated outreach."
              >
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-1.5">
                    {CALL_OUTCOMES.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setCallOutcome(opt.value)}
                        className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors cursor-pointer ${
                          callOutcome === opt.value
                            ? 'border-accent-600 bg-accent-600 text-white'
                            : 'border-line bg-surface text-ink-muted hover:bg-surface-muted'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <textarea
                    rows={3}
                    value={callNotes}
                    onChange={(e) => setCallNotes(e.target.value)}
                    placeholder="Key takeaways, objections, or next steps from the conversation…"
                    className="block w-full rounded-lg border border-line-strong bg-surface p-3 text-xs text-ink placeholder:text-ink-subtle focus:border-accent-600 focus:outline-none focus:ring-2 focus:ring-accent-600/15"
                  />
                  <div className="flex justify-end">
                    <Button
                      variant="primary"
                      size="sm"
                      loading={loggingCall}
                      onClick={() => void handleLogCall()}
                    >
                      Save call note
                    </Button>
                  </div>
                </div>
              </Panel>

              <Panel title="Activity & Call History">
                {(company.call_notes?.length ?? 0) === 0 &&
                (company.outreach_events?.length ?? 0) === 0 ? (
                  <p className="text-xs text-ink-subtle">No call notes or events logged yet.</p>
                ) : (
                  <ul className="space-y-3">
                    {(company.call_notes ?? []).map((note) => (
                      <li
                        key={`note-${note.id}`}
                        className="rounded-lg border border-line bg-surface-muted/60 p-3.5 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <Badge color="accent">{note.outcome.replace('_', ' ')}</Badge>
                          <span className="text-[11px] text-ink-subtle">
                            {formatDateTime(note.created_at)}
                          </span>
                        </div>
                        <p className="mt-2 text-ink">{note.notes}</p>
                      </li>
                    ))}
                    {(company.outreach_events ?? []).map((ev) => (
                      <li
                        key={`ev-${ev.id}`}
                        className="rounded-lg border border-line bg-surface p-3.5 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-ink">
                            {ev.event_type.replace(/_/g, ' ')} ({ev.channel})
                          </span>
                          <span className="text-[11px] text-ink-subtle">
                            {formatDateTime(ev.occurred_at)}
                          </span>
                        </div>
                        {typeof ev.meta?.note === 'string' ? (
                          <p className="mt-1 text-ink-muted">{ev.meta.note}</p>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                )}
              </Panel>
            </>
          ) : null}
        </div>

        {/* Right 4 columns — Persistent Score, Compliance & Cited Sources Rail */}
        <div className="space-y-5 lg:col-span-4">
          {/* Fit vs Confidence Breakdown */}
          <Panel title="Score Breakdown" description="Target fit, evidence confidence, and safety stay separate.">
            <div className="space-y-4">
              <div>
                <div className="mb-1 flex items-center justify-between text-xs">
                  <span className="font-medium text-ink">ICP Target Fit</span>
                  <span className="font-bold text-ink">{company.lead_fit_score ?? 0}/100</span>
                </div>
                <ScoreBar value={company.lead_fit_score ?? 0} />
              </div>
              <div>
                <div className="mb-1 flex items-center justify-between text-xs">
                  <span className="font-medium text-ink">Evidence Confidence</span>
                  <span className="font-bold text-ink">{company.evidence_confidence ?? 0}%</span>
                </div>
                <ScoreBar value={company.evidence_confidence ?? 0} tone="accent" />
              </div>

              {factors.length > 0 ? (
                <div className="space-y-2 border-t border-line pt-3">
                  {factors.map((f, idx) => (
                    <div key={idx} className="flex items-start justify-between gap-2 text-xs">
                      <span className="text-ink-muted">{f.name}</span>
                      <span className="shrink-0 font-mono font-semibold text-ink">
                        +{f.earned}/{f.max}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </Panel>

          {/* Safety & Compliance Gate */}
          <Panel title="Safety & Compliance">
            <div className="space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-ink-muted">Dry-run gate</span>
                <span className="inline-flex items-center gap-1 font-semibold text-warn">
                  <Lock className="h-3 w-3" /> Enforced
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-ink-muted">Safety status</span>
                <StatusPill status={company.safety_status} />
              </div>
              <div className="flex items-center justify-between">
                <span className="text-ink-muted">Jurisdiction</span>
                <span className="font-medium text-ink">{privacyLabel}</span>
              </div>
              {conflictFacts > 0 ? (
                <div className="mt-2 flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-bg p-2.5 text-warn">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <div>
                    <p className="font-semibold">{conflictFacts} conflicting fact(s)</p>
                    <Link to="/review" className="underline">
                      Resolve in Review Queue
                    </Link>
                  </div>
                </div>
              ) : (
                <div className="mt-2 flex items-center gap-1.5 text-ok">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>No unresolved data conflicts</span>
                </div>
              )}
            </div>
          </Panel>

          {/* Interactive Cited Sources Inspector */}
          <Panel
            title={`Retrieved Sources (${company.sources?.length ?? 0})`}
            description="Every external fact preserves its provider, URL, and timestamp."
          >
            {(company.sources ?? []).length === 0 ? (
              <p className="text-xs text-ink-subtle">No source records stored yet.</p>
            ) : (
              <ul className="max-h-[420px] space-y-2 overflow-y-auto pr-1">
                {(company.sources ?? []).map((sr) => {
                  const highlighted = highlightedSourceId === sr.id;
                  return (
                    <li
                      key={sr.id}
                      className={`rounded-lg border p-3 text-xs transition-all ${
                        highlighted
                          ? 'border-accent-600 bg-accent-50 ring-2 ring-accent-600/20'
                          : 'border-line bg-surface-muted/50'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[11px] font-semibold text-ink">
                          #{sr.id} · {sr.provider}
                        </span>
                        <StatusPill status={sr.status} dot={false} />
                      </div>
                      {sr.source_url ? (
                        <a
                          href={sr.source_url}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-1 flex items-center gap-1 truncate text-[11px] text-accent-600 hover:underline"
                        >
                          <FileCheck2 className="h-3 w-3 shrink-0" />
                          <span className="truncate">{sr.source_url}</span>
                        </a>
                      ) : null}
                      <p className="mt-1 text-[10px] text-ink-subtle">
                        {formatDateTime(sr.retrieved_at)}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}
