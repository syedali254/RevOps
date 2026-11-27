import { AlertTriangle, Check, ExternalLink, X } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { api } from '../lib/api';
import type { CompanyListItem, Fact } from '../lib/types';
import { useAsync } from '../hooks/useAsync';
import { formatDate, getQualificationLabel } from '../lib/format';
import {
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
  Table,
  TD,
  TH,
} from '../components/ui';

export function ReviewQueuePage() {
  const [tab, setTab] = useState<'leads' | 'conflicts'>('leads');
  const leadsState = useAsync(() => api.listCompaniesNeedingReview(), []);
  const conflictsState = useAsync(() => api.listConflicts(), []);
  const [busyId, setBusyId] = useState<number | null>(null);

  async function handleQuickApprove(companyId: number) {
    setBusyId(companyId);
    try {
      await api.approveCompany(companyId);
      leadsState.reload();
    } finally {
      setBusyId(null);
    }
  }

  async function handleQuickReject(companyId: number) {
    setBusyId(companyId);
    try {
      await api.rejectCompany(companyId);
      leadsState.reload();
    } finally {
      setBusyId(null);
    }
  }

  async function handleResolveConflict(factId: number, chosenValue: string | null, keepUnknown = false) {
    setBusyId(factId);
    try {
      await api.resolveFact(factId, {
        chosen_value: chosenValue,
        keep_unknown: keepUnknown,
        reviewer_note: keepUnknown
          ? 'Marked unknown in Review Queue'
          : `Confirmed "${chosenValue}" in Review Queue`,
      });
      conflictsState.reload();
      leadsState.reload();
    } finally {
      setBusyId(null);
    }
  }

  const leads = leadsState.data ?? [];
  const conflicts = conflictsState.data ?? [];

  return (
    <>
      <PageHeader
        title="Review Queue"
        description="Human-in-the-loop triage for uncertain leads, draft approvals, and multi-source factual conflicts."
        actions={
          <Button
            variant="secondary"
            onClick={() => {
              leadsState.reload();
              conflictsState.reload();
            }}
          >
            Refresh
          </Button>
        }
      />

      <div className="mb-5 flex items-center gap-2">
        <button
          type="button"
          onClick={() => setTab('leads')}
          className={`rounded-md border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
            tab === 'leads'
              ? 'border-accent-600 bg-accent-600 text-white'
              : 'border-line bg-surface text-ink-muted hover:bg-surface-muted'
          }`}
        >
          Pending Review & Approval ({leads.length})
        </button>
        <button
          type="button"
          onClick={() => setTab('conflicts')}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
            tab === 'conflicts'
              ? 'border-accent-600 bg-accent-600 text-white'
              : 'border-line bg-surface text-ink-muted hover:bg-surface-muted'
          }`}
        >
          <AlertTriangle className="h-3.5 w-3.5" />
          Source Conflicts ({conflicts.length})
        </button>
      </div>

      {tab === 'leads' ? (
        <>
          {leadsState.loading ? <LoadingState label="Loading review queue…" /> : null}
          {leadsState.error ? <ErrorState message={leadsState.error} onRetry={leadsState.reload} /> : null}

          {!leadsState.loading && !leadsState.error && leads.length === 0 ? (
            <EmptyState
              title="No accounts awaiting review"
              description="All discovered accounts have been triaged or approved."
            />
          ) : null}

          {!leadsState.loading && !leadsState.error && leads.length > 0 ? (
            <Table caption="Companies awaiting human review">
              <thead>
                <tr>
                  <TH>Company</TH>
                  <TH align="right">Fit</TH>
                  <TH align="right">Conf.</TH>
                  <TH>Status</TH>
                  <TH>Reason for Review</TH>
                  <TH>Added</TH>
                  <TH align="right">Actions</TH>
                </tr>
              </thead>
              <tbody>
                {leads.map((company: CompanyListItem) => (
                  <tr key={company.id} className="hover:bg-surface-muted">
                    <TD className="font-medium text-ink">
                      <Link to={`/review/${company.id}`} className="hover:text-accent-600">
                        {company.canonical_name}
                      </Link>
                      {company.website_domain ? (
                        <p className="font-mono text-[11px] text-ink-subtle">{company.website_domain}</p>
                      ) : null}
                    </TD>
                    <TD align="right" className="font-mono tabular-nums">
                      {company.lead_fit_score !== null ? company.lead_fit_score : '—'}
                    </TD>
                    <TD align="right" className="font-mono tabular-nums text-xs">
                      {company.evidence_confidence !== null ? `${company.evidence_confidence}%` : '—'}
                    </TD>
                    <TD>
                      <StatusPill
                        status={company.qualification_status}
                        label={getQualificationLabel(company.qualification_status)}
                      />
                    </TD>
                    <TD className="max-w-sm text-xs text-ink-muted">
                      {company.review_reason || company.qualification_reason || 'Pending human approval'}
                    </TD>
                    <TD className="whitespace-nowrap text-xs">{formatDate(company.created_at)}</TD>
                    <TD align="right">
                      <div className="flex items-center justify-end gap-1.5">
                        <Link
                          to={`/review/${company.id}`}
                          className="rounded border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-muted"
                        >
                          Inspect
                        </Link>
                        <Button
                          size="sm"
                          variant="primary"
                          loading={busyId === company.id}
                          onClick={() => void handleQuickApprove(company.id)}
                        >
                          <Check className="h-3 w-3" />
                          Approve
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={busyId === company.id}
                          onClick={() => void handleQuickReject(company.id)}
                        >
                          <X className="h-3 w-3" />
                        </Button>
                      </div>
                    </TD>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : null}
        </>
      ) : (
        <>
          {conflictsState.loading ? <LoadingState label="Loading conflicts…" /> : null}
          {conflictsState.error ? (
            <ErrorState message={conflictsState.error} onRetry={conflictsState.reload} />
          ) : null}

          {!conflictsState.loading && !conflictsState.error && conflicts.length === 0 ? (
            <EmptyState
              title="No unresolved factual conflicts"
              description="When two independent sources disagree on headcount, country, or identity, both values appear here for human resolution."
            />
          ) : null}

          <div className="space-y-4">
            {conflicts.map((fact: Fact) => (
              <Panel
                key={fact.id}
                title={`Conflict on "${fact.field_name}" — Company #${fact.company_id}`}
                description="Choose the authoritative value backed by evidence, or leave it unknown."
                actions={
                  <Link
                    to={`/review/${fact.company_id}`}
                    className="text-xs font-medium text-accent-600 hover:underline"
                  >
                    Open full dossier
                  </Link>
                }
              >
                <div className="grid gap-3 md:grid-cols-2">
                  {fact.conflicting_values.map((option, idx) => (
                    <div
                      key={`${fact.id}-${idx}`}
                      className="flex flex-col justify-between rounded-md border border-line bg-surface-muted p-3.5"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-xs font-semibold uppercase text-ink-subtle">
                            {option.provider}
                          </span>
                          {option.source_url ? (
                            <a
                              href={option.source_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 text-[11px] text-accent-600 hover:underline"
                            >
                              Source <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : null}
                        </div>
                        <p className="mt-2 text-base font-semibold text-ink">{option.value}</p>
                        {option.excerpt ? (
                          <p className="mt-1 text-xs text-ink-muted">{option.excerpt}</p>
                        ) : null}
                      </div>
                      <div className="mt-3">
                        <Button
                          size="sm"
                          variant="primary"
                          loading={busyId === fact.id}
                          onClick={() => void handleResolveConflict(fact.id, option.value, false)}
                        >
                          Accept "{option.value}"
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-3 flex justify-end">
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={busyId === fact.id}
                    onClick={() => void handleResolveConflict(fact.id, null, true)}
                  >
                    Keep Unknown
                  </Button>
                </div>
              </Panel>
            ))}
          </div>
        </>
      )}
    </>
  );
}
