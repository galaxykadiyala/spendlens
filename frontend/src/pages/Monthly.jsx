import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, formatRupee, formatSignedRupee, signedAmount, txnTypeLabel, colorFor,
  formatMonth, formatMonthShort, plural, roundINR, sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, RoundingNote,
  selectClass, thClass, tdClass, rowClass,
} from '../components/Common'
import { StackedAreaChart } from '../components/Charts'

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

  const chartData = useMemo(() => {
    const inRange = (m) => (!startMonth || m >= startMonth) && (!endMonth || m <= endMonth)
    const byMonth = {}
    rows.forEach((r) => {
      if (!inRange(r.month)) return
      byMonth[r.month] = byMonth[r.month] || { month: r.month }
      byMonth[r.month][r.category] = (byMonth[r.month][r.category] || 0) + (Number(r.total) || 0)
    })
    // Round each stacked segment first; the total line is the sum of the
    // rounded segments, so line, tooltip and stack always agree.
    return Object.values(byMonth)
      .sort((a, b) => a.month.localeCompare(b.month))
      .map((row) => {
        const out = { month: row.month, __total: 0 }
        for (const cat of categories) {
          if (row[cat] != null) {
            out[cat] = roundINR(row[cat])
            out.__total += out[cat]
          }
        }
        return out
      })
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
        subtitle={`${plural(chartData.length, 'month')} · ${formatRupee(rangeTotal)} net total (refunds netted) · click a month to expand it`}
      >
        <label htmlFor="monthly-from" className="font-data text-xs text-muted">From</label>
        <select
          id="monthly-from"
          value={startMonth}
          onChange={(e) => setStartMonth(e.target.value)}
          className={selectClass}
        >
          {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
        </select>
        <label htmlFor="monthly-to" className="font-data text-xs text-muted">To</label>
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
        subtitle="Stacked areas are categories; the amber line is each month’s total. Every month in range is labelled."
      >
        <StackedAreaChart
          data={chartData}
          categories={categories}
          onMonthClick={loadMonth}
          xTickFormatter={formatMonthShort}
        />
        <RoundingNote className="mt-2" />
      </Card>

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
