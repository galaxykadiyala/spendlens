import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, formatRupee, formatSignedRupee, signedAmount, txnTypeLabel,
  formatPct, formatMonth, plural, roundINR, sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, RoundingNote,
  thClass, tdClass, rowClass,
} from '../components/Common'
import { Avatar, TrendBadge } from '../components/ui'
import Icon from '../components/icons'
import { DonutChart } from '../components/Charts'

const RANGES = [
  { key: 'this_month', label: 'This Month' },
  { key: '3m', label: 'Last 3M' },
  { key: '6m', label: 'Last 6M' },
  { key: 'year', label: 'This Year' },
  { key: 'all', label: 'All' },
]

export default function Categories() {
  const [apiCats, setApiCats] = useState([])
  const [monthly, setMonthly] = useState([])
  const [summary, setSummary] = useState(null)
  const [loading, setLoading] = useState(true)
  const [range, setRange] = useState('all')
  const [selectedMonth, setSelectedMonth] = useState('')
  const [sortKey, setSortKey] = useState('total')
  const [sortDir, setSortDir] = useState('desc')
  const [expanded, setExpanded] = useState('')
  const [catTxns, setCatTxns] = useState([])
  const [catTxnsLoading, setCatTxnsLoading] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    Promise.all([api.categories(), api.monthly(), api.summary()])
      .then(([c, m, s]) => {
        setApiCats(c)
        setMonthly(m)
        setSummary(s)
      })
      .catch(() =>
        setError('Category data could not be fetched. Check that the backend is running, then try again.')
      )
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  // First month included for the selected range (YYYY-MM); null = all.
  const startMonth = useMemo(() => {
    if (range === 'all') return null
    const pad = (n) => String(n).padStart(2, '0')
    const now = new Date()
    const key = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`
    const back = (n) => key(new Date(now.getFullYear(), now.getMonth() - n, 1))
    return { this_month: key(now), '3m': back(3), '6m': back(6), year: back(12) }[range]
  }, [range])

  const allMonths = useMemo(
    () => [...new Set(monthly.map((r) => r.month))].sort(),
    [monthly]
  )
  // Newest-first list for the month dropdown.
  const monthsDesc = useMemo(() => [...allMonths].reverse(), [allMonths])

  // Category rows for the active scope (single month > range pills > all).
  const { cats, rangeLabel } = useMemo(() => {
    const income = summary?.monthly_income || 0
    // Per-category per-month totals across ALL data (for totals + MoM).
    const catMonth = {}
    for (const r of monthly) {
      catMonth[r.category] = catMonth[r.category] || {}
      catMonth[r.category][r.month] = (catMonth[r.category][r.month] || 0) + r.total
    }

    // Build category rows for a given (ascending) list of months in scope.
    const buildRows = (monthsInScope) => {
      const last = monthsInScope[monthsInScope.length - 1]
      const prev = last ? allMonths[allMonths.indexOf(last) - 1] : undefined
      const scope = new Set(monthsInScope)
      const totals = {}
      const extras = {}
      for (const r of monthly) {
        if (!scope.has(r.month)) continue
        totals[r.category] = (totals[r.category] || 0) + r.total
        const e = extras[r.category] || (extras[r.category] = { gross: 0, refunds: 0 })
        e.gross += Number(r.gross_spend) || 0
        e.refunds += Number(r.refunds) || 0
      }
      const grand = Object.values(totals).reduce((a, b) => a + b, 0) || 1
      const incomeBase = income * (monthsInScope.length || 1)
      return Object.entries(totals)
        .map(([category, total]) => {
          const cur = (catMonth[category] && catMonth[category][last]) || 0
          const pv = prev ? (catMonth[category] && catMonth[category][prev]) || 0 : 0
          let mom = null
          if (prev) mom = pv > 0 ? ((cur - pv) / pv) * 100 : cur > 0 ? 100 : 0
          return {
            category,
            gross_spend: Math.round((extras[category]?.gross || 0) * 100) / 100,
            refunds: Math.round((extras[category]?.refunds || 0) * 100) / 100,
            total: Math.round(total * 100) / 100,
            pct_of_total: Math.round((total / grand) * 1000) / 10,
            pct_of_income: incomeBase ? Math.round((total / incomeBase) * 1000) / 10 : 0,
            mom_change: mom == null ? null : Math.round(mom * 10) / 10,
          }
        })
        .sort((a, b) => b.total - a.total)
    }

    // A specific month overrides the range pills.
    if (selectedMonth) {
      return { cats: buildRows([selectedMonth]), rangeLabel: formatMonth(selectedMonth) }
    }
    // No range (or 'all') → use the server's all-time category data unchanged.
    if (range === 'all' || !range) {
      const lbl = allMonths.length
        ? `${formatMonth(allMonths[0])} – ${formatMonth(allMonths[allMonths.length - 1])}`
        : ''
      return { cats: apiCats, rangeLabel: lbl }
    }
    // A range pill → window of months.
    const rangeMonths = allMonths.filter((m) => m >= startMonth)
    const lbl = rangeMonths.length
      ? `${formatMonth(rangeMonths[0])} – ${formatMonth(rangeMonths[rangeMonths.length - 1])}`
      : 'No data in this range'
    return { cats: buildRows(rangeMonths), rangeLabel: lbl }
  }, [selectedMonth, range, apiCats, monthly, summary, startMonth, allMonths])

  const sorted = useMemo(() => {
    const arr = [...cats]
    arr.sort((a, b) => {
      const av = a[sortKey] ?? -Infinity
      const bv = b[sortKey] ?? -Infinity
      if (typeof av === 'string') return sortDir === 'asc' ? av.localeCompare(bv) : bv.localeCompare(av)
      return sortDir === 'asc' ? av - bv : bv - av
    })
    return arr
  }, [cats, sortKey, sortDir])

  // Fetch transactions for the expanded category whenever it changes.
  useEffect(() => {
    if (!expanded) { setCatTxns([]); return }
    setCatTxnsLoading(true)
    api.transactions({ category: expanded, per_page: 200, sort: 'amount', dir: 'DESC' })
      .then((d) => setCatTxns(d.transactions))
      .catch(() => setCatTxns([]))
      .finally(() => setCatTxnsLoading(false))
  }, [expanded])

  if (loading) return (<><PageHeader title="Categories" /><Loading /></>)
  if (error) return (<><PageHeader title="Categories" /><ErrorState message={error} onRetry={load} /></>)
  if (!apiCats.length) return (<><PageHeader title="Categories" /><EmptyState /></>)

  // Rounded once here so donut, rows and the footer total all agree.
  const donut = sorted.filter((c) => c.total > 0).slice(0, 8).map((c) => ({ name: c.category, value: roundINR(c.total) }))
  const breakdownTotal = sumRounded(sorted.map((c) => c.total))

  const toggleSort = (key) => {
    if (sortKey === key) setSortDir(sortDir === 'asc' ? 'desc' : 'asc')
    else {
      setSortKey(key)
      setSortDir('desc')
    }
  }

  const rowBg = (pctIncome) => {
    if (pctIncome > 15) return 'bg-red/10'
    if (pctIncome >= 10) return 'bg-accent/10'
    return 'bg-green/5'
  }

  const Th = ({ label, k, right }) => (
    <th
      scope="col"
      aria-sort={sortKey === k ? (sortDir === 'asc' ? 'ascending' : 'descending') : undefined}
      className={`${thClass} ${right ? 'text-right' : 'text-left'}`}
    >
      <button
        type="button"
        onClick={() => toggleSort(k)}
        aria-label={`Sort by ${label}`}
        className={`inline-flex items-center gap-1 transition-colors hover:text-text ${sortKey === k ? 'text-accent' : ''}`}
      >
        {label}
        {sortKey === k && (
          <Icon name={sortDir === 'asc' ? 'arrowUp' : 'arrowDown'} className="h-3.5 w-3.5" />
        )}
      </button>
    </th>
  )

  return (
    <>
      <PageHeader
        title="Categories"
        meta={[
          <span key="count">{plural(cats.length, 'category')}</span>,
          <span key="range"><strong>{selectedMonth ? formatMonth(selectedMonth) : rangeLabel}</strong></span>,
          <span key="total">{formatRupee(breakdownTotal)} total</span>,
        ]}
      />

      {/* Range pills + single-month selector */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {RANGES.map((r) => (
          <button
            key={r.key}
            type="button"
            aria-pressed={range === r.key && !selectedMonth}
            onClick={() => {
              setRange(r.key)
              setSelectedMonth('')
            }}
            className={`rounded-full px-3.5 py-1.5 text-[13px] font-medium shadow-sm transition-colors ${
              range === r.key && !selectedMonth
                ? 'border border-accent/50 bg-accent/15 font-semibold text-accent'
                : 'border border-border bg-surface/50 text-muted hover:border-faint/60 hover:text-text'
            }`}
          >
            {r.label}
          </button>
        ))}
        <select
          aria-label="Pick a single month"
          value={selectedMonth}
          onChange={(e) => {
            const m = e.target.value
            setSelectedMonth(m)
            setRange(m ? '' : 'all')
          }}
          className={`rounded-full border px-3.5 py-1.5 text-[13px] font-medium shadow-sm ${
            selectedMonth ? 'border-accent/50 bg-accent/15 text-accent' : 'border-border bg-card text-muted'
          }`}
        >
          <option value="">-- Pick month --</option>
          {monthsDesc.map((m) => (
            <option key={m} value={m}>
              {formatMonth(m)}
            </option>
          ))}
        </select>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
        <Card title="Spend split" subtitle="Top categories by share" className="lg:col-span-2">
          {donut.length ? (
            <DonutChart data={donut} height={320} />
          ) : (
            <p className="font-data text-sm text-muted">No spend in this range.</p>
          )}
        </Card>

        <Card title="Breakdown" subtitle="Select a category to see its transactions" className="lg:col-span-3">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] border-collapse">
              <caption className="sr-only">Spend breakdown by category; activate a row to see its transactions</caption>
              <thead>
                <tr className="border-b border-border">
                  <Th label="Category" k="category" />
                  <Th label="Total" k="total" right />
                  <Th label="% Total" k="pct_of_total" right />
                  <Th label="% Income" k="pct_of_income" right />
                  <Th label="MoM" k="mom_change" right />
                </tr>
              </thead>
              <tbody>
                {sorted.map((c) => {
                  const isOpen = expanded === c.category
                  const txnSum = sumRounded(catTxns.map((t) => signedAmount(t)))
                  return (
                    <Fragment key={c.category}>
                      <tr
                        onClick={() => setExpanded(isOpen ? '' : c.category)}
                        aria-expanded={isOpen}
                        className={`cursor-pointer ${rowClass} ${rowBg(c.pct_of_income)}`}
                      >
                        <td className={`${tdClass} text-left`}>
                          <span className="flex items-center gap-2.5">
                            <Avatar name={c.category} size={32} className="rounded-[10px]" />
                            <span className="font-semibold text-text">{c.category}</span>
                            <Icon
                              name="expand"
                              className={`h-4 w-4 text-faint transition-transform duration-200 ${isOpen ? 'rotate-90' : ''}`}
                            />
                          </span>
                        </td>
                        <td className={`${tdClass} whitespace-nowrap text-right font-medium text-text`}>
                          {formatRupee(c.total)}
                          {c.refunds > 0 && (
                            <span className="block font-data text-[11px] font-normal text-green">
                              −{formatRupee(c.refunds)} refunds
                            </span>
                          )}
                        </td>
                        <td className={`${tdClass} text-right text-muted`}>{formatPct(c.pct_of_total)}</td>
                        <td className={`${tdClass} text-right text-muted`}>{formatPct(c.pct_of_income)}</td>
                        <td className={`${tdClass} text-right`}>
                          {c.mom_change == null ? (
                            <span className="text-faint">—</span>
                          ) : (
                            <TrendBadge pct={c.mom_change} suffix="" />
                          )}
                        </td>
                      </tr>
                      {isOpen && (
                        <tr key={`${c.category}-txns`} className="border-b border-border/50">
                          <td colSpan={5} className="p-0">
                            <div className="bg-surface/50 px-4 py-3">
                              {catTxnsLoading ? (
                                <p className="font-data text-xs text-muted">Loading…</p>
                              ) : (
                                <>
                                  <p className="mb-2 font-data text-xs text-muted">
                                    {plural(catTxns.length, 'transaction')} · {formatRupee(txnSum)}
                                  </p>
                                  <div className="max-h-96 overflow-y-auto rounded-[14px] border border-border bg-card">
                                    <table className="w-full min-w-[440px] border-collapse">
                                      <thead>
                                        <tr className="sticky top-0 border-b border-border bg-card">
                                          <th className="px-3 py-1.5 text-left text-xs font-semibold text-muted">Date</th>
                                          <th className="px-3 py-1.5 text-left text-xs font-semibold text-muted">Description</th>
                                          <th className="px-3 py-1.5 text-left text-xs font-semibold text-muted">Type</th>
                                          <th className="px-3 py-1.5 text-right text-xs font-semibold text-muted">Amount</th>
                                        </tr>
                                      </thead>
                                      <tbody>
                                        {catTxns.map((t) => (
                                          <tr key={t.id} className="border-b border-border/40">
                                            <td className="px-3 py-1.5 font-data text-xs text-muted">{t.date}</td>
                                            <td className="px-3 py-1.5 font-sora text-xs text-text">{t.description}</td>
                                            <td className="px-3 py-1.5 font-data text-xs text-muted">{txnTypeLabel(t)}</td>
                                            <td className={`whitespace-nowrap px-3 py-1.5 text-right font-data text-xs ${signedAmount(t) < 0 ? 'text-green' : 'text-text'}`}>{formatSignedRupee(t)}</td>
                                          </tr>
                                        ))}
                                        {catTxns.length === 0 && (
                                          <tr>
                                            <td colSpan={4} className="px-3 py-4 text-center font-data text-xs text-muted">
                                              No transactions found.
                                            </td>
                                          </tr>
                                        )}
                                      </tbody>
                                    </table>
                                  </div>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
                {sorted.length === 0 && (
                  <tr>
                    <td colSpan={5} className="px-3 py-6 text-center font-data text-sm text-muted">
                      No spend in this range.
                    </td>
                  </tr>
                )}
              </tbody>
              {sorted.length > 0 && (
                <tfoot>
                  <tr className="border-t border-border">
                    <td className={`${tdClass} font-sora text-muted`}>
                      Total ({plural(sorted.length, 'category')})
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right font-medium text-accent`}>
                      {formatRupee(breakdownTotal)}
                    </td>
                    <td colSpan={3} />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
          <RoundingNote className="mt-3" />
        </Card>
      </div>
    </>
  )
}
