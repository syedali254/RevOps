/** Pure presentation helpers. Kept free of React and of network access. */

import type { CampaignSettings } from './types';

export type Tone = 'ok' | 'warn' | 'danger' | 'neutral' | 'muted';

const STATUS_TONE: Record<string, Tone> = {
  completed: 'ok',
  qualified: 'ok',
  call_ready: 'ok',
  dry_run_ready: 'ok',
  verified: 'ok',
  approved: 'ok',
  configured: 'ok',
  needs_review: 'warn',
  needs_human_review: 'warn',
  conflicting: 'warn',
  supported: 'neutral',
  running: 'neutral',
  enriching: 'neutral',
  rejected: 'neutral',
  failed: 'danger',
  failed_permanent: 'danger',
  blocked: 'danger',
  blocked_dnc: 'danger',
  ok: 'ok',
  held_for_review: 'warn',
  success_with_results: 'ok',
  success_empty: 'muted',
  not_configured: 'muted',
  unsupported: 'muted',
  failed_permanent_source: 'danger',
};

const STATUS_LABEL: Record<string, string> = {
  completed: 'Completed',
  qualified: 'Qualified',
  call_ready: 'Call ready',
  dry_run_ready: 'Dry-run ready',
  verified: '2-source verified',
  supported: 'Supported',
  conflicting: 'Conflict',
  approved: 'Approved',
  configured: 'Live',
  needs_review: 'Needs review',
  needs_human_review: 'Needs human review',
  running: 'Running',
  enriching: 'Enriching',
  rejected: 'Rejected',
  failed: 'Failed',
  failed_permanent: 'Failed (permanent)',
  blocked: 'Blocked',
  blocked_dnc: 'DNC blocked',
  ok: 'OK',
  held_for_review: 'Held for review',
  success_with_results: 'Results returned',
  success_empty: 'No results',
  not_configured: 'Not configured',
  unsupported: 'Unsupported',
};

export function statusTone(status: string | null | undefined): Tone {
  if (!status) return 'muted';
  return STATUS_TONE[status] ?? 'muted';
}

export function statusLabel(status: string | null | undefined): string {
  if (!status) return 'Unknown';
  return STATUS_LABEL[status] ?? status.replace(/_/g, ' ');
}

export function outcomeLabel(outcome: string | null | undefined): string {
  switch (outcome) {
    case 'continue':
      return 'Continue';
    case 'needs_human_review':
      return 'Needs human review';
    case 'stopped_after_error':
      return 'Stopped after error';
    case 'rejected':
      return 'Rejected';
    case null:
    case undefined:
      return '—';
    default:
      return outcome;
  }
}

export function outcomeTone(outcome: string | null | undefined): Tone {
  switch (outcome) {
    case 'continue':
      return 'ok';
    case 'needs_human_review':
      return 'warn';
    case 'stopped_after_error':
      return 'danger';
    case 'rejected':
      return 'neutral';
    default:
      return 'neutral';
  }
}

const DATE_FMT = new Intl.DateTimeFormat('en-US', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

const TIME_FMT = new Intl.DateTimeFormat('en-US', {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return `${DATE_FMT.format(date)} · ${TIME_FMT.format(date)}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return DATE_FMT.format(date);
}

/** Duration in seconds between two ISO timestamps, e.g. "0.42s". */
export function formatDuration(started: string, finished: string | null | undefined): string {
  if (!finished) return '—';
  const from = new Date(started).getTime();
  const to = new Date(finished).getTime();
  if (Number.isNaN(from) || Number.isNaN(to) || to < from) return '—';
  const seconds = (to - from) / 1000;
  if (seconds < 0.01) return '<0.01s';
  if (seconds < 10) return `${seconds.toFixed(2)}s`;
  if (seconds < 60) return `${Math.round(seconds)}s`;
  return `${Math.round(seconds / 60)}m ${Math.round(seconds % 60)}s`;
}

/** One-line summary of a campaign's target settings. */
export function summarizeSettings(settings: CampaignSettings | undefined): string {
  if (!settings) return '—';
  const parts: string[] = [];
  if (settings.countries?.length) parts.push(settings.countries.join(', '));
  if (settings.sectors?.length) parts.push(settings.sectors.join(', '));
  if (settings.employee_min != null && settings.employee_max != null) {
    parts.push(`${settings.employee_min}–${settings.employee_max} employees`);
  } else {
    parts.push('size not set');
  }
  if (!settings.require_domain) parts.push('domain optional');
  return parts.join(' · ');
}

export function employeeRange(min: number | null, max: number | null): string {
  if (min == null && max == null) return 'Unknown';
  if (min != null && max != null) {
    if (min === max) return `~${min}`;
    return `${min}–${max}`;
  }
  if (min != null) return `${min}+`;
  return `≤${max}`;
}

export function truncate(text: string, max = 160): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1)}…`;
}

export function getQualificationLabel(status: string | null): string {
  if (!status) return 'Unknown';
  return status
    .split('_')
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1))
    .join(' ');
}

export function getStatusColor(status: string | null): 'ok' | 'warn' | 'danger' | 'muted' {
  if (!status) return 'muted';
  const s = status.toLowerCase();
  if (['qualified', 'completed', 'ok', 'success_with_results', 'approved', 'verified', 'call_ready', 'dry_run_ready'].includes(s)) return 'ok';
  if (['needs_review', 'needs_human_review', 'held_for_review', 'pending', 'conflicting', 'success_empty', 'not_configured', 'unsupported'].includes(s)) return 'warn';
  if (['rejected', 'failed', 'failed_permanent', 'blocked', 'blocked_dnc', 'error'].includes(s)) return 'danger';
  return 'muted';
}

export function formatScore(score: number | null): string {
  if (score === null || score === undefined) return '—';
  return String(score);
}

/** Ensure domain strings always open as valid absolute https:// URLs. */
export function toExternalUrl(domainOrUrl: string | null | undefined): string {
  if (!domainOrUrl) return '#';
  const trimmed = domainOrUrl.trim();
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  return `https://${trimmed}`;
}

/** Compute real live local time & call-window suitability for a prospect's IANA timezone. */
export function getProspectLocalClock(timezoneName: string | null | undefined): {
  timeLabel: string;
  isBusinessHours: boolean;
  windowLabel: string;
} | null {
  if (!timezoneName) return null;
  try {
    const now = new Date();
    const formatted = new Intl.DateTimeFormat('en-US', {
      timeZone: timezoneName,
      hour: 'numeric',
      minute: '2-digit',
      timeZoneName: 'short',
    }).format(now);
    const hourStr = new Intl.DateTimeFormat('en-US', {
      timeZone: timezoneName,
      hour: 'numeric',
      hour12: false,
    }).format(now);
    const dayStr = new Intl.DateTimeFormat('en-US', {
      timeZone: timezoneName,
      weekday: 'short',
    }).format(now);
    const hour = Number(hourStr);
    const isWeekday = !['Sat', 'Sun'].includes(dayStr);
    const isBusinessHours = isWeekday && hour >= 9 && hour < 17;
    return {
      timeLabel: formatted,
      isBusinessHours,
      windowLabel: isBusinessHours ? 'Good call window (9–5 local)' : 'Outside local business hours',
    };
  } catch {
    return null;
  }
}
