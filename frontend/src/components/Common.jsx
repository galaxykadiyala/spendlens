import { daysUntil, formatRupee, plural } from '../api'
import Icon from './icons'

/* Shared control / table classes so every view looks like one product. */
export const inputClass =
  'rounded-lg border border-border bg-bg/70 px-3 py-2 font-data text-sm text-text placeholder:text-faint transition-colors hover:border-faint/60 focus:border-accent/60'
export const selectClass =
  'rounded-lg border border-border bg-bg/70 px-2.5 py-1.5 font-data text-xs text-text transition-colors hover:border-faint/60 focus:border-accent/60'
export const btnClass =
  'inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface/60 px-3 py-1.5 font-sora text-sm text-muted transition-colors hover:border-faint/60 hover:text-text disabled:cursor-not-allowed disabled:opacity-40'
export const thClass = 'px-3 py-2.5 text-xs font-semibold text-faint'
export const tdClass = 'px-3 py-2.5 text-sm'
export const rowClass = 'border-b border-border/50 transition-colors last:border-0 hover:bg-surface/60'

export function PageHeader({ title, subtitle, children }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-x-4 gap-y-3">
      <div className="min-w-0">
        <h1 className="font-sora text-2xl font-bold tracking-tight text-text sm:text-[28px] sm:leading-9">
          {title}
        </h1>
        {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
      </div>
      {children && (
        <div className="flex flex-wrap items-center gap-2">{children}</div>
      )}
    </div>
  )
}

export function Card({ title, subtitle, action, children, className = '' }) {
  return (
    <section className={`surface card-hover rounded-3xl border border-border/70 p-4 sm:p-5 ${className}`}>
      {(title || action) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            {title && (
              <h2 className="text-base font-semibold tracking-tight text-text">
                {title}
              </h2>
            )}
            {subtitle && <p className="mt-0.5 text-[13px] text-faint">{subtitle}</p>}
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
    <div role="status" aria-live="polite" className="py-10">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <div
            key={i}
            className="surface h-28 rounded-3xl border border-border/70 p-5"
            style={{ animationDelay: `${i * 120}ms` }}
          >
            <div className="skeleton animate-shimmer h-3 w-24 rounded-full" />
            <div className="skeleton animate-shimmer mt-4 h-7 w-36 rounded-lg" />
            <div className="skeleton animate-shimmer mt-3 h-3 w-28 rounded-full" />
          </div>
        ))}
      </div>
      <div aria-hidden="true" className="skeleton animate-shimmer mt-4 h-64 rounded-3xl border border-border/70" />
    </div>
  )
}

export function EmptyState({ message = 'No data yet. Parse some statements first.', title }) {
  return (
    <div className="surface flex flex-col items-center justify-center gap-2 rounded-3xl border border-dashed border-border px-6 py-10 text-center">
      <span aria-hidden="true" className="mb-1 flex h-12 w-12 items-center justify-center rounded-2xl bg-accent/10 text-accent">
        <Icon name="inbox" className="h-6 w-6" />
      </span>
      {title && <p className="text-base font-semibold text-text">{title}</p>}
      <p className="max-w-md text-sm leading-relaxed text-muted">{message}</p>
    </div>
  )
}

export function ErrorState({ message = 'Something went wrong while loading this view.', onRetry }) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center gap-3 rounded-3xl border border-red/40 bg-red/[0.06] px-6 py-10 text-center"
    >
      <span aria-hidden="true" className="flex h-12 w-12 items-center justify-center rounded-2xl bg-red/10 text-red">
        <Icon name="alert" className="h-6 w-6" />
      </span>
      <p className="max-w-md text-base font-semibold text-text">Couldn’t load this view</p>
      <p className="max-w-md text-sm leading-relaxed text-muted">{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={btnClass}>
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
      className={`surface card-hover rounded-3xl border border-border/70 border-l-4 p-5 ${styles[insight.level] || 'border-l-border'}`}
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
      style={{ background: `${color}1f`, borderColor: `${color}45`, color }}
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
  if (days != null && days < 0) {
    const base = status === 'partial' ? 'Partially paid · overdue' : 'Overdue'
    return {
      label: `${base} by ${plural(-days, 'day')}`,
      classes: 'border-red/40 bg-red/10 text-red',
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
