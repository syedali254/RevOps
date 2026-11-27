import type { ReactNode } from 'react';
import { X } from 'lucide-react';

import { statusLabel, statusTone, type Tone } from '../lib/format';

/**
 * LeadEngine UI Primitives — Clean, light, high-craft B2B SaaS component system
 * inspired by Hunter.io & Apollo.io.
 *
 * IMPORTANT: All layout classes use explicit static maps so Tailwind v4 JIT always compiles them.
 */

/* ------------------------------------------------------------------ brand */

export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <span
      aria-hidden="true"
      style={{ width: size, height: size }}
      className="inline-flex shrink-0 items-center justify-center rounded-lg bg-accent-600 text-white shadow-xs"
    >
      <svg
        width={Math.round(size * 0.58)}
        height={Math.round(size * 0.58)}
        viewBox="0 0 20 20"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M4 4.5C4 3.67157 4.67157 3 5.5 3H8.5C9.32843 3 10 3.67157 10 4.5V12.5H15.5C16.3284 12.5 17 13.1716 17 14V15.5C17 16.3284 16.3284 17 15.5 17H5.5C4.67157 17 4 16.3284 4 15.5V4.5Z"
          fill="currentColor"
        />
        <circle cx="14.5" cy="6.5" r="2.5" fill="currentColor" fillOpacity="0.85" />
      </svg>
    </span>
  );
}

/* ---------------------------------------------------------- company avatar */

const AVATAR_TONES = [
  'bg-accent-50 text-accent-700 border-accent-200',
  'bg-emerald-50 text-emerald-700 border-emerald-200',
  'bg-slate-100 text-slate-700 border-slate-200',
  'bg-sky-50 text-sky-700 border-sky-200',
  'bg-indigo-50 text-indigo-700 border-indigo-200',
];

export function CompanyAvatar({
  name,
  size = 'md',
}: {
  name: string;
  size?: 'sm' | 'md' | 'lg';
}) {
  const clean = (name || '?').trim();
  const initials = clean
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() || '')
    .join('')
    .slice(0, 2);
  let hash = 0;
  for (let i = 0; i < clean.length; i++) {
    hash = (hash * 31 + clean.charCodeAt(i)) % AVATAR_TONES.length;
  }
  const sizeCls =
    size === 'sm'
      ? 'h-7 w-7 text-[11px] rounded-md'
      : size === 'lg'
        ? 'h-11 w-11 text-sm rounded-xl'
        : 'h-8 w-8 text-xs rounded-lg';

  return (
    <span
      aria-hidden="true"
      className={`inline-flex shrink-0 items-center justify-center border font-semibold tracking-tight ${sizeCls} ${AVATAR_TONES[Math.abs(hash) % AVATAR_TONES.length]}`}
    >
      {initials || '?'}
    </span>
  );
}

/* ------------------------------------------------------------------ button */

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'dark';
type ButtonSize = 'md' | 'sm' | 'lg';

const BUTTON_BASE =
  'inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-all duration-150 ' +
  'disabled:cursor-not-allowed disabled:opacity-50 select-none cursor-pointer';

const BUTTON_VARIANT: Record<ButtonVariant, string> = {
  primary: 'bg-accent-600 text-white shadow-xs hover:bg-accent-700 active:bg-accent-700',
  dark: 'bg-ink text-white shadow-xs hover:bg-slate-800',
  secondary:
    'bg-surface text-ink border border-line-strong shadow-xs hover:bg-surface-muted hover:border-slate-300',
  ghost: 'text-ink-muted hover:text-ink hover:bg-surface-subtle',
  danger: 'bg-danger-bg text-danger border border-danger/25 hover:bg-rose-100',
};

const BUTTON_SIZE: Record<ButtonSize, string> = {
  sm: 'h-8 px-3 text-xs',
  md: 'h-9 px-3.5 text-[13px]',
  lg: 'h-11 px-5 text-sm',
};

export function Button({
  variant = 'secondary',
  size = 'md',
  loading = false,
  className = '',
  children,
  ...rest
}: {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      className={`${BUTTON_BASE} ${BUTTON_VARIANT[variant]} ${BUTTON_SIZE[size]} ${className}`}
      disabled={rest.disabled || loading}
      {...rest}
    >
      {loading ? <Spinner /> : null}
      {children}
    </button>
  );
}

export function Spinner({ className = '' }: { className?: string }) {
  return (
    <svg
      className={`h-3.5 w-3.5 animate-spin ${className}`}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.22" strokeWidth="3" />
      <path
        d="M21 12a9 9 0 0 0-9-9"
        stroke="currentColor"
        strokeWidth="3"
        strokeLinecap="round"
      />
    </svg>
  );
}

/* ------------------------------------------------------------------ status */

const TONE_CLASS: Record<Tone, string> = {
  ok: 'border-ok/20 bg-ok-bg text-ok',
  warn: 'border-warn/20 bg-warn-bg text-warn',
  danger: 'border-danger/20 bg-danger-bg text-danger',
  neutral: 'border-line bg-surface-muted text-ink-muted',
  muted: 'border-line bg-surface-muted text-ink-subtle',
};

const TONE_DOT: Record<Tone, string> = {
  ok: 'bg-ok',
  warn: 'bg-amber-500',
  danger: 'bg-danger',
  neutral: 'bg-slate-400',
  muted: 'bg-slate-300',
};

export function StatusPill({
  status,
  label,
  tone,
  title,
  dot = true,
}: {
  status?: string | null;
  label?: string;
  tone?: Tone;
  title?: string;
  dot?: boolean;
}) {
  const resolvedTone = tone ?? statusTone(status);
  const text = label ?? statusLabel(status);
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${TONE_CLASS[resolvedTone]}`}
    >
      {dot ? (
        <span
          className={`h-1.5 w-1.5 shrink-0 rounded-full ${TONE_DOT[resolvedTone]}`}
          aria-hidden="true"
        />
      ) : null}
      {text}
    </span>
  );
}

/** Marks data that a human typed in, rather than data retrieved from a source. */
export function TestTag({ title }: { title?: string }) {
  return (
    <span
      title={title ?? 'Entered manually for testing — not retrieved from a live source'}
      className="inline-flex items-center rounded-full border border-line-strong bg-surface-subtle px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-ink-subtle"
    >
      Test data
    </span>
  );
}

/* ---------------------------------------------------------------- score bar */

export function ScoreBar({
  value,
  max = 100,
  tone,
  className = '',
}: {
  value: number;
  max?: number;
  tone?: 'ok' | 'warn' | 'danger' | 'accent';
  className?: string;
}) {
  const pct = Math.max(0, Math.min(100, Math.round((value / max) * 100)));
  const resolved =
    tone ?? (pct >= 75 ? 'ok' : pct >= 50 ? 'warn' : 'danger');
  const fill =
    resolved === 'ok'
      ? 'bg-emerald-500'
      : resolved === 'warn'
        ? 'bg-amber-500'
        : resolved === 'accent'
          ? 'bg-accent-600'
          : 'bg-rose-500';
  return (
    <div className={`h-1.5 w-full overflow-hidden rounded-full bg-surface-subtle ${className}`}>
      <div
        className={`h-full rounded-full transition-all duration-300 ${fill}`}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

/* -------------------------------------------------------------- layout bits */

export function PageHeader({
  title,
  description,
  actions,
  eyebrow,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
  eyebrow?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow ? <div className="mb-1.5">{eyebrow}</div> : null}
        <h1 className="text-[22px] font-bold tracking-tight text-ink">{title}</h1>
        {description ? (
          <p className="mt-1 max-w-2xl text-sm text-ink-muted">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2.5">{actions}</div> : null}
    </div>
  );
}

export function Panel({
  title,
  description,
  actions,
  children,
  className = '',
  noPadding = false,
}: {
  title?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  noPadding?: boolean;
}) {
  return (
    <section
      className={`rounded-xl border border-line bg-surface shadow-xs ${className}`}
    >
      {title || actions ? (
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3.5">
          <div className="min-w-0">
            <h2 className="text-[14px] font-semibold text-ink">{title}</h2>
            {description ? (
              <p className="mt-0.5 text-xs text-ink-subtle">{description}</p>
            ) : null}
          </div>
          {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
        </header>
      ) : null}
      <div className={noPadding ? '' : 'p-5'}>{children}</div>
    </section>
  );
}

/* ------------------------------------------------------------ slide-over */

export function SlideOver({
  open,
  onClose,
  title,
  subtitle,
  headerActions,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  headerActions?: ReactNode;
  children: ReactNode;
}) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true">
      <div
        className="fixed inset-0 bg-slate-900/25 backdrop-blur-[1px] transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />
      <div className="relative z-10 flex h-full w-full max-w-xl flex-col border-l border-line bg-surface shadow-lg">
        <header className="flex items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div className="min-w-0">
            <div className="text-base font-bold text-ink">{title}</div>
            {subtitle ? <div className="mt-0.5 text-xs text-ink-muted">{subtitle}</div> : null}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {headerActions}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close drawer"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-ink-subtle transition-colors hover:bg-surface-subtle hover:text-ink"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </header>
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------- states */

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div
      className="flex items-center justify-center gap-2.5 rounded-xl border border-line bg-surface px-5 py-12 text-sm text-ink-muted shadow-xs"
      role="status"
      aria-live="polite"
    >
      <Spinner className="text-accent-600" />
      {label}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      className="rounded-xl border border-danger/25 bg-danger-bg px-5 py-4"
      role="alert"
    >
      <p className="text-sm font-semibold text-danger">Something went wrong</p>
      <p className="mt-1 break-words text-sm text-ink-muted">{message}</p>
      {onRetry ? (
        <div className="mt-3">
          <Button size="sm" onClick={onRetry}>
            Try again
          </Button>
        </div>
      ) : null}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
  icon,
}: {
  title: string;
  description: string;
  action?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div className="rounded-xl border border-dashed border-line-strong bg-surface px-6 py-12 text-center">
      {icon ? (
        <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-surface-subtle text-ink-subtle">
          {icon}
        </div>
      ) : null}
      <p className="text-sm font-semibold text-ink">{title}</p>
      <p className="mx-auto mt-1 max-w-md text-sm text-ink-muted">{description}</p>
      {action ? <div className="mt-5 flex justify-center">{action}</div> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ table */

export function Table({ children, caption }: { children: ReactNode; caption?: string }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-surface shadow-xs">
      <table className="w-full border-collapse text-sm">
        {caption ? <caption className="sr-only">{caption}</caption> : null}
        {children}
      </table>
    </div>
  );
}

export function TH({
  children,
  className = '',
  align = 'left',
}: {
  children?: ReactNode;
  className?: string;
  align?: 'left' | 'right' | 'center';
}) {
  return (
    <th
      scope="col"
      className={`border-b border-line bg-surface-muted/80 px-4 py-3 text-[11px] font-semibold uppercase tracking-wider text-ink-subtle ${
        align === 'right' ? 'text-right' : align === 'center' ? 'text-center' : 'text-left'
      } ${className}`}
    >
      {children}
    </th>
  );
}

export function TD({
  children,
  className = '',
  align = 'left',
}: {
  children?: ReactNode;
  className?: string;
  align?: 'left' | 'right' | 'center';
}) {
  return (
    <td
      className={`border-b border-line/80 px-4 py-3.5 align-middle text-ink-muted ${
        align === 'right' ? 'text-right' : align === 'center' ? 'text-center' : 'text-left'
      } ${className}`}
    >
      {children}
    </td>
  );
}

/* ------------------------------------------------------------------- forms */

export function Field({
  label,
  hint,
  htmlFor,
  required,
  children,
}: {
  label: string;
  hint?: string;
  htmlFor: string;
  required?: boolean;
  children: ReactNode;
}) {
  return (
    <div>
      <label
        htmlFor={htmlFor}
        className="mb-1.5 block text-xs font-semibold text-ink"
      >
        {label}
        {required ? <span className="ml-0.5 text-danger">*</span> : null}
      </label>
      {children}
      {hint ? <p className="mt-1.5 text-xs text-ink-subtle">{hint}</p> : null}
    </div>
  );
}

export const inputClass =
  'block h-9 w-full rounded-lg border border-line-strong bg-surface px-3 text-[13px] text-ink shadow-xs ' +
  'placeholder:text-ink-subtle transition-colors hover:border-slate-400 focus:border-accent-600 focus:outline-none ' +
  'focus:ring-2 focus:ring-accent-600/15 disabled:bg-surface-muted disabled:text-ink-subtle';

/* ------------------------------------------------------------------ card */

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`rounded-xl border border-line bg-surface shadow-xs ${className}`}>{children}</section>;
}

export function CardHeader({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <header className={`border-b border-line px-5 py-3.5 ${className}`}>{children}</header>;
}

export function CardContent({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`p-5 ${className}`}>{children}</div>;
}

/* ------------------------------------------------------------------ badge */

type BadgeColor = 'ok' | 'warn' | 'danger' | 'neutral' | 'error' | 'muted' | 'accent';

const BADGE_COLOR: Record<BadgeColor, string> = {
  ok: 'border-ok/20 bg-ok-bg text-ok',
  warn: 'border-warn/20 bg-warn-bg text-warn',
  danger: 'border-danger/20 bg-danger-bg text-danger',
  error: 'border-danger/20 bg-danger-bg text-danger',
  accent: 'border-accent-200 bg-accent-50 text-accent-700',
  neutral: 'border-line bg-surface-muted text-ink-muted',
  muted: 'border-line bg-surface-muted text-ink-subtle',
};

export function Badge({
  color = 'neutral',
  children,
  className = '',
}: {
  color?: BadgeColor;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${BADGE_COLOR[color]} ${className}`}
    >
      {children}
    </span>
  );
}

/* ---------------------------------------------------------------- table wrappers */

export function TableHeader({ children }: { children: ReactNode }) {
  return <thead>{children}</thead>;
}

export function TableBody({ children }: { children: ReactNode }) {
  return <tbody className="divide-y divide-line/80">{children}</tbody>;
}

export function TableRow({
  children,
  className = '',
  onClick,
}: {
  children: ReactNode;
  className?: string;
  onClick?: () => void;
}) {
  return (
    <tr
      onClick={onClick}
      className={`transition-colors hover:bg-surface-muted/80 ${onClick ? 'cursor-pointer' : ''} ${className}`}
    >
      {children}
    </tr>
  );
}

export function TableCell({
  children,
  className = '',
  align = 'left',
}: {
  children: ReactNode;
  className?: string;
  align?: 'left' | 'right' | 'center';
}) {
  return (
    <td
      className={`px-4 py-3.5 align-middle text-ink-muted ${
        align === 'right' ? 'text-right' : align === 'center' ? 'text-center' : 'text-left'
      } ${className}`}
    >
      {children}
    </td>
  );
}

export function TableHead({
  children,
  className = '',
  align = 'left',
}: {
  children: ReactNode;
  className?: string;
  align?: 'left' | 'right' | 'center';
}) {
  return (
    <th
      scope="col"
      className={`border-b border-line bg-surface-muted/80 px-4 py-3 text-[11px] font-semibold uppercase tracking-wider text-ink-subtle ${
        align === 'right' ? 'text-right' : align === 'center' ? 'text-center' : 'text-left'
      } ${className}`}
    >
      {children}
    </th>
  );
}

/* ---------------------------------------------------------------- layout (static Tailwind maps!) */

const GAP_MAP: Record<string, string> = {
  '0': 'gap-0',
  '1': 'gap-1',
  '1.5': 'gap-1.5',
  '2': 'gap-2',
  '2.5': 'gap-2.5',
  '3': 'gap-3',
  '4': 'gap-4',
  '5': 'gap-5',
  '6': 'gap-6',
  '8': 'gap-8',
};

const JUSTIFY_MAP: Record<string, string> = {
  start: 'justify-start',
  center: 'justify-center',
  end: 'justify-end',
  between: 'justify-between',
  around: 'justify-around',
};

const ALIGN_MAP: Record<string, string> = {
  start: 'items-start',
  center: 'items-center',
  end: 'items-end',
  stretch: 'items-stretch',
  baseline: 'items-baseline',
};

export function Separator({
  orientation = 'horizontal',
  className = '',
}: {
  orientation?: 'horizontal' | 'vertical';
  className?: string;
}) {
  if (orientation === 'vertical') {
    return <span className={`h-5 w-px bg-line ${className}`} aria-hidden="true" />;
  }
  return <hr className={`w-full border-t border-line ${className}`} aria-hidden="true" />;
}

export function Flex({
  children,
  className = '',
  justify,
  align,
  gap,
  wrap,
  ...rest
}: {
  children: ReactNode;
  className?: string;
  justify?: 'start' | 'center' | 'end' | 'between' | 'around';
  align?: 'start' | 'center' | 'end' | 'stretch' | 'baseline';
  gap?: number | string;
  wrap?: boolean;
} & React.HTMLAttributes<HTMLDivElement>) {
  const gapCls = gap !== undefined ? (GAP_MAP[String(gap)] ?? 'gap-3') : '';
  const justifyCls = justify ? (JUSTIFY_MAP[justify] ?? '') : '';
  const alignCls = align ? (ALIGN_MAP[align] ?? '') : '';
  return (
    <div
      className={`flex ${wrap ? 'flex-wrap' : ''} ${justifyCls} ${alignCls} ${gapCls} ${className}`}
      {...rest}
    >
      {children}
    </div>
  );
}

export function Box({
  children,
  className = '',
  ...rest
}: { children: ReactNode; className?: string } & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={className} {...rest}>
      {children}
    </div>
  );
}

export function Heading({
  children,
  size = 'md',
  className = '',
  weight,
  ...rest
}: {
  children: ReactNode;
  size?: 'sm' | 'md' | 'lg' | 'xl' | '2xl' | '3xl' | '4xl';
  className?: string;
  weight?: 'normal' | 'medium' | 'semibold' | 'bold';
} & React.HTMLAttributes<HTMLHeadingElement>) {
  const SIZE_CLASS: Record<string, string> = {
    sm: 'text-sm',
    md: 'text-base',
    lg: 'text-lg',
    xl: 'text-xl',
    '2xl': 'text-2xl',
    '3xl': 'text-3xl',
    '4xl': 'text-4xl',
  };
  const WEIGHT_CLASS: Record<string, string> = {
    normal: 'font-normal',
    medium: 'font-medium',
    semibold: 'font-semibold',
    bold: 'font-bold',
  };
  return (
    <h1 className={`${SIZE_CLASS[size]} ${WEIGHT_CLASS[weight ?? 'bold']} ${className}`} {...rest}>
      {children}
    </h1>
  );
}

export function Text({
  children,
  className = '',
  size = 'md',
  color,
  weight,
  ...rest
}: {
  children: ReactNode;
  className?: string;
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl';
  color?: 'ink' | 'ink-muted' | 'ink-subtle' | 'muted' | 'ok' | 'warn' | 'danger' | 'accent' | 'error';
  weight?: 'normal' | 'medium' | 'semibold' | 'bold';
} & React.HTMLAttributes<HTMLSpanElement>) {
  const SIZE_CLASS: Record<string, string> = {
    xs: 'text-xs',
    sm: 'text-sm',
    md: 'text-sm',
    lg: 'text-base',
    xl: 'text-lg',
  };
  const COLOR_CLASS: Record<string, string> = {
    ink: 'text-ink',
    'ink-muted': 'text-ink-muted',
    'ink-subtle': 'text-ink-subtle',
    muted: 'text-ink-muted',
    ok: 'text-ok',
    warn: 'text-warn',
    danger: 'text-danger',
    accent: 'text-accent-600',
    error: 'text-danger',
  };
  const WEIGHT_CLASS: Record<string, string> = {
    normal: 'font-normal',
    medium: 'font-medium',
    semibold: 'font-semibold',
    bold: 'font-bold',
  };
  return (
    <span
      className={`${SIZE_CLASS[size]} ${COLOR_CLASS[color ?? 'ink']} ${WEIGHT_CLASS[weight ?? 'normal']} ${className}`}
      {...rest}
    >
      {children}
    </span>
  );
}

export function Stack({
  children,
  className = '',
  gap = 4,
  ...rest
}: { children: ReactNode; className?: string; gap?: number | string } & React.HTMLAttributes<HTMLDivElement>) {
  const gapCls = GAP_MAP[String(gap)] ?? 'gap-4';
  return (
    <div className={`flex flex-col ${gapCls} ${className}`} {...rest}>
      {children}
    </div>
  );
}
