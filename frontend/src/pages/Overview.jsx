import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, formatINR, formatMonth, formatRupee, formatDate, daysUntil,
  plural, roundINR, sumRounded,
} from '../api'
import StatCard from '../components/StatCard'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, InsightCard,
  RoundingNote, selectClass, thClass, tdClass, rowClass,
} from '../components/Common'
import { DonutChart, IncomeSpendBar } from '../components/Charts'

/**
 * Reconciliation counts, if the backend provides them. Accepts the shapes
 * the summary/statements payloads may take and returns null when there is
 * nothing to show, so older backends simply omit the badge.
 */
function reconciliationCounts(summary, statementsData) {
  const pick = (obj, keys) => {
    for (const k of keys) {
      if (obj && obj[k] != null && Number.isFinite(Number(obj[k]))) return Number(obj[k])
    }
    return null
  }
  const sources = [
    summary?.reconciliation,
    summary?.statement_reconciliation,
    summary?.statements_summary,
    statementsData?.reconciliation,
    statementsData?.summary,
    statementsData?.counts,
  ]
  for (const src of sources) {
    if (!src || typeof src !== 'object' || Array.isArray(src)) continue
    const ok = pick(src, ['ok', 'matched', 'reconciled', 'passed', 'clean'])
    const warn = pick(src, ['warn', 'warning', 'warnings', 'mismatch', 'mismatched', 'unreconciled', 'partial', 'failed'])
    if (ok != null || warn != null) return { ok: ok || 0, warn: warn || 0 }
  }

  const list = Array.isArray(statementsData)
    ? statementsData
    : statementsData?.statements || statementsData?.items || summary?.statements
  if (Array.isArray(list) && list.length) {
    let ok = 0
    let warn = 0
    let seen = 0
    for (const s of list) {
      const status = String(
        s?.reconciliation_status || s?.reconciliation || s?.status || s?.match_status || ''
      ).toLowerCase()
      if (!status) continue
      seen += 1
      if (/(warn|mismatch|partial|fail|unreconcil|differ|discrep)/.test(status)) warn += 1
      else if (/(ok|match|reconcil|pass|clean|exact)/.test(status)) ok += 1
      else seen -= 1
    }
    if (seen > 0) return { ok, warn }
  }
  return null
}

function dueStatus(item) {
  const status = String(item.status || '').toLowerCase()
  const days = daysUntil(item.due_date)
  if (/(paid|settled|cleared)/.test(status)) {
    return { label: 'Paid', classes: 'border-green/40 bg-green/10 text-green' }
  }
  if (/(overdue|late|missed)/.test(status) || (days != null && days < 0)) {
    const label = days != null && days < 0 ? `Overdue by ${plural(-days, 'day')}` : 'Overdue'
    return { label, classes: 'border-red/40 bg-red/10 text-red' }
  }
  if (days === 0) return { label: 'Due today', classes: 'border-red/40 bg-red/10 text-red' }
  if (days === 1) return { label: 'Due tomorrow', classes: 'border-accent/40 bg-accent/10 text-accent' }
  if (days != null && days <= 7) {
    return { label: `Due in ${plural(days, 'day')}`, classes: 'border-accent/40 bg-accent/10 text-accent' }
  }
  if (days != null) return { label: `Due in ${plural(days, 'day')}`, classes: 'border-border bg-surface/60 text-muted' }
  return { label: item.status || 'Due', classes: 'border-border bg-surface/60 text-muted' }
}

function DueSoon({ items }) {
  const sorted = [...items].sort((a, b) =>
    String(a.due_date || '9999').localeCompare(String(b.due_date || '9999'))
  )
  const totalDue = sumRounded(sorted.map((i) => i.total_due))
  return (
    <Card
      title="Due Soon"
      subtitle={
        sorted.length
          ? `${plural(sorted.length, 'payment')} · ${formatRupee(totalDue)} total due`
          : undefined
      }
      className="mt-6"
    >
      {sorted.length === 0 ? (
        <p className="font-data text-sm text-muted">
          Nothing due soon — no upcoming statement payments found.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse">
            <caption className="sr-only">Upcoming statement payments</caption>
            <thead>
              <tr className="border-b border-border">
                <th scope="col" className={`${thClass} text-left`}>Card</th>
                <th scope="col" className={`${thClass} text-left`}>Statement</th>
                <th scope="col" className={`${thClass} text-left`}>Due date</th>
                <th scope="col" className={`${thClass} text-right`}>Total due</th>
                <th scope="col" className={`${thClass} text-right`}>Minimum due</th>
                <th scope="col" className={`${thClass} text-right`}>Status</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((item, i) => {
                const st = dueStatus(item)
                return (
                  <tr key={`${item.card}-${item.statement_month || item.due_date || i}`} className={rowClass}>
                    <td className={`${tdClass} font-sora text-text`}>{item.card || '—'}</td>
                    <td className={`${tdClass} text-muted`}>
                      {item.statement_month ? formatMonth(item.statement_month) : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-muted`}>
                      {item.due_date ? formatDate(item.due_date) : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right font-medium text-text`}>
                      {item.total_due != null ? formatRupee(item.total_due) : '—'}
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>
                      {item.minimum_due != null ? formatRupee(item.minimum_due) : '—'}
                    </td>
                    <td className={`${tdClass} text-right`}>
                      <span
                        className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 font-sora text-xs ${st.classes}`}
                      >
                        {st.label}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
            {sorted.length > 1 && (
              <tfoot>
                <tr className="border-t border-border">
                  <td colSpan={3} className={`${tdClass} font-sora text-muted`}>
                    Total due
                  </td>
                  <td className={`${tdClass} whitespace-nowrap text-right font-medium text-accent`}>
                    {formatRupee(totalDue)}
                  </td>
                  <td colSpan={2} />
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
    </Card>
  )
}

export default function Overview() {
  const [summary, setSummary] = useState(null)
  const [statementsData, setStatementsData] = useState(null)
  const [monthly, setMonthly] = useState([]) // [{month, category, total}]
  const [insights, setInsights] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [fromMonth, setFromMonth] = useState('')
  const [toMonth, setToMonth] = useState('')
  const [spendMode, setSpendMode] = useState('net') // 'net' | 'gross'

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    // Statements are optional: a missing endpoint must not break the page.
    api.statements().then(setStatementsData).catch(() => setStatementsData(null))
    Promise.all([api.summary(), api.monthly(), api.insights()])
      .then(([s, m, i]) => {
        setSummary(s)
        setMonthly(m)
        setInsights(i)
      })
      .catch(() => setError('The summary could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const months = useMemo(() => {
    const set = new Set(monthly.map((r) => r.month))
    return [...set].sort()
  }, [monthly])

  // Default the range to the full span once data loads.
  useEffect(() => {
    if (months.length && !fromMonth) {
      setFromMonth(months[0])
      setToMonth(months[months.length - 1])
    }
  }, [months]) // eslint-disable-line react-hooks/exhaustive-deps

  // Derived stats for the selected range. Every figure is rounded first and
  // totals are sums of those rounded figures, so the headline, the chart
  // and the table below always reconcile to the rupee.
  const view = useMemo(() => {
    const income = roundINR(summary?.monthly_income)
    const inRange = (m) => (!fromMonth || m >= fromMonth) && (!toMonth || m <= toMonth)
    const monthTotals = {}
    const catTotals = {}
    const breakdown = {
      gross: 0, refunds: 0, cashback: 0, reversals: 0,
      fees: 0, interest: 0, payments: 0, net: 0, netCost: 0,
    }
    for (const r of monthly) {
      if (!inRange(r.month)) continue
      const net = Number(r.net_spend ?? r.total) || 0
      const gross = Number(r.gross_spend ?? r.total) || 0
      const value = spendMode === 'gross' ? gross : net
      monthTotals[r.month] = (monthTotals[r.month] || 0) + value
      catTotals[r.category] = (catTotals[r.category] || 0) + value
      breakdown.gross += gross
      breakdown.refunds += Number(r.refunds) || 0
      breakdown.cashback += Number(r.cashback) || 0
      breakdown.reversals += Number(r.reversals) || 0
      breakdown.fees += Number(r.fees) || 0
      breakdown.interest += Number(r.interest) || 0
      breakdown.payments += Number(r.payments) || 0
      breakdown.net += net
      breakdown.netCost += Number(r.net_cost ?? net) || 0
    }
    for (const k of Object.keys(breakdown)) breakdown[k] = roundINR(breakdown[k])
    const monthList = Object.keys(monthTotals).sort()
    const rows = monthList.map((m, i) => {
      const total = roundINR(monthTotals[m])
      const prev = i > 0 ? roundINR(monthTotals[monthList[i - 1]]) : null
      const delta = prev ? ((total - prev) / prev) * 100 : null
      return { month: m, total, delta }
    })
    const total = sumRounded(rows.map((r) => r.total))
    const n = monthList.length || 1
    const monthlyAvg = roundINR(total / n)
    const totalIncome = income * n
    const savingsRate = totalIncome ? ((totalIncome - total) / totalIncome) * 100 : 0
    const top6 = Object.entries(catTotals)
      .map(([name, value]) => ({ name, value: roundINR(value) }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 6)
    return { income, total, n, monthlyAvg, savingsRate, top6, rows, breakdown }
  }, [monthly, fromMonth, toMonth, summary, spendMode])

  if (loading) return (<><PageHeader title="Overview" /><Loading /></>)
  if (error) return (<><PageHeader title="Overview" /><ErrorState message={error} onRetry={load} /></>)
  if (!summary || summary.transaction_count === 0) {
    return (
      <>
        <PageHeader title="Overview" />
        <EmptyState />
      </>
    )
  }

  const fullRange = fromMonth === months[0] && toMonth === months[months.length - 1]
  const dueSoon = Array.isArray(summary.due_soon) ? summary.due_soon : null
  const reconciliation = reconciliationCounts(summary, statementsData)

  return (
    <>
      <PageHeader
        title="Overview"
        subtitle={`${formatMonth(fromMonth)} → ${formatMonth(toMonth)} · ${plural(view.n, 'month')} · ${plural(summary.card_count, 'card')}`}
      >
        <label htmlFor="overview-from" className="font-data text-xs text-muted">From</label>
        <select
          id="overview-from"
          value={fromMonth}
          onChange={(e) => setFromMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
        <label htmlFor="overview-to" className="font-data text-xs text-muted">To</label>
        <select
          id="overview-to"
          value={toMonth}
          onChange={(e) => setToMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
        <div className="flex rounded-full border border-border p-0.5" role="group" aria-label="Gross or net spend">
          {['net', 'gross'].map((mode) => (
            <button
              key={mode}
              type="button"
              aria-pressed={spendMode === mode}
              onClick={() => setSpendMode(mode)}
              className={`rounded-full px-3 py-1 font-sora text-xs capitalize transition-colors ${
                spendMode === mode
                  ? 'bg-accent/15 font-semibold text-accent'
                  : 'text-muted hover:text-text'
              }`}
            >
              {mode}
            </button>
          ))}
        </div>
      </PageHeader>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard
          label={spendMode === 'gross' ? 'Gross Spend' : 'Net Spend'}
          prefix="₹"
          value={formatINR(view.total)}
          sub={spendMode === 'gross'
            ? 'before refunds & cashback'
            : 'debits − refunds − cashback − reversals'}
          accent="accent"
        />
        <StatCard
          label="Monthly Avg"
          prefix="₹"
          value={formatINR(view.monthlyAvg)}
          sub={`over ${plural(view.n, 'month')}`}
        />
        <StatCard
          label="Savings Rate"
          value={`${view.savingsRate.toFixed(1)}%`}
          sub={`income ${formatRupee(view.income)}/mo`}
          accent={view.savingsRate >= 40 ? 'green' : view.savingsRate < 0 ? 'red' : 'text'}
        />
      </div>

      <div
        className="mt-4 flex flex-wrap gap-x-5 gap-y-1.5 font-data text-xs text-muted"
        aria-label="Spend breakdown for selected range"
      >
        <span>Gross <span className="text-text">{formatRupee(view.breakdown.gross)}</span></span>
        <span>Refunds <span className="text-green">−{formatRupee(view.breakdown.refunds)}</span></span>
        <span>Cashback <span className="text-green">−{formatRupee(view.breakdown.cashback)}</span></span>
        <span>Reversals <span className="text-green">−{formatRupee(view.breakdown.reversals)}</span></span>
        <span>Net <span className="text-text">{formatRupee(view.breakdown.net)}</span></span>
        <span>Fees + interest <span className="text-text">{formatRupee(view.breakdown.fees + view.breakdown.interest)}</span></span>
        <span>Net cost <span className="text-text">{formatRupee(view.breakdown.netCost)}</span></span>
        <span>Payments (excluded) <span className="text-faint">{formatRupee(view.breakdown.payments)}</span></span>
      </div>

      {reconciliation && (
        <div
          className="mt-4 flex flex-wrap items-center gap-2 font-data text-xs"
          aria-label="Statement reconciliation summary"
        >
          <span className="font-sora text-[11px] font-semibold uppercase tracking-[0.09em] text-faint">
            Statement reconciliation
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-green/40 bg-green/10 px-2.5 py-1 text-green">
            <span aria-hidden="true">✓</span>
            {plural(reconciliation.ok, 'statement')} reconciled
          </span>
          {reconciliation.warn > 0 && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-accent/10 px-2.5 py-1 text-accent">
              <span aria-hidden="true">⚠</span>
              {plural(reconciliation.warn, 'statement')} need{reconciliation.warn === 1 ? 's' : ''} a look
            </span>
          )}
        </div>
      )}

      {dueSoon && <DueSoon items={dueSoon} />}

      <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Income vs Spend (monthly avg)">
          <IncomeSpendBar income={view.income} spend={view.monthlyAvg} />
          <div className="mt-2 flex flex-wrap justify-between gap-2 font-data text-xs">
            <span className="text-accent">Spent {formatRupee(view.monthlyAvg)}</span>
            <span className="text-green">
              Saved {formatRupee(Math.max(view.income - view.monthlyAvg, 0))}
            </span>
            <span className="text-faint">of {formatRupee(view.income)} income</span>
          </div>
        </Card>

        <Card title="Top 6 Categories (selected range)">
          {view.top6.length ? <DonutChart data={view.top6} /> : (
            <p className="font-data text-sm text-muted">No spend in this range.</p>
          )}
        </Card>
      </div>

      <Card title={spendMode === 'gross' ? 'Gross Spend by Month' : 'Net Spend by Month'} className="mt-6">
        <div className="max-h-80 overflow-auto">
          <table className="w-full min-w-[420px] border-collapse">
            <caption className="sr-only">Spend per month in the selected range</caption>
            <thead>
              <tr className="sticky top-0 z-10 border-b border-border bg-card">
                <th scope="col" className={`${thClass} text-left`}>Month</th>
                <th scope="col" className={`${thClass} text-right`}>Spend</th>
                <th scope="col" className={`${thClass} text-right`}>vs prev</th>
              </tr>
            </thead>
            <tbody>
              {view.rows.map((r) => (
                <tr key={r.month} className={rowClass}>
                  <td className={`${tdClass} text-text`}>{formatMonth(r.month)}</td>
                  <td className={`${tdClass} text-right text-text`}>{formatRupee(r.total)}</td>
                  <td className={`${tdClass} text-right`}>
                    {r.delta == null ? (
                      <span className="text-faint">—</span>
                    ) : (
                      <span className={r.delta > 0 ? 'text-red' : r.delta < 0 ? 'text-green' : 'text-muted'}>
                        {r.delta > 0 ? '+' : ''}{r.delta.toFixed(0)}%
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="border-t border-border">
                <td className={`${tdClass} font-sora text-muted`}>
                  Total ({plural(view.n, 'month')})
                </td>
                <td className={`${tdClass} text-right font-medium text-accent`}>
                  {formatRupee(view.total)}
                </td>
                <td />
              </tr>
            </tfoot>
          </table>
        </div>
        <RoundingNote className="mt-3" />
      </Card>

      <h2 className="mb-3 mt-8 font-sora text-[13px] font-semibold uppercase tracking-[0.09em] text-muted">
        Top Insights {fullRange ? '' : '(across all statements)'}
      </h2>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {insights.slice(0, 3).map((ins, i) => (
          <InsightCard key={i} insight={ins} />
        ))}
        {insights.length === 0 && (
          <p className="font-data text-sm text-muted">No insights yet.</p>
        )}
      </div>
    </>
  )
}
