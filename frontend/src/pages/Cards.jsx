import { useCallback, useEffect, useState } from 'react'
import { api, formatRupee, formatPct, plural, roundINR, sumRounded } from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, RoundingNote,
} from '../components/Common'
import { HorizontalBarChart, DonutChart } from '../components/Charts'

export default function Cards() {
  const [cards, setCards] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.cards()
      .then(setCards)
      .catch(() => setError('Card data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  if (loading) return (<><PageHeader title="Cards" /><Loading /></>)
  if (error) return (<><PageHeader title="Cards" /><ErrorState message={error} onRetry={load} /></>)
  if (!cards.length) return (<><PageHeader title="Cards" /><EmptyState /></>)

  // Headline total is the sum of the rounded per-card totals shown below,
  // and each share is derived from those same rounded figures.
  const rounded = cards.map((c) => ({ ...c, total: roundINR(c.total) }))
  const grandTotal = sumRounded(rounded.map((c) => c.total))
  const barData = rounded.map((c) => ({ name: c.card, total: c.total }))

  return (
    <>
      <PageHeader
        title="Cards"
        subtitle={`${plural(cards.length, 'card')} · ${formatRupee(grandTotal)} net spend (refunds netted)`}
      />

      <Card title="Spend by Card">
        <HorizontalBarChart
          data={barData}
          dataKey="total"
          nameKey="name"
          seriesName="Spend"
          height={Math.max(220, cards.length * 48)}
        />
        <RoundingNote className="mt-2" />
      </Card>

      <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
        {rounded.map((c) => (
          <Card key={c.card} title={c.card}>
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-data text-2xl font-medium tracking-tight text-text">
                {formatRupee(c.total)}
              </span>
              <span className="font-data text-xs text-muted">
                {formatPct(grandTotal ? (c.total / grandTotal) * 100 : 0)} of spend
              </span>
            </div>
            <p className="mb-3 font-data text-xs text-muted">
              Gross {formatRupee(c.gross_spend ?? c.total)}
              {c.refunds > 0 && <> · Refunds <span className="text-green">−{formatRupee(c.refunds)}</span></>}
              {c.cashback > 0 && <> · Cashback <span className="text-green">−{formatRupee(c.cashback)}</span></>}
              {(c.fees > 0 || c.interest > 0) && (
                <> · Fees+interest {formatRupee((c.fees || 0) + (c.interest || 0))} · Net cost {formatRupee(c.net_cost ?? c.total)}</>
              )}
            </p>
            <DonutChart
              data={c.categories.filter((x) => x.total > 0).slice(0, 6).map((x) => ({ name: x.category, value: roundINR(x.total) }))}
              height={220}
            />
          </Card>
        ))}
      </div>
    </>
  )
}
