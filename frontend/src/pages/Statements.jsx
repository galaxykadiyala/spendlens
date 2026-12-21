import { useCallback, useEffect, useState } from 'react'
import {
  api, formatDate, formatMonth, formatRupee, plural, sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, PaymentStatusBadge,
  btnClass, inputClass, thClass, tdClass, rowClass,
} from '../components/Common'

function previousMonthValue() {
  const now = new Date()
  const d = new Date(now.getFullYear(), now.getMonth() - 1, 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

function daysLabel(item) {
  const days = item.days_until
  if (days == null) return null
  if (days < 0) return `overdue by ${plural(-days, 'day')}`
  if (days === 0) return 'due today'
  if (days === 1) return 'due tomorrow'
  return `due in ${plural(days, 'day')}`
}

function LatestCard({ item }) {
  const paid = item.amount_paid || 0
  const remaining = item.amount_remaining
  const total = item.total_due
  const pctPaid = total > 0 ? Math.min(100, Math.max(0, (paid / total) * 100)) : null
  return (
    <Card title={item.card || 'Unknown card'}>
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-data text-2xl font-medium tracking-tight text-text">
          {total != null ? formatRupee(total) : '—'}
        </span>
        <PaymentStatusBadge item={item} />
      </div>
      <dl className="space-y-1.5 font-data text-[13px] text-muted">
        <div className="flex justify-between gap-3">
          <dt>Statement</dt>
          <dd className="text-text">
            {item.statement_month ? formatMonth(item.statement_month) : '—'}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt>Minimum due</dt>
          <dd className="text-text">
            {item.minimum_due != null
              ? formatRupee(item.minimum_due)
              : item.minimum_due_unknown ? 'unknown' : '—'}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt>Due date</dt>
          <dd className={item.is_overdue ? 'font-medium text-red' : 'text-text'}>
            {item.due_date
              ? formatDate(item.due_date)
              : item.due_date_estimated
                ? `${formatDate(item.due_date_estimated)} (estimated)`
                : '—'}
            {item.due_date && daysLabel(item) && (
              <span className="text-faint"> · {daysLabel(item)}</span>
            )}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt>Paid so far</dt>
          <dd className="text-text">
            {formatRupee(paid)}
            {item.last_payment_date && (
              <span className="text-faint">
                {' '}· last {formatDate(item.last_payment_date)}
              </span>
            )}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt>Remaining</dt>
          <dd className="text-text">
            {remaining != null ? formatRupee(remaining) : '—'}
          </dd>
        </div>
      </dl>
      {pctPaid != null && (
        <div
          className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface"
          role="progressbar"
          aria-valuenow={Math.round(pctPaid)}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={`${item.card} paid ${Math.round(pctPaid)}%`}
        >
          <div
            className={`h-full rounded-full ${item.payment_status === 'paid' ? 'bg-green' : 'bg-accent'}`}
            style={{ width: `${pctPaid}%` }}
          />
        </div>
      )}
      {item.stale_suspected && (
        <p className="mt-3 font-data text-[11px] leading-relaxed text-amber">
          Identical dues repeated from last month — these header figures
          may be stale, so this is not counted as overdue.
        </p>
      )}
      {item.minimum_due_unknown && (
        <p className="mt-3 font-data text-[11px] leading-relaxed text-faint">
          Minimum due could not be read reliably (it exceeded the total
          due), so it is shown as unknown.
        </p>
      )}
      {item.payment_status === 'unknown' && !item.stale_suspected && (
        <p className="mt-3 font-data text-[11px] leading-relaxed text-faint">
          No payment seen in parsed statements yet — it may be paid but
          not yet visible, so this is not proof it is unpaid.
        </p>
      )}
    </Card>
  )
}

function ReportGenerator() {
  const [month, setMonth] = useState(previousMonthValue)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')

  const generate = async () => {
    setBusy(true)
    setError('')
    setResult(null)
    try {
      setResult(await api.generateReport(month))
    } catch {
      setError('Report could not be generated. Check the month and that the backend is running.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card
      title="Month-end report"
      subtitle="Markdown summary written to data/reports/ on this machine"
      className="mt-6"
    >
      <div className="flex flex-wrap items-center gap-2">
        <label className="font-data text-sm text-muted" htmlFor="report-month">
          Month
        </label>
        <input
          id="report-month"
          type="month"
          value={month}
          onChange={(e) => setMonth(e.target.value)}
          className={inputClass}
        />
        <button type="button" onClick={generate} disabled={busy || !month} className={btnClass}>
          {busy ? 'Generating…' : 'Generate report'}
        </button>
        {month && (
          <a href={api.reportUrl(month)} className={btnClass} download>
            Download markdown
          </a>
        )}
      </div>
      {result && (
        <p className="mt-3 font-data text-[13px] text-green" role="status">
          Wrote {result.path}
        </p>
      )}
      {error && (
        <p className="mt-3 font-data text-[13px] text-red" role="alert">{error}</p>
      )}
      <p className="mt-3 font-data text-[11px] leading-relaxed text-faint">
        Same report from the terminal: <code>python report.py --month {month || 'YYYY-MM'}</code>
      </p>
    </Card>
  )
}

export default function Statements() {
  const [latest, setLatest] = useState([])
  const [history, setHistory] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    Promise.all([api.statementsLatest(), api.statements()])
      .then(([latestRows, allRows]) => {
        setLatest(Array.isArray(latestRows) ? latestRows : [])
        setHistory(Array.isArray(allRows) ? allRows : [])
      })
      .catch(() => setError('Statement data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  if (loading) return (<><PageHeader title="Statements" /><Loading /></>)
  if (error) return (<><PageHeader title="Statements" /><ErrorState message={error} onRetry={load} /></>)
  if (!latest.length) {
    return (
      <>
        <PageHeader title="Statements" />
        <EmptyState message="No statement records yet. Parse statements first — each file's total due, minimum due and due date will show up here." />
        <ReportGenerator />
      </>
    )
  }

  const totalDue = sumRounded(latest.map((i) => i.total_due))
  const totalRemaining = sumRounded(
    latest.filter((i) => i.payment_status !== 'paid').map((i) => i.amount_remaining)
  )
  const overdue = latest.filter((i) => i.is_overdue)

  return (
    <>
      <PageHeader
        title="Statements"
        subtitle={
          `${plural(latest.length, 'card')} · ${formatRupee(totalDue)} latest total due · ` +
          `${formatRupee(totalRemaining)} remaining` +
          (overdue.length ? ` · ${plural(overdue.length, 'card')} overdue` : '')
        }
      />

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
        {latest.map((item) => (
          <LatestCard key={`${item.card}-${item.id || item.due_date}`} item={item} />
        ))}
      </div>

      <p className="mt-4 font-data text-[11px] leading-relaxed text-faint">
        Payment status is a heuristic: payment rows from later parsed
        statements are matched to the oldest open bill first. Paid means
        payments cover the total due; unknown means no payment has been
        seen yet and parsed data does not cover past the due date.
      </p>

      <ReportGenerator />

      {history.length > 0 && (
        <Card title="All statements" subtitle={plural(history.length, 'statement')} className="mt-6">
          <div className="table-scroll">
            <table className="w-full min-w-[760px] border-collapse">
              <caption className="sr-only">All parsed statements</caption>
              <thead>
                <tr className="border-b border-border">
                  <th scope="col" className={`${thClass} text-left`}>Card</th>
                  <th scope="col" className={`${thClass} text-left`}>Statement</th>
                  <th scope="col" className={`${thClass} text-left`}>Due date</th>
                  <th scope="col" className={`${thClass} text-right`}>Total due</th>
                  <th scope="col" className={`${thClass} text-right`}>Minimum due</th>
                  <th scope="col" className={`${thClass} text-right`}>Paid</th>
                  <th scope="col" className={`${thClass} text-right`}>Remaining</th>
                  <th scope="col" className={`${thClass} text-right`}>Payment</th>
                  <th scope="col" className={`${thClass} text-right`}>Reconciled</th>
                </tr>
              </thead>
              <tbody>
                {history.map((item, i) => (
                  <tr key={`${item.source_file || item.card}-${item.id || i}`} className={rowClass}>
                    <td className={`${tdClass} font-sora text-text`}>{item.card || '—'}</td>
                    <td className={`${tdClass} whitespace-nowrap text-muted`}>
                      {item.statement_month ? formatMonth(item.statement_month) : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-muted`}>
                      {item.due_date
                        ? formatDate(item.due_date)
                        : item.due_date_estimated
                          ? `${formatDate(item.due_date_estimated)} (est.)`
                          : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right font-medium text-text`}>
                      {item.total_due != null ? formatRupee(item.total_due) : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>
                      {item.minimum_due != null
                        ? formatRupee(item.minimum_due)
                        : item.minimum_due_unknown ? 'unknown' : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>
                      {formatRupee(item.amount_paid || 0)}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>
                      {item.amount_remaining != null ? formatRupee(item.amount_remaining) : '—'}
                    </td>
                    <td className={`${tdClass} text-right`}>
                      <PaymentStatusBadge item={item} />
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>
                      {item.status || 'unknown'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  )
}
