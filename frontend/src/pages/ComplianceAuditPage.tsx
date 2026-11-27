import { Ban, Check, Database, ShieldCheck, Trash2, X } from 'lucide-react';
import { useState, type FormEvent } from 'react';

import { api, ApiError } from '../lib/api';
import { useAsync } from '../hooks/useAsync';
import { formatDateTime, toExternalUrl } from '../lib/format';
import {
  Button,
  EmptyState,
  ErrorState,
  Field,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
  Table,
  TD,
  TH,
  inputClass,
} from '../components/ui';

export function ComplianceAuditPage() {
  const [tab, setTab] = useState<'dnc' | 'audit' | 'crm'>('dnc');

  const dncState = useAsync(() => api.listSuppression(), []);
  const auditState = useAsync(() => api.getAuditReport(), []);
  const crmState = useAsync(() => api.listCrmOutbox(), []);

  const [entityType, setEntityType] = useState<'domain' | 'email' | 'phone' | 'company'>('domain');
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('Do Not Contact — explicit exclusion');
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [busyFactId, setBusyFactId] = useState<number | null>(null);

  async function handleAddSuppression(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    if (!value.trim()) {
      setFormError('Enter a domain, email, phone number, or company name.');
      return;
    }
    setSubmitting(true);
    try {
      await api.addSuppression({ entity_type: entityType, value: value.trim(), reason: reason.trim() });
      setValue('');
      dncState.reload();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRemoveDnc(id: number) {
    await api.removeSuppression(id);
    dncState.reload();
  }

  async function handleAuditVerdict(factId: number, verdict: 'correct' | 'incorrect' | 'uncertain') {
    setBusyFactId(factId);
    try {
      await api.submitAuditVerdict(factId, { verdict });
      auditState.reload();
    } finally {
      setBusyFactId(null);
    }
  }

  const audit = auditState.data;

  return (
    <>
      <PageHeader
        title="Compliance, Global DNC & 90% Accuracy Audit"
        description="Shared cross-channel Do-Not-Contact enforcement, manual verified-fact accuracy auditing, and CRM outbox inspection."
      />

      <div className="mb-5 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setTab('dnc')}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3.5 py-1.5 text-xs font-semibold ${
            tab === 'dnc'
              ? 'border-accent-600 bg-accent-600 text-white'
              : 'border-line bg-surface text-ink-muted hover:bg-surface-muted'
          }`}
        >
          <Ban className="h-3.5 w-3.5" />
          Global Suppression / DNC ({dncState.data?.length ?? 0})
        </button>
        <button
          type="button"
          onClick={() => setTab('audit')}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3.5 py-1.5 text-xs font-semibold ${
            tab === 'audit'
              ? 'border-accent-600 bg-accent-600 text-white'
              : 'border-line bg-surface text-ink-muted hover:bg-surface-muted'
          }`}
        >
          <ShieldCheck className="h-3.5 w-3.5" />
          90% Accuracy Audit Workbench
        </button>
        <button
          type="button"
          onClick={() => setTab('crm')}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3.5 py-1.5 text-xs font-semibold ${
            tab === 'crm'
              ? 'border-accent-600 bg-accent-600 text-white'
              : 'border-line bg-surface text-ink-muted hover:bg-surface-muted'
          }`}
        >
          <Database className="h-3.5 w-3.5" />
          CRM Sync Outbox ({crmState.data?.length ?? 0})
        </button>
      </div>

      {tab === 'dnc' ? (
        <div className="space-y-5">
          <Panel
            title="Add Global Suppression Entry"
            description="Any domain, email, phone, or company added here is immediately blocked across Email, LinkedIn, Phone, SMS, and Contact Forms."
          >
            <form onSubmit={handleAddSuppression} className="grid gap-4 md:grid-cols-4">
              <Field label="Identifier Type" htmlFor="dnc-type">
                <select
                  id="dnc-type"
                  className={inputClass}
                  value={entityType}
                  onChange={(e) => setEntityType(e.target.value as 'domain' | 'email' | 'phone' | 'company')}
                >
                  <option value="domain">Domain</option>
                  <option value="email">Email</option>
                  <option value="phone">Phone</option>
                  <option value="company">Company Name</option>
                </select>
              </Field>
              <Field label="Value" htmlFor="dnc-value" required>
                <input
                  id="dnc-value"
                  className={inputClass}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  placeholder="competitor.com"
                />
              </Field>
              <Field label="Reason" htmlFor="dnc-reason">
                <input
                  id="dnc-reason"
                  className={inputClass}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </Field>
              <div className="flex items-end">
                <Button type="submit" variant="primary" loading={submitting} className="w-full">
                  Add to DNC List
                </Button>
              </div>
              {formError ? (
                <p className="text-xs text-danger md:col-span-4">{formError}</p>
              ) : null}
            </form>
          </Panel>

          {dncState.loading ? <LoadingState label="Loading suppression list…" /> : null}
          {dncState.error ? <ErrorState message={dncState.error} onRetry={dncState.reload} /> : null}

          {!dncState.loading && !dncState.error && (dncState.data?.length ?? 0) === 0 ? (
            <EmptyState
              title="Suppression list is empty"
              description="Add existing clients, competitors, or opted-out contacts above. Caller Cockpit 'Do Not Contact' outcomes also land here automatically."
            />
          ) : null}

          {!dncState.loading && !dncState.error && dncState.data && dncState.data.length > 0 ? (
            <Table caption="Global Do-Not-Contact suppression entries">
              <thead>
                <tr>
                  <TH>Type</TH>
                  <TH>Normalized Value</TH>
                  <TH>Reason</TH>
                  <TH>Source</TH>
                  <TH>Added</TH>
                  <TH align="right">Action</TH>
                </tr>
              </thead>
              <tbody>
                {dncState.data.map((entry) => (
                  <tr key={entry.id} className="hover:bg-surface-muted">
                    <TD className="font-mono text-xs uppercase text-ink-subtle">{entry.entity_type}</TD>
                    <TD className="font-mono text-xs font-semibold text-danger">{entry.normalized_value}</TD>
                    <TD className="text-xs text-ink-muted">{entry.reason}</TD>
                    <TD className="text-xs">{entry.source}</TD>
                    <TD className="whitespace-nowrap text-xs">{formatDateTime(entry.created_at)}</TD>
                    <TD align="right">
                      <button
                        type="button"
                        onClick={() => void handleRemoveDnc(entry.id)}
                        className="rounded p-1 text-ink-subtle hover:bg-danger-bg hover:text-danger"
                        title="Remove entry"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </TD>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : null}
        </div>
      ) : null}

      {tab === 'audit' ? (
        <div className="space-y-5">
          {auditState.loading ? <LoadingState label="Loading accuracy audit…" /> : null}
          {auditState.error ? <ErrorState message={auditState.error} onRetry={auditState.reload} /> : null}
          {audit ? (
            <>
              <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                <div className="rounded-lg border border-line bg-surface p-4">
                  <p className="text-xs uppercase text-ink-subtle">Measured Accuracy</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-ink">
                    {audit.measured_accuracy_pct !== null ? `${audit.measured_accuracy_pct}%` : 'Not audited'}
                  </p>
                  <p className="mt-1 text-xs text-ink-subtle">Guideline target: ≥ {audit.target_accuracy_pct}%</p>
                </div>
                <div className="rounded-lg border border-line bg-surface p-4">
                  <p className="text-xs uppercase text-ink-subtle">Manually Reviewed</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-ink">{audit.reviewed_count}</p>
                  <p className="mt-1 text-xs text-ink-subtle">Sample facts inspected</p>
                </div>
                <div className="rounded-lg border border-line bg-surface p-4">
                  <p className="text-xs uppercase text-ink-subtle">Confirmed Correct</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-ok">{audit.correct_count}</p>
                </div>
                <div className="rounded-lg border border-line bg-surface p-4">
                  <p className="text-xs uppercase text-ink-subtle">Incorrect / Uncertain</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-warn">
                    {audit.incorrect_count} / {audit.uncertain_count}
                  </p>
                </div>
              </div>

              {audit.items.length === 0 ? (
                <EmptyState
                  title="No verified facts to audit yet"
                  description="Run a campaign pipeline to populate verified facts, then spot-check them here to measure real accuracy."
                />
              ) : (
                <Table caption="Manual accuracy audit sample">
                  <thead>
                    <tr>
                      <TH>Company</TH>
                      <TH>Attribute & Claimed Value</TH>
                      <TH>Status</TH>
                      <TH>Proof Sources</TH>
                      <TH align="right">Human Verdict</TH>
                    </tr>
                  </thead>
                  <tbody>
                    {audit.items.map((item) => (
                      <tr key={item.fact_id} className="hover:bg-surface-muted">
                        <TD className="font-medium text-ink">{item.company_name}</TD>
                        <TD className="text-xs">
                          <span className="font-mono text-ink-subtle">{item.field_name}:</span>{' '}
                          <span className="font-medium text-ink">{item.field_value}</span>
                        </TD>
                        <TD>
                          <StatusPill status={item.status} />
                        </TD>
                        <TD className="text-xs">
                          <div className="flex flex-wrap gap-2">
                            {item.sources.map((s, idx) =>
                              s.source_url ? (
                                <a
                                  key={idx}
                                  href={toExternalUrl(s.source_url)}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-accent-600 hover:underline"
                                >
                                  {s.provider}
                                </a>
                              ) : (
                                <span key={idx} className="text-ink-subtle">{s.provider}</span>
                              ),
                            )}
                          </div>
                        </TD>
                        <TD align="right">
                          <div className="flex items-center justify-end gap-1">
                            <Button
                              size="sm"
                              variant={item.verdict === 'correct' ? 'primary' : 'secondary'}
                              loading={busyFactId === item.fact_id}
                              onClick={() => void handleAuditVerdict(item.fact_id, 'correct')}
                            >
                              <Check className="h-3 w-3" />
                              Correct
                            </Button>
                            <Button
                              size="sm"
                              variant={item.verdict === 'incorrect' ? 'primary' : 'ghost'}
                              loading={busyFactId === item.fact_id}
                              onClick={() => void handleAuditVerdict(item.fact_id, 'incorrect')}
                            >
                              <X className="h-3 w-3" />
                              Wrong
                            </Button>
                          </div>
                        </TD>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
            </>
          ) : null}
        </div>
      ) : null}

      {tab === 'crm' ? (
        <Panel
          title="CRM Hand-Off Outbox (GoHighLevel Adapter)"
          description="Approved accounts and call outcomes are queued locally as structured sync payloads. Status stays 'queued_unconfigured' until live CRM credentials are added."
        >
          {crmState.loading ? <LoadingState label="Loading CRM outbox…" /> : null}
          {!crmState.loading && (crmState.data?.length ?? 0) === 0 ? (
            <EmptyState
              title="No CRM sync items queued"
              description="Approve a lead or log a call outcome from the Caller Cockpit to inspect its structured CRM hand-off payload here."
            />
          ) : null}
          {!crmState.loading && crmState.data && crmState.data.length > 0 ? (
            <Table caption="Queued CRM sync items">
              <thead>
                <tr>
                  <TH>ID</TH>
                  <TH>Target CRM</TH>
                  <TH>Event</TH>
                  <TH>Account</TH>
                  <TH>Status</TH>
                  <TH>Queued At</TH>
                </tr>
              </thead>
              <tbody>
                {crmState.data.map((item) => (
                  <tr key={item.id} className="hover:bg-surface-muted">
                    <TD className="font-mono text-xs">#{item.id}</TD>
                    <TD className="text-xs font-medium text-ink">{item.crm_target}</TD>
                    <TD className="font-mono text-xs">{item.event_type}</TD>
                    <TD className="text-xs font-medium text-ink">
                      {String(item.payload.canonical_name ?? `Company #${item.company_id}`)}
                    </TD>
                    <TD>
                      <StatusPill status="not_configured" label={item.status} />
                    </TD>
                    <TD className="whitespace-nowrap text-xs">{formatDateTime(item.created_at)}</TD>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : null}
        </Panel>
      ) : null}
    </>
  );
}
