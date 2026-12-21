import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, formatRupee, formatSignedRupee, signedAmount, txnTypeLabel, colorFor,
  formatMonth, formatMonthShort, plural, roundINR, sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, RoundingNote,
  selectClass, thClass, tdClass, rowClass,
} from '../components/Common'
import { StackedBarChart } from '../components/Charts'
import { SectionHeader, Stagger } from '../components/ui'

export default function Monthly() {
  const [rows, setRows] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [startMonth, setStartMonth] = useState('')
  const [endMonth, setEndMonth] = useState('')
  const [selectedMonth, setSelectedMonth] = useState(null)
  const [monthTxns, setMonthTxns] = useState([])
  const [txnsLoading, setTxnsLoading] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.monthly()
      .then(setRows)
      .catch(() => setError('Monthly data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const { months, categories } = useMemo(() => {
    const mset = new Set()
    const cset = new Set()
    rows.forEach((r) => {
      mset.add(r.month)
      cset.add(r.category)
    })
    return { months: [...mset].sort(), categories: [...cset].sort() }
  }, [rows])

  // Initialise the date range once data loads.
  useEffect(() => {
    if (months.length && !startMonth) {
      setStartMonth(months[0])
      setEndMonth(months[months.length - 1])
    }
  }, [months]) // eslint-disable-line react-hooks/exhaustive-deps

  // Trend chart: top 5 categories by range total + one "Other" bucket.
  // Plotting every category turns the stack into spaghetti; the heatmap
  // below still breaks out the top 8 individually.
  const { chartData, chartCategories, fullData } = useMemo(() => {
    const inRange = (m) => (!startMonth || m >= startMonth) && (!endMonth || m <= endMonth)
    const byMonth = {}
    const catTotals = {}
    rows.forEach((r) => {
      if (!inRange(r.month)) return
      byMonth[r.month] = byMonth[r.month] || { month: r.month }
      byMonth[r.month][r.category] =
        (byMonth[r.month][r.category] || 0) + (Number(r.total) || 0)
      catTotals[r.category] = (catTotals[r.category] || 0) + (Number(r.total) || 0)
    })
    const ranked = Object.entries(catTotals)
      .filter(([, total]) => total > 0)
      .sort((a, b) => b[1] - a[1])
      .map(([cat]) => cat)
    const top = ranked.slice(0, 5)
    const hasOther = ranked.length > top.length
    const series = hasOther ? [...top, 'Other'] : top
    // Round each stacked segment first; the total line is the sum of the
    // rounded segments, so line, tooltip and stack always agree.
    const sorted = Object.values(byMonth).sort((a, b) =>
      a.month.localeCompare(b.month)
    )
    const full = sorted.map((row) => {
      const out = { month: row.month, __total: 0 }
      for (const cat of categories) {
        if (row[cat] != null) {
          out[cat] = roundINR(row[cat])
          out.__total += out[cat]
        }
      }
      return out
    })
    const data = sorted.map((row) => {
      // Zero-fill every series so legend, stack order and tooltip are
      // the same for every month (a missing key drops the series).
      const out = { month: row.month, __total: 0 }
      for (const cat of series) out[cat] = 0
      let other = 0
      for (const cat of categories) {
        if (row[cat] == null) continue
        const value = roundINR(row[cat])
        out.__total += value
        if (top.includes(cat)) out[cat] = value
        else other += value
      }
      if (hasOther) out.Other = other
      return out
    })
    return { chartData: data, chartCategories: series, fullData: full }
  }, [rows, startMonth, endMonth, categories])

  const rangeTotal = sumRounded(chartData.map((d) => d.__total))
  const txnTotal = sumRounded(monthTxns.map((t) => signedAmount(t)))

  const loadMonth = (month) => {
    setSelectedMonth(month)
    setTxnsLoading(true)
    api.transactions({ month, per_page: 500, sort: 'amount', dir: 'DESC' })
      .then((d) => setMonthTxns(d.transactions))
      .catch(() => setMonthTxns([]))
      .finally(() => setTxnsLoading(false))
  }

  if (loading) return (<><PageHeader title="Monthly Trends" /><Loading /></>)
  if (error) return (<><PageHeader title="Monthly Trends" /><ErrorState message={error} onRetry={load} /></>)
  if (!rows.length) return (<><PageHeader title="Monthly Trends" /><EmptyState /></>)

  return (
    <>
      <PageHeader
        title="Monthly Trends"
        meta={[
          <span key="months">{plural(chartData.length, 'month')}</span>,
          <span key="total"><strong>{formatRupee(rangeTotal)}</strong> net total</span>,
          <span key="hint">click a month to expand it</span>,
        ]}
      >
        <label htmlFor="monthly-from" className="text-[13px] font-medium text-muted">From</label>
        <select
          id="monthly-from"
          value={startMonth}
          onChange={(e) => setStartMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
        <label htmlFor="monthly-to" className="text-[13px] font-medium text-muted">To</label>
        <select
          id="monthly-to"
          value={endMonth}
          onChange={(e) => setEndMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
      </PageHeader>

      <Card
        title="Spend by Category"
        subtitle="Stacked bars for the top 5 categories plus Other (everything else); the accent line is each month’s total. Every month in range is labelled."
      >
        <StackedBarChart
          data={chartData}
          categories={chartCategories}
          onMonthClick={loadMonth}
          xTickFormatter={formatMonthShort}
        />
        <RoundingNote className="mt-2" />
      </Card>

      {/* Category x month heatmap: intensity = share of the hottest cell. */}
      <SectionHeader
        title="Category heatmap — top 8 categories"
        subtitle="The 8 highest-spend categories in range. Darker cells mean heavier spend that month; a dashed “—” cell means no spend. Click a cell to expand the month."
      />
      <section className="surface max-w-full overflow-x-auto rounded-[22px] border border-border/70 p-4">
        {(() => {
          const topCats = [...categories]
            .map((cat) => ({
              cat,
              total: fullData.reduce((acc, d) => acc + (d[cat] || 0), 0),
            }))
            .filter((c) => c.total > 0)
            .sort((a, b) => b.total - a.total)
            .slice(0, 8)
          const hottest = Math.max(
            1,
            ...topCats.flatMap(({ cat }) => fullData.map((d) => d[cat] || 0))
          )
          return (
            <table className="w-full min-w-[560px] border-separate" style={{ borderSpacing: 3 }}>
              <caption className="sr-only">Spend heatmap by category and month</caption>
              <thead>
                <tr>
                  <th scope="col" className="sticky left-0 z-10 bg-card px-2 text-left text-[12.5px] font-semibold text-faint">Category</th>
                  {chartData.map((d) => (
                    <th key={d.month} scope="col" className="px-1 text-center text-[12px] font-semibold text-faint">
                      {formatMonthShort(d.month)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {topCats.map(({ cat }, ri) => (
                  <tr key={cat}>
                    <th scope="row" className="sticky left-0 z-10 max-w-[150px] truncate bg-card px-2 text-left text-[13px] font-semibold text-text">
                      <span
                        aria-hidden="true"
                        className="mr-2 inline-block h-2.5 w-2.5 rounded-full align-middle"
                        style={{ background: colorFor(cat, ri) }}
                      />
                      {cat}
                    </th>
                    {fullData.map((d) => {
                      const value = d[cat] || 0
                      const intensity = value / hottest
                      return (
                        <td key={d.month} className="p-0">
                          <button
                            type="button"
                            onClick={() => loadMonth(d.month)}
                            aria-label={value
                              ? `${cat}, ${formatMonth(d.month)}: ${formatRupee(value)}`
                              : `${cat}, ${formatMonth(d.month)}: no spend`}
                            title={value
                              ? `${cat} · ${formatMonth(d.month)} · ${formatRupee(value)}`
                              : `${cat} · ${formatMonth(d.month)} · no spend`}
                            className="font-data block h-10 w-full min-w-[52px] rounded-[10px] px-1 text-[11.5px] font-semibold transition-transform hover:scale-[1.04]"
                            style={value ? {
                              background: `color-mix(in srgb, ${colorFor(cat, ri)} ${Math.round(14 + intensity * 76)}%, rgb(var(--c-card)))`,
                              color: intensity > 0.55 ? 'rgb(var(--c-on-accent))' : 'rgb(var(--c-muted))',
                            } : {
                              // Zero is not a small value: dashed, muted
                              // and translucent in both themes.
                              background: 'transparent',
                              border: '1px dashed rgb(var(--c-border))',
                              color: 'rgb(var(--c-faint))',
                              opacity: 0.55,
                            }}
                          >
                            {value ? formatRupee(value).replace('₹', '₹') : '—'}
                          </button>
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          )
        })()}
      </section>

      {selectedMonth && (
        <Card
          title={`Transactions — ${formatMonth(selectedMonth)}`}
          subtitle={
            txnsLoading
              ? 'Loading…'
              : `${plural(monthTxns.length, 'transaction')} · ${formatRupee(txnTotal)}`
          }
          className="mt-6"
        >
          {txnsLoading ? (
            <p role="status" className="font-data text-sm text-muted">Loading transactions…</p>
          ) : monthTxns.length === 0 ? (
            <p className="font-data text-sm text-muted">No transactions for this month.</p>
          ) : (
            <div className="max-h-96 overflow-auto">
              <table className="w-full min-w-[620px] border-collapse">
                <caption className="sr-only">
                  Transactions in {formatMonth(selectedMonth)}
                </caption>
                <thead>
                  <tr className="sticky top-0 z-10 border-b border-border bg-card">
                    <th scope="col" className={`${thClass} text-left`}>Date</th>
                    <th scope="col" className={`${thClass} text-left`}>Description</th>
                    <th scope="col" className={`${thClass} text-left`}>Category</th>
                    <th scope="col" className={`${thClass} text-left`}>Type</th>
                    <th scope="col" className={`${thClass} text-right`}>Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {monthTxns.map((t) => (
                    <tr key={t.id} className={rowClass}>
                      <td className={`${tdClass} whitespace-nowrap text-muted`}>{t.date}</td>
                      <td className={`${tdClass} font-sora text-text`}>{t.description}</td>
                      <td className={`${tdClass}`}>
                        <span style={{ color: colorFor(t.category) }}>{t.category}</span>
                      </td>
                      <td className={`${tdClass} text-muted`}>{txnTypeLabel(t)}</td>
                      <td className={`${tdClass} whitespace-nowrap text-right ${signedAmount(t) < 0 ? 'text-green' : 'text-text'}`}>
                        {formatSignedRupee(t)}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t border-border">
                    <td colSpan={4} className={`${tdClass} font-sora text-muted`}>
                      Total ({plural(monthTxns.length, 'transaction')})
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right font-medium text-accent`}>
                      {formatRupee(txnTotal)}
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </Card>
      )}
    </>
  )
}
