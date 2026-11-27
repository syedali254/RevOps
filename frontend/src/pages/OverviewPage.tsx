import { ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';

import { api } from '../lib/api';
import { useAsync } from '../hooks/useAsync';
import { formatDateTime, statusLabel } from '../lib/format';
import type { WorkflowRun } from '../lib/types';
import {
  Button,
  ErrorState,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
  Table,
  TD,
  TH,
  TestTag,
} from '../components/ui';

function Stat({
  label,
  value,
  note,
  tone,
}: {
  label: string;
  value: string | number;
  note?: string;
  tone?: 'ok' | 'warn' | 'danger';
}) {
  const valueTone =
    tone === 'ok'
      ? 'text-ok'
      : tone === 'warn'
        ? 'text-warn'
        : tone === 'danger'
          ? 'text-danger'
          : 'text-ink';
  return (
    <div className="rounded-xl border border-line bg-surface px-5 py-4 shadow-xs">
      <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-subtle">{label}</p>
      <p className={`mt-2 text-2xl font-bold tabular-nums leading-none ${valueTone}`}>{value}</p>
      {note ? <p className="mt-2 text-xs text-ink-subtle">{note}</p> : null}
    </div>
  );
}

function RecentRuns({ runs }: { runs: WorkflowRun[] }) {
  if (runs.length === 0) {
    return (
      <p className="text-sm text-ink-muted">
        No workflow runs yet. Pick a 1-click industry preset on{' '}
        <Link to="/campaigns" className="font-medium text-accent-600 hover:underline">
          Campaigns
        </Link>{' '}
        to launch a live pipeline.
      </p>
    );
  }

  return (
    <ul className="divide-y divide-line">
      {runs.map((run) => (
        <li key={run.id} className="flex items-center justify-between gap-4 py-3 first:pt-0 last:pb-0">
          <div className="min-w-0">
            <Link
              to={run.run_type === 'discovery' ? `/discovery/${run.id}` : `/runs/${run.id}`}
              className="block truncate text-sm font-medium text-ink hover:text-accent-600"
            >
              Run #{run.id} ·{' '}
              {run.company_name ??
                (run.run_type === 'full_pipeline'
                  ? 'Full campaign pipeline'
                  : run.run_type === 'discovery'
                    ? 'Multi-source discovery'
                    : 'Unknown company')}
            </Link>
            <p className="mt-0.5 truncate text-xs text-ink-subtle">
              {run.campaign_name ?? 'Unknown campaign'} · {formatDateTime(run.started_at)}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {run.is_test_run ? <TestTag /> : null}
            <StatusPill status={run.status} />
          </div>
        </li>
      ))}
    </ul>
  );
}

export function OverviewPage() {
  const { data, loading, error, reload } = useAsync(() => api.overview(), []);

  if (loading) return <LoadingState label="Loading overview…" />;
  if (error || !data) return <ErrorState message={error ?? 'No data returned.'} onRetry={reload} />;

  const { counts, safety, sources, recent_runs, next_actions, usage } = data;
  const reviewCount = counts.runs_by_status.needs_review ?? 0;
  const failedCount = counts.runs_by_status.failed ?? 0;

  return (
    <>
      <PageHeader
        title="Overview"
        description="Live pipeline telemetry from the local database. Every metric, score, and source check is backed by real persisted records."
        actions={
          <Link to="/campaigns">
            <Button variant="primary">Launch campaign</Button>
          </Link>
        }
      />

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
        <Stat label="Campaigns" value={counts.campaigns} note="Saved ICP profiles" />
        <Stat
          label="Companies"
          value={counts.companies}
          note={`${counts.test_companies} test · ${counts.retrieved_companies} retrieved`}
        />
        <Stat
          label="Call-ready leads"
          value={counts.call_ready_companies ?? 0}
          note={`${counts.qualified_companies ?? 0} qualified · ${counts.approved_companies ?? 0} approved`}
          tone={(counts.call_ready_companies ?? 0) > 0 ? 'ok' : undefined}
        />
        <Stat
          label="Needs attention"
          value={reviewCount + failedCount}
          note={`${reviewCount} in review · ${failedCount} failed`}
          tone={reviewCount + failedCount > 0 ? 'warn' : undefined}
        />
      </div>

      {/* Pipeline Funnel Strip */}
      <Panel
        title="Sales Intelligence Funnel"
        description="Accounts advance only after evidence corroboration, deterministic scoring, and human approval."
        className="mt-5"
        actions={
          <Link to="/leads" className="inline-flex items-center gap-1 text-xs font-medium text-accent-600 hover:underline">
            Open Lead Workspace <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        }
      >
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {[
            { label: 'Total Accounts', val: counts.companies, to: '/leads' },
            { label: 'Qualified', val: counts.qualified_companies ?? 0, to: '/leads?status=qualified', tone: 'text-ok' },
            { label: 'In Review', val: counts.needs_review_companies ?? 0, to: '/review', tone: 'text-warn' },
            { label: 'Approved', val: counts.approved_companies ?? 0, to: '/leads?status=call_ready', tone: 'text-accent-600' },
            { label: 'Call Ready', val: counts.call_ready_companies ?? 0, to: '/leads?status=call_ready', tone: 'text-ok' },
            { label: 'DNC Blocked', val: counts.blocked_companies ?? 0, to: '/compliance', tone: 'text-danger' },
          ].map((stage) => (
            <Link
              key={stage.label}
              to={stage.to}
              className="rounded-md border border-line bg-surface-muted px-3.5 py-3 transition-colors hover:border-accent-500/40 hover:bg-surface"
            >
              <p className="text-[11px] font-medium uppercase tracking-wide text-ink-subtle">{stage.label}</p>
              <p className={`mt-1 text-xl font-semibold tabular-nums ${stage.tone ?? 'text-ink'}`}>
                {stage.val}
              </p>
            </Link>
          ))}
        </div>
      </Panel>

      <div className="mt-5 grid gap-5 lg:grid-cols-3">
        <Panel
          title="Recent workflow activity"
          description="LangGraph executions, newest first"
          className="lg:col-span-2"
        >
          <RecentRuns runs={recent_runs} />
        </Panel>

        <div className="space-y-5">
          <Panel title="Next actions">
            <ul className="space-y-2.5 text-sm text-ink-muted">
              {next_actions.map((action) => (
                <li key={action} className="flex gap-2.5">
                  <span
                    aria-hidden="true"
                    className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-accent-600"
                  />
                  <span>{action}</span>
                </li>
              ))}
            </ul>
          </Panel>

          <Panel title="Safety status">
            <dl className="space-y-2.5 text-sm">
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted">Mode</dt>
                <dd>
                  <StatusPill
                    tone={safety.dry_run ? 'warn' : 'danger'}
                    label={safety.dry_run ? 'Dry run' : 'LIVE'}
                  />
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted">Messages sent</dt>
                <dd className="font-medium tabular-nums text-ink">{safety.messages_sent}</dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted">Send implemented</dt>
                <dd className="font-medium text-ink">
                  {safety.send_implemented ? 'Yes' : 'No — blocked in code'}
                </dd>
              </div>
              {usage ? (
                <>
                  <div className="flex items-center justify-between gap-3 border-t border-line pt-2.5">
                    <dt className="text-ink-muted">Free-tier spend</dt>
                    <dd className="font-mono text-xs font-semibold text-ok">
                      $0.00 (est. scale ${usage.projected_scale_cost_usd.toFixed(4)})
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <dt className="text-ink-muted">AI & HTTP cache</dt>
                    <dd className="font-mono text-xs text-ink">
                      {usage.ai_calls_total} AI ({usage.ai_calls_cached} cached) · {usage.http_cache.active_entries} cached HTTP
                    </dd>
                  </div>
                </>
              ) : null}
            </dl>
            <p className="mt-3 border-t border-line pt-3 text-xs leading-relaxed text-ink-subtle">
              {safety.detail}
            </p>
          </Panel>
        </div>
      </div>

      <Panel
        title="Source health"
        description="Zero-cost public datasets, entity-filtered search, DNS/RDAP fingerprinting, and 5-ATS job boards."
        className="mt-5"
      >
        <Table caption="Source connector health">
          <thead>
            <tr>
              <TH>Source</TH>
              <TH>Role</TH>
              <TH>Provider</TH>
              <TH>Status</TH>
              <TH>Notes</TH>
            </tr>
          </thead>
          <tbody>
            {sources.map((source) => (
              <tr key={source.key} className="hover:bg-surface-muted">
                <TD className="font-medium text-ink">{source.label}</TD>
                <TD className="capitalize">{source.role}</TD>
                <TD className="text-xs">{source.provider ?? '—'}</TD>
                <TD>
                  <StatusPill status={source.status} />
                </TD>
                <TD className="text-xs text-ink-muted">{source.detail}</TD>
              </tr>
            ))}
          </tbody>
        </Table>
      </Panel>

      <p className="mt-5 text-xs text-ink-subtle">
        Data generated at {formatDateTime(data.generated_at)} ·{' '}
        <button
          type="button"
          onClick={reload}
          className="font-medium text-accent-600 hover:underline"
        >
          Refresh
        </button>
        {reviewCount > 0 ? ` · ${statusLabel('needs_review')} runs are blocked until reviewed` : ''}
        {failedCount > 0 && reviewCount === 0 ? ` · ${statusLabel('failed')} runs need inspection` : ''}
      </p>
    </>
  );
}
