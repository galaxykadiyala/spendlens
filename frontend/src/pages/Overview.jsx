import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, formatINR, formatMonth, formatRupee, formatDate,
  plural, roundINR, sumRounded, colorFor,
} from '../api'
import StatCard from '../components/StatCard'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, InsightCard,
  PaymentStatusBadge, RoundingNote, selectClass, thClass, tdClass, rowClass,
} from '../components/Common'
import { IncomeSpendBar } from '../components/Charts'
import { AreaSpark, Avatar, ProgressRing, SectionHeader, Stagger, TrendBadge } from '../components/ui'
import Icon from '../components/icons'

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

function DueSoon({ items }) {
  // Defensive: never chase zero/credit balances, unknown-status or
  // stale-suspected statements, even if an older backend sends them.
  const actionable = items.filter((i) =>
    (i.payment_status === 'unpaid' || i.payment_status === 'partial')
    && (i.amount_remaining ?? i.total_due ?? 0) > 0
    && !i.stale_suspected)
  const sorted = [...actionable].sort((a, b) =>
    String(a.due_date || a.due_date_estimated || '9999')
      .localeCompare(String(b.due_date || b.due_date_estimated || '9999'))
  )
  const totalRemaining = sumRounded(
    sorted.map((i) => (i.amount_remaining != null ? i.amount_remaining : i.total_due))
  )
  return (
    <section aria-label="Payments due soon">
      <SectionHeader
        title="Due soon"
        subtitle={
          sorted.length
            ? `${plural(sorted.length, 'payment')} · ${formatRupee(totalRemaining)} remaining`
            : 'No upcoming statement payments found.'
        }
      />
      {sorted.length > 0 && (
        <div className="no-scrollbar -mx-1 flex gap-3 overflow-x-auto px-1 pb-1">
          {sorted.map((item, i) => (
            <Stagger key={`${item.card}-${item.statement_month || item.due_date || i}`} index={i} className="min-w-[240px] flex-1">
              <article className="surface card-hover h-full rounded-[22px] border border-border/70 p-4">
                <div className="flex items-center gap-3">
                  <Avatar name={item.card || 'Card'} size={38} />
                  <div className="min-w-0">
                    <p className="truncate text-sm font-bold tracking-tight text-text">{item.card || '—'}</p>
                    <p className="text-[12.5px] text-faint">
                      {item.statement_month ? formatMonth(item.statement_month) : 'Statement'}
                      {item.due_date
                        ? ` · due ${formatDate(item.due_date)}`
                        : item.due_date_estimated
                          ? ` · due ~${formatDate(item.due_date_estimated)} (estimated)`
                          : ''}
                    </p>
                  </div>
                </div>
                <p className="font-data mt-3 text-[26px] font-bold leading-none tracking-tight text-text">
                  {formatRupee(item.amount_remaining != null ? item.amount_remaining : item.total_due)}
                </p>
                <p className="mt-1 text-[12.5px] text-muted">
                  of {item.total_due != null ? formatRupee(item.total_due) : '—'} total
                  {item.minimum_due != null
                    ? ` · min ${formatRupee(item.minimum_due)}`
                    : item.minimum_due_unknown ? ' · min unknown' : ''}
                </p>
                <div className="mt-3">
                  <PaymentStatusBadge item={item} />
                </div>
              </article>
            </Stagger>
          ))}
        </div>
      )}
    </section>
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
    // One payload for banner, KPIs, chart and table: monthly rows
    // ride inside the summary response. The separate monthly call is
    // only a fallback for older backends.
    Promise.all([api.summary(), api.insights()])
      .then(async ([s, i]) => {
        setSummary(s)
        setMonthly(Array.isArray(s.monthly_rows) ? s.monthly_rows : await api.monthly())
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
      fees: 0, interest: 0, payments: 0, unmatched: 0, net: 0, netCost: 0,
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
      breakdown.unmatched += Number(r.unmatched_credits) || 0
      breakdown.net += net
      breakdown.netCost += Number(r.net_cost ?? net) || 0
    }
    for (const k of Object.keys(breakdown)) breakdown[k] = roundINR(breakdown[k])
    // Full range: gross/net-cost pills use the same per-card rounded
    // headline totals as the Cards page, not a re-rounded month sum.
    if (fromMonth === months[0] && toMonth === months[months.length - 1]) {
      if (summary?.gross_spend != null) breakdown.gross = roundINR(summary.gross_spend)
      if (summary?.net_cost != null) breakdown.netCost = roundINR(summary.net_cost)
      if (summary?.total_spend != null) breakdown.net = roundINR(summary.total_spend)
    }
    const observed = Object.keys(monthTotals).sort()
    const monthList = []
    if (observed.length) {
      const start = Number(observed[0].slice(0, 4)) * 12 + Number(observed[0].slice(5, 7)) - 1
      const end = Number(observed[observed.length - 1].slice(0, 4)) * 12 + Number(observed[observed.length - 1].slice(5, 7)) - 1
      for (let i = start; i <= end; i += 1) {
        monthList.push(`${String(Math.floor(i / 12)).padStart(4, '0')}-${String(i % 12 + 1).padStart(2, '0')}`)
      }
    }
    const rows = monthList.map((m, i) => {
      const total = roundINR(monthTotals[m])
      const prev = i > 0 ? roundINR(monthTotals[monthList[i - 1]]) : null
      const delta = prev ? ((total - prev) / prev) * 100 : null
      return { month: m, total, delta }
    })
    // Full-range headline comes from the backend summary: the sum of
    // per-card totals rounded to rupees, exactly what the Cards page
    // adds up. A partial range sums its rounded month rows instead.
    const fullRange = fromMonth === months[0] && toMonth === months[months.length - 1]
    const headline = spendMode === 'gross' ? summary?.gross_spend : summary?.total_spend
    const total = fullRange && headline != null
      ? roundINR(headline)
      : sumRounded(rows.map((r) => r.total))
    const n = monthList.length
    const now = new Date()
    const currentMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
    const isPartialMonth = monthList[monthList.length - 1] === currentMonth
      && new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate() !== now.getDate()
    const completeRows = isPartialMonth ? rows.slice(0, -1) : rows
    const avgRows = completeRows.length ? completeRows : rows
    const monthlyAvg = roundINR(sumRounded(avgRows.map((r) => r.total)) / (avgRows.length || 1))
    const sortedTotals = avgRows.map((r) => r.total).sort((a, b) => a - b)
    const mid = Math.floor(sortedTotals.length / 2)
    const monthlyMedian = roundINR(sortedTotals.length
      ? (sortedTotals.length % 2 ? sortedTotals[mid] : (sortedTotals[mid - 1] + sortedTotals[mid]) / 2)
      : 0)
    const savingsRate = income ? ((income - monthlyAvg) / income) * 100 : 0
    // Top movers: category change between the last two months in range.
    const lastMonth = monthList[monthList.length - 1]
    const prevMonth = monthList[monthList.length - 2]
    const catByMonth = {}
    for (const r of monthly) {
      if (!inRange(r.month)) continue
      const value = spendMode === 'gross'
        ? Number(r.gross_spend ?? r.total) || 0
        : Number(r.net_spend ?? r.total) || 0
      catByMonth[r.month] = catByMonth[r.month] || {}
      catByMonth[r.month][r.category] = (catByMonth[r.month][r.category] || 0) + value
    }
    const moverCats = new Set([
      ...Object.keys(catByMonth[lastMonth] || {}),
      ...Object.keys(catByMonth[prevMonth] || {}),
    ])
    const movers = [...moverCats]
      .map((name) => {
        const current = roundINR(catByMonth[lastMonth]?.[name] || 0)
        const previous = roundINR(catByMonth[prevMonth]?.[name] || 0)
        return { name, current, previous, change: current - previous }
      })
      .filter((m) => m.change !== 0)
      .sort((a, b) => Math.abs(b.change) - Math.abs(a.change))
      .slice(0, 4)
    const latestDelta = rows.length > 1 ? rows[rows.length - 1].delta : null
    const top6 = Object.entries(catTotals)
      .map(([name, value]) => ({ name, value: roundINR(value) }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 6)
    return { income, total, n, monthlyAvg, monthlyMedian, avgMonthCount: avgRows.length, partialMonth: isPartialMonth ? currentMonth : null, savingsRate, top6, rows, breakdown, movers, latestDelta, lastMonth }
  }, [monthly, months, fromMonth, toMonth, summary, spendMode])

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

  const topCategory = view.top6[0]
  const topShare = topCategory && view.total
    ? Math.round((topCategory.value / view.total) * 100)
    : 0
  const insightLine = view.latestDelta != null && topCategory
    ? `${spendMode === 'gross' ? 'Gross' : 'Net'} spend ${view.latestDelta >= 0 ? 'rose' : 'fell'} ${Math.abs(view.latestDelta).toFixed(0)}% in ${formatMonth(view.lastMonth)} vs the month before. ${topCategory.name} is your biggest category at ${topShare}% of the selected range.`
    : topCategory
      ? `${topCategory.name} is your biggest category at ${topShare}% of spend in the selected range.`
      : 'Parse statements to see what is driving your spend.'

  return (
    <>
      <PageHeader
        title="Overview"
        meta={[
          <span key="range"><strong>{formatMonth(fromMonth)} → {formatMonth(toMonth)}</strong></span>,
          <span key="months">{plural(view.n, 'month')}</span>,
          <span key="cards">{plural(summary.card_count, 'card')}</span>,
          <span key="mode">{spendMode} spend</span>,
          ...(summary.data_as_of
            ? [<span key="asof">data as of {String(summary.data_as_of).slice(0, 10)}</span>]
            : []),
          ...(summary.rules_version
            ? [<span key="rules">rules {summary.rules_version}</span>]
            : []),
          ...(summary.subscriptions_count != null
            ? [<span key="subs">{plural(summary.subscriptions_count, 'subscription')} detected</span>]
            : []),
        ]}
      >
        <label htmlFor="overview-from" className="text-[13px] font-medium text-muted">From</label>
        <select
          id="overview-from"
          value={fromMonth}
          onChange={(e) => setFromMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
        <label htmlFor="overview-to" className="text-[13px] font-medium text-muted">To</label>
        <select
          id="overview-to"
          value={toMonth}
          onChange={(e) => setToMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
        <div className="flex rounded-full border border-border bg-card p-0.5 shadow-sm" role="group" aria-label="Gross or net spend">
          {['net', 'gross'].map((mode) => (
            <button
              key={mode}
              type="button"
              aria-pressed={spendMode === mode}
              onClick={() => setSpendMode(mode)}
              className={`rounded-full px-3.5 py-1 text-[13px] capitalize transition-colors ${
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

      {/* Insight feed lead: one plain-language read of the range. */}
      <Stagger index={0}>
        <div className="flex items-start gap-3 rounded-[22px] border border-accent/35 bg-gradient-to-r from-accent/[0.14] via-accent/[0.08] to-accent-2/[0.10] px-5 py-4 shadow-card">
          <span aria-hidden="true" className="bg-gradient-accent mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl shadow-glow">
            <Icon name="spark" className="h-5 w-5" />
          </span>
          <p className="text-[15px] leading-relaxed text-text">{insightLine}</p>
        </div>
      </Stagger>

      {Array.isArray(summary.rent_warnings) && summary.rent_warnings.length > 0 && (
        <div className="mt-4 rounded-[22px] border border-amber/40 bg-amber/10 px-5 py-4 text-sm text-text" role="alert">
          <strong>Possible duplicate rent:</strong>{' '}
          {summary.rent_warnings.map((w) => `${formatMonth(w.month)} has ${w.count} rent payments totalling ${formatRupee(w.total)}`).join('; ')}.
          Nothing was removed automatically.
        </div>
      )}

      {/* Hero net-spend card + savings ring / monthly average rail. */}
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Stagger index={1} className="lg:col-span-2">
          <section className="surface card-hover relative h-full overflow-hidden rounded-[26px] border border-border/70 p-6 pb-0">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="text-[13px] font-semibold text-muted">
                  {spendMode === 'gross' ? 'Gross spend' : 'Net spend'} · selected range
                </p>
                <p className="font-data mt-1 text-[44px] font-bold leading-none tracking-tight text-text sm:text-[52px]">
                  ₹{formatINR(view.total)}
                </p>
                <p className="mt-2 text-[13px] text-faint">
                  {spendMode === 'gross'
                    ? 'Before refunds and cashback; fees shown separately'
                    : 'Debits − refunds − cashback − reversals · excludes fees + interest'}
                </p>
              </div>
              <TrendBadge pct={view.latestDelta} />
            </div>
            <div className="-mx-6 mt-4">
              <AreaSpark data={view.rows.map((r) => r.total)} height={92} />
            </div>
            <div
              className="flex flex-wrap gap-1.5 border-t border-border/60 py-4"
              aria-label="Spend breakdown for selected range"
            >
              <span className="pill">Gross <strong>{formatRupee(view.breakdown.gross)}</strong></span>
              <span className="pill">Refunds <strong className="text-green">−{formatRupee(view.breakdown.refunds)}</strong></span>
              <span className="pill">Cashback <strong className="text-green">−{formatRupee(view.breakdown.cashback)}</strong></span>
              <span className="pill">Reversals <strong className="text-green">−{formatRupee(view.breakdown.reversals)}</strong></span>
              <span className="pill">Fees + interest (not in net spend) <strong>{formatRupee(view.breakdown.fees + view.breakdown.interest)}</strong></span>
              <span className="pill">Net cost incl. fees <strong>{formatRupee(view.breakdown.netCost)}</strong></span>
              <span className="pill">Payments excluded <strong>{formatRupee(view.breakdown.payments)}</strong></span>
              {view.breakdown.unmatched > 0 && (
                <span className="pill border-amber/40 bg-amber/10 text-amber">
                  Unmatched credits excluded <strong>{formatRupee(view.breakdown.unmatched)}</strong>
                </span>
              )}
            </div>
          </section>
        </Stagger>

        <Stagger index={2}>
          <div className="grid h-full grid-cols-1 gap-4">
            <section className="surface card-hover flex items-center gap-4 rounded-[26px] border border-border/70 p-5">
              <ProgressRing
                pct={Math.max(0, Math.min(view.savingsRate, 100))}
                size={92}
                label={`${view.savingsRate.toFixed(0)}%`}
                sublabel="saved"
                color={view.savingsRate >= 0 ? 'rgb(var(--c-green))' : 'rgb(var(--c-red))'}
              />
              <div>
                <p className="text-[13px] font-semibold text-muted">Savings rate</p>
                <p className="mt-1 text-sm leading-relaxed text-faint">
                  Income {formatRupee(view.income)}/mo vs {formatRupee(view.monthlyAvg)} average spend.
                </p>
              </div>
            </section>
            <StatCard
              label="Monthly average"
              prefix="₹"
              value={formatINR(view.monthlyAvg)}
              sub={`median ${formatRupee(view.monthlyMedian)} · ${plural(view.avgMonthCount, 'complete month')}${view.partialMonth ? ` · ${formatMonth(view.partialMonth)} partial, excluded` : ''}`}
              spark={view.rows.map((r) => r.total)}
            />
          </div>
        </Stagger>
      </div>

      {reconciliation && (
        <div
          className="mt-4 flex flex-wrap items-center gap-2 text-[13px]"
          aria-label="Statement reconciliation summary"
        >
          <span className="font-medium text-faint">Statement reconciliation</span>
          <span className="pill border-green/40 bg-green/10 text-green">
            <Icon name="check" className="h-3.5 w-3.5" />
            {plural(reconciliation.ok, 'statement')} reconciled
          </span>
          {reconciliation.warn > 0 && (
            <span className="pill border-amber/40 bg-amber/10 text-amber">
              {plural(reconciliation.warn, 'statement')} need{reconciliation.warn === 1 ? 's' : ''} a look
            </span>
          )}
        </div>
      )}

      {Array.isArray(summary.unmatched_credits) && summary.unmatched_credits.length > 0 && (
        <section className="surface mt-4 rounded-[22px] border border-amber/40 p-5" aria-label="Unmatched credits needing review">
          <p className="text-sm font-semibold text-text">
            Unmatched credits — excluded from net spend, please review
          </p>
          <p className="mt-1 text-[13px] text-faint">
            These credits have no explicit refund wording and no matching
            original purchase, so they are not netted. Largest first.
          </p>
          <ul className="mt-3 space-y-1.5 text-sm">
            {summary.unmatched_credits.slice(0, 5).map((c) => (
              <li key={c.id} className="flex flex-wrap gap-x-3">
                <span className="font-data font-bold text-text">{formatRupee(c.amount)}</span>
                <span className="text-muted">{c.description}</span>
                <span className="text-faint">{c.card} · {c.date}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {dueSoon && <DueSoon items={dueSoon} />}

      {/* Top movers + category rings. */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div>
          <SectionHeader title="Top movers" subtitle="Biggest category changes vs the previous month" />
          <section className="surface rounded-[22px] border border-border/70 p-2">
            {view.movers.length === 0 && (
              <p className="px-4 py-5 text-sm text-muted">Not enough months in range to compare.</p>
            )}
            {view.movers.map((m, i) => (
              <Stagger key={m.name} index={i}>
                <div className="flex items-center gap-3 rounded-2xl px-3 py-2.5 transition-colors hover:bg-surface/70">
                  <Avatar name={m.name} size={38} />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-semibold text-text">{m.name}</p>
                    <p className="text-[12.5px] text-faint">
                      {formatRupee(m.previous)} → {formatRupee(m.current)}
                    </p>
                  </div>
                  <span className={`font-data text-sm font-bold ${m.change > 0 ? 'text-red' : 'text-green'}`}>
                    {m.change > 0 ? '+' : '−'}{formatRupee(Math.abs(m.change))}
                  </span>
                </div>
              </Stagger>
            ))}
          </section>
        </div>

        <div>
          <SectionHeader title="Where it goes" subtitle="Share of spend by category, selected range" />
          <section className="surface rounded-[22px] border border-border/70 p-5">
            {view.top6.length === 0 ? (
              <p className="text-sm text-muted">No spend in this range.</p>
            ) : (
              <div className="grid grid-cols-3 gap-x-2 gap-y-5">
                {view.top6.map((c, i) => (
                  <Stagger key={c.name} index={i} className="flex flex-col items-center gap-2 text-center">
                    <ProgressRing
                      pct={view.total ? (c.value / view.total) * 100 : 0}
                      size={78}
                      stroke={7}
                      color={colorFor(c.name, i)}
                    />
                    <span className="max-w-full">
                      <span className="block truncate text-[12.5px] font-semibold text-text">{c.name}</span>
                      <span className="font-data block text-[12px] text-faint">{formatRupee(c.value)}</span>
                    </span>
                  </Stagger>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      <div className="mt-4">
        <Card title="Income vs spend" subtitle="Monthly average in the selected range">
          <IncomeSpendBar income={view.income} spend={view.monthlyAvg} />
          <div className="mt-2 flex flex-wrap justify-between gap-2 text-[13px]">
            <span className="font-medium text-accent">Spent {formatRupee(view.monthlyAvg)}</span>
            <span className="font-medium text-green">
              Saved {formatRupee(Math.max(view.income - view.monthlyAvg, 0))}
            </span>
            <span className="text-faint">of {formatRupee(view.income)} income</span>
          </div>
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

      <SectionHeader
        title="Top insights"
        subtitle={fullRange ? undefined : 'Across all statements'}
      />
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
