import { useState } from 'react'
import { daysUntil, formatRupee, plural } from '../api'
import Icon from './icons'

/* Shared control / table classes so every view looks like one product.
   Colours are design tokens (index.css) in both themes. */
export const inputClass =
  'rounded-[10px] border border-border bg-input px-3 py-2 text-sm text-text shadow-sm transition-colors placeholder:text-faint hover:border-faint/60 focus:border-accent/70'
export const selectClass =
  'min-w-[9.5rem] max-w-full shrink-0 rounded-[10px] border border-border bg-input px-2.5 py-1.5 pr-8 text-[13px] font-medium text-text shadow-sm transition-colors hover:border-faint/60 focus:border-accent/70'
export const btnClass =
  'inline-flex items-center gap-1.5 rounded-[10px] border border-border bg-card px-3 py-1.5 text-sm font-medium text-muted shadow-sm transition-all hover:-translate-y-px hover:border-faint/50 hover:text-text disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:translate-y-0'
export const primaryBtnClass = 'btn-primary'
export const thClass = 'sticky top-0 z-10 bg-card px-3 py-3 text-[12.5px] font-semibold text-faint'
export const tdClass = 'px-3 py-3 text-sm text-text'
export const rowClass = 'border-b border-border/50 transition-colors last:border-0 hover:bg-surface/60'

/* Default context line per view, so loading/empty states still tell
   the reader where they are and what the view is for. */
const PAGE_CONTEXT = {
  Overview: 'Your money at a glance — net spend, dues and what moved.',
  'Monthly Trends': 'How spend rises and falls month to month.',
  Categories: 'Where the money goes, by category.',
  Cards: 'Every card in one wallet — spend, rewards and waivers.',
  'Top Merchants': 'The places you spend with most.',
  Transactions: 'Every parsed row, searchable and fixable.',
  Statements: 'Bill totals, due dates and payment status.',
  EMI: 'Instalment plans detected from your statements.',
  Budgets: 'Monthly category limits and how you are tracking.',
  Rewards: 'Points balances, earn rates and the best card to use.',
  Insights: 'Patterns worth your attention.',
  'Review Queue': 'Transactions waiting for a category.',
  'Categorization Rules': 'Teach SpendLens how to label merchants.',
}

export function PageHeader({ title, subtitle, takeaway, meta, children }) {
  const context = takeaway || subtitle || PAGE_CONTEXT[title]
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-x-5 gap-y-3">
      <div className="min-w-0">
        <h1 className="text-[30px] font-bold leading-tight tracking-tight text-text sm:text-[34px]">
          {title}
        </h1>
        {context && <p className="mt-1.5 max-w-2xl text-[15px] leading-relaxed text-muted">{context}</p>}
        {meta?.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {meta.map((m, i) => (
              <span key={i} className="pill">{m}</span>
            ))}
          </div>
        )}
      </div>
      {children && (
        <div className="flex flex-wrap items-center gap-2">{children}</div>
      )}
    </div>
  )
}

export function Card({ title, subtitle, action, children, className = '' }) {
  return (
    <section className={`surface card-hover rounded-[22px] border border-border/70 p-5 sm:p-7 ${className}`}>
      {(title || action) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            {title && (
              <h2 className="text-[18px] font-bold tracking-tight text-text">
                {title}
              </h2>
            )}
            {subtitle && <p className="mt-0.5 text-[13px] text-muted">{subtitle}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  )
}

export function Loading({ label = 'Loading…' }) {
  return (
    <div role="status" aria-live="polite" className="py-2">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <div
            key={i}
            className="surface h-32 rounded-[22px] border border-border/70 p-5"
            style={{ animationDelay: `${i * 120}ms` }}
          >
            <div className="skeleton animate-shimmer h-3 w-24 rounded-full" />
            <div className="skeleton animate-shimmer mt-4 h-8 w-36 rounded-lg" />
            <div className="skeleton animate-shimmer mt-3 h-3 w-28 rounded-full" />
          </div>
        ))}
      </div>
      <div aria-hidden="true" className="skeleton animate-shimmer mt-4 h-56 rounded-[22px] border border-border/70" />
    </div>
  )
}

const FETCH_COMMAND = 'python fetch_statements.py --parse'

/**
 * Compact empty state with a real next step: copy the fetch/parse
 * command, or open the setup docs. Never a dead half-viewport.
 */
export function EmptyState({
  message = 'No data yet. Fetch and parse your statements to fill this view.',
  title = 'Nothing here yet',
  showCommand = true,
}) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(FETCH_COMMAND)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }
  return (
    <div className="surface mx-auto flex max-w-lg flex-col items-center gap-2 rounded-[22px] border border-dashed border-border px-6 py-8 text-center">
      <span aria-hidden="true" className="mb-1 flex h-12 w-12 items-center justify-center rounded-2xl bg-accent/10 text-accent">
        <Icon name="inbox" className="h-6 w-6" />
      </span>
      <p className="text-base font-bold tracking-tight text-text">{title}</p>
      <p className="max-w-md text-sm leading-relaxed text-muted">{message}</p>
      {showCommand && (
        <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
          <code className="rounded-[10px] border border-border bg-surface px-3 py-2 font-mono text-[12.5px] text-text">
            {FETCH_COMMAND}
          </code>
          <button type="button" onClick={copy} className={primaryBtnClass}>
            <Icon name={copied ? 'check' : 'copy'} className="h-4 w-4" />
            {copied ? 'Copied' : 'Copy command'}
          </button>
          <a
            href="https://github.com/galaxykadiyala/spendlens#readme"
            target="_blank"
            rel="noreferrer"
            className={btnClass}
          >
            Setup docs
            <Icon name="external" className="h-3.5 w-3.5" />
          </a>
        </div>
      )}
    </div>
  )
}

export function ErrorState({ message = 'Something went wrong while loading this view.', onRetry }) {
  return (
    <div
      role="alert"
      className="mx-auto flex max-w-lg flex-col items-center gap-3 rounded-[22px] border border-red/40 bg-red/[0.06] px-6 py-8 text-center"
    >
      <span aria-hidden="true" className="flex h-12 w-12 items-center justify-center rounded-2xl bg-red/10 text-red">
        <Icon name="alert" className="h-6 w-6" />
      </span>
      <p className="text-base font-bold tracking-tight text-text">Couldn’t load this view</p>
      <p className="max-w-md text-sm leading-relaxed text-muted">{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={primaryBtnClass}>
          Try again
        </button>
      )}
    </div>
  )
}

/** Small footnote explaining the rounding rule where totals are shown. */
export function RoundingNote({ className = '' }) {
  return (
    <p className={`font-data text-[11px] leading-relaxed text-faint ${className}`}>
      Amounts are rounded to the nearest rupee; totals are the sum of the rounded figures shown.
    </p>
  )
}

export function InsightCard({ insight }) {
  const styles = {
    red: 'border-l-red',
    amber: 'border-l-accent',
    green: 'border-l-green',
  }
  const dot = { red: 'bg-red', amber: 'bg-accent', green: 'bg-green' }[insight.level] || 'bg-faint'
  return (
    <article
      className={`surface card-hover rounded-[22px] border border-border/70 p-5 ${styles[insight.level] || 'border-l-border'}`}
    >
      <div className="flex items-start gap-2.5">
        <span aria-hidden="true" className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${dot}`} />
        <p className="font-sora text-sm leading-relaxed text-text">{insight.message}</p>
      </div>
      {insight.amount != null && (
        <p className="mt-3 font-data text-2xl font-medium tracking-tight text-text">
          {formatRupee(insight.amount)}
        </p>
      )}
    </article>
  )
}

export function CategoryBadge({ category, color }) {
  return (
    <span
      className="inline-flex max-w-full items-center truncate rounded-full border px-2 py-0.5 font-sora text-xs"
      style={{ background: `color-mix(in srgb, ${color} 12%, transparent)`, borderColor: `color-mix(in srgb, ${color} 32%, transparent)`, color }}
    >
      {category}
    </span>
  )
}

/**
 * Payment-status badge for a statement row (backend heuristic:
 * paid / partial / unpaid / unknown, plus days_until / is_overdue).
 * Overdue outranks the raw status except when paid; "unknown" is
 * shown neutrally — it means no payment has been seen in parsed
 * statements yet, not that the bill is necessarily unpaid.
 */
export function paymentStatusMeta(item) {
  const status = String(item?.payment_status || 'unknown').toLowerCase()
  const days = item?.days_until != null ? item.days_until : daysUntil(item?.due_date)
  if (status === 'paid') {
    return { label: 'Paid', classes: 'border-green/40 bg-green/10 text-green' }
  }
  if (item?.stale_suspected) {
    return {
      label: 'Figures may be stale',
      classes: 'border-amber/40 bg-amber/10 text-amber',
    }
  }
  // Overdue only when the backend knows money is still owed
  // (unpaid/partial with a real, past due date). An unknown status
  // past its due date is not proof of non-payment.
  const overdue = item?.is_overdue
    ?? (days != null && days < 0 && (status === 'unpaid' || status === 'partial'))
  if (overdue && days != null && days < 0) {
    const base = status === 'partial' ? 'Partially paid · overdue' : 'Overdue'
    return {
      label: `${base} by ${plural(-days, 'day')}`,
      classes: 'border-red/40 bg-red/10 text-red',
    }
  }
  if (status === 'unknown' && days != null && days < 0) {
    return {
      label: 'Status unknown',
      classes: 'border-border bg-surface/60 text-muted',
    }
  }
  if (status === 'partial') {
    return { label: 'Partially paid', classes: 'border-accent/40 bg-accent/10 text-accent' }
  }
  if (status === 'unpaid') {
    return { label: 'Unpaid', classes: 'border-red/40 bg-red/10 text-red' }
  }
  if (days === 0) return { label: 'Due today', classes: 'border-red/40 bg-red/10 text-red' }
  if (days === 1) return { label: 'Due tomorrow', classes: 'border-accent/40 bg-accent/10 text-accent' }
  if (days != null && days <= 7) {
    return { label: `Due in ${plural(days, 'day')}`, classes: 'border-accent/40 bg-accent/10 text-accent' }
  }
  if (days != null) {
    return { label: `Due in ${plural(days, 'day')}`, classes: 'border-border bg-surface/60 text-muted' }
  }
  return { label: 'Status unknown', classes: 'border-border bg-surface/60 text-muted' }
}

export function PaymentStatusBadge({ item }) {
  const meta = paymentStatusMeta(item)
  return (
    <span
      className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 font-sora text-xs ${meta.classes}`}
    >
      {meta.label}
    </span>
  )
}

/** One-line plain-language takeaway: the answer before the detail. */
export function Takeaway({ children, tone = 'accent', className = '' }) {
  const tones = {
    accent: 'border-accent/30 bg-accent/[0.07] text-text',
    green: 'border-green/30 bg-green/[0.07] text-text',
    amber: 'border-amber/40 bg-amber/[0.08] text-text',
    red: 'border-red/30 bg-red/[0.07] text-text',
  }
  return (
    <p className={`rounded-2xl border px-4 py-3 text-[15px] font-medium leading-relaxed ${tones[tone] || tones.accent} ${className}`}>
      {children}
    </p>
  )
}

/** Small labelled chip; `tone` for do/avoid/watch semantics. */
export function Chip({ children, tone = 'neutral', title }) {
  const tones = {
    neutral: 'border-border bg-surface/70 text-muted',
    green: 'border-green/40 bg-green/10 text-green',
    red: 'border-red/40 bg-red/10 text-red',
    amber: 'border-amber/50 bg-amber/10 text-amber',
    accent: 'border-accent/40 bg-accent/10 text-accent',
  }
  return (
    <span title={title} className={`inline-flex max-w-full items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-semibold ${tones[tone] || tones.neutral}`}>
      {children}
    </span>
  )
}

/**
 * Progressive disclosure: detail on demand, native <details> so it
 * works with keyboard/screen readers and needs no state.
 */
export function Disclosure({ title, hint, children, className = '', defaultOpen = false }) {
  return (
    <details open={defaultOpen || undefined} className={`group rounded-2xl border border-border/70 bg-surface/40 ${className}`}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-sm font-semibold text-text [&::-webkit-details-marker]:hidden">
        <span>{title}{hint && <span className="ml-2 font-normal text-faint">{hint}</span>}</span>
        <span aria-hidden="true" className="shrink-0 text-faint transition-transform group-open:rotate-90">›</span>
      </summary>
      <div className="border-t border-border/60 px-4 py-4">{children}</div>
    </details>
  )
}

/** Label + big number + proportional bar: scannable comparison row. */
export function BarRow({ label, value, pct = 0, tone = 'accent', sub }) {
  const tones = { accent: 'bg-accent', green: 'bg-green', red: 'bg-red', amber: 'bg-amber' }
  const width = Math.max(0, Math.min(100, Number(pct) || 0))
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <span className="min-w-0 truncate text-sm font-medium text-text" title={label}>{label}</span>
        <span className="shrink-0 font-data text-base font-bold tracking-tight text-text">{value}</span>
      </div>
      <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-surface-2" role="img" aria-label={`${label}: ${value}`}>
        <div className={`h-full rounded-full ${tones[tone] || tones.accent}`} style={{ width: `${width}%` }} />
      </div>
      {sub && <p className="mt-1 text-xs text-faint">{sub}</p>}
    </div>
  )
}
