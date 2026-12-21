import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts'
import {
  api, formatINR, formatRupee, formatMonth, formatMonthShort, colorFor, plural, roundINR,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, thClass, tdClass, rowClass,
} from '../components/Common'
import { TooltipBox } from '../components/Charts'
import WhichCard from '../components/WhichCard'

/** Rates arrive as numbers like 1.5; show at most two decimals, no trailing zeros. */
function formatRate(n) {
  const num = Number(n)
  if (!Number.isFinite(num)) return '—'
  return String(Math.round(num * 100) / 100)
}

export default function Rewards() {
  const [summary, setSummary] = useState([])
  const [rates, setRates] = useState([])
  const [optimize, setOptimize] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    Promise.all([api.rewards.summary(), api.rewards.rates(), api.rewards.optimize()])
      .then(([s, r, o]) => {
        setSummary(s)
        setRates(r)
        setOptimize(o)
      })
      .catch(() => setError('Rewards data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  // Latest month's earned per card (for the overview cards).
  const latestEarned = useMemo(() => {
    const m = {}
    for (const row of summary) {
      if (!m[row.card] || row.statement_month > m[row.card].month) {
        m[row.card] = { month: row.statement_month, earned: row.earned }
      }
    }
    return m
  }, [summary])

  // Trend data: [{ month, <card>: closing_balance, ... }]
  const { trend, cards } = useMemo(() => {
    const byMonth = {}
    const cardSet = new Set()
    for (const row of summary) {
      cardSet.add(row.card)
      byMonth[row.statement_month] = byMonth[row.statement_month] || { month: row.statement_month }
      byMonth[row.statement_month][row.card] = roundINR(row.closing_balance)
    }
    const trend = Object.values(byMonth).sort((a, b) => a.month.localeCompare(b.month))
    return { trend, cards: [...cardSet].sort() }
  }, [summary])

  if (loading) return (<><PageHeader title="Rewards" /><Loading /></>)
  if (error) return (<><PageHeader title="Rewards" /><ErrorState message={error} onRetry={load} /></>)

  if (!summary.length) {
    return (
      <>
        <PageHeader title="Rewards" />
        <WhichCard className="mb-6" />
        <EmptyState message="No statement rewards data yet. Rewards are extracted automatically when you re-parse your statements; configure card rates on the Cards page to use the picker above." />
      </>
    )
  }

  const topRate = rates.length ? rates[0].rate_per_100 : null
  const crowded = trend.length > 7

  return (
    <>
      <PageHeader
        title="Rewards"
        subtitle={`${plural(cards.length, 'card')} · ${plural(summary.length, 'statement month')} tracked`}
      />

      <WhichCard className="mb-6" />

      {/* Section 1 — Points Overview */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {rates.map((r) => (
          <div key={r.card} className="surface relative overflow-hidden rounded-2xl border border-border/80 p-5">
            <span aria-hidden="true" className="absolute inset-x-0 top-0 h-0.5 bg-accent" />
            <div className="truncate font-sora text-sm font-semibold text-text" title={r.card}>
              {r.card}
            </div>
            <div className="mt-2 font-data text-[32px] font-medium leading-tight tracking-tight text-accent">
              {formatINR(r.latest_balance)}
            </div>
            <div className="font-data text-xs text-faint">points balance</div>
            <div className="mt-3 flex flex-wrap justify-between gap-2 font-data text-xs">
              <span className="text-muted">
                +{formatINR(latestEarned[r.card]?.earned || 0)} in{' '}
                {latestEarned[r.card] ? formatMonth(latestEarned[r.card].month) : 'latest month'}
              </span>
              <span className="text-green">{formatRate(r.rate_per_100)} pts / ₹100</span>
            </div>
          </div>
        ))}
      </div>

      {/* Section 2 — Points Trend */}
      <Card title="Points Balance Trend" subtitle="Closing points balance per statement month" className="mt-6">
        <div role="img" aria-label="Line chart of points balance per card over time">
          <ResponsiveContainer width="100%" height={340}>
            <LineChart data={trend} margin={{ left: 4, right: 12, top: 8, bottom: crowded ? 8 : 0 }}>
              <CartesianGrid stroke="rgba(148, 163, 184, 0.14)" vertical={false} />
              <XAxis
                dataKey="month"
                tick={{ fontSize: 11, fill: '#8fa2bc', fontFamily: 'DM Mono, monospace' }}
                tickLine={false}
                axisLine={{ stroke: 'rgba(148, 163, 184, 0.14)' }}
                tickFormatter={formatMonthShort}
                interval={0}
                angle={crowded ? -35 : 0}
                textAnchor={crowded ? 'end' : 'middle'}
                height={crowded ? 52 : 30}
                tickMargin={8}
              />
              <YAxis
                tick={{ fontSize: 11, fill: '#8fa2bc', fontFamily: 'DM Mono, monospace' }}
                tickLine={false}
                axisLine={false}
                width={64}
                tickFormatter={(v) => formatINR(v)}
              />
              <Tooltip
                content={<TooltipBox unit="pts" labelFormatter={formatMonth} />}
                cursor={{ stroke: 'rgba(251,191,36,0.35)', strokeDasharray: '4 4' }}
              />
              <Legend
                verticalAlign="top"
                align="right"
                iconType="circle"
                iconSize={8}
                wrapperStyle={{ fontSize: 11, fontFamily: 'Sora, sans-serif', color: '#a3b3c9', paddingBottom: 12 }}
              />
              {cards.map((c, i) => (
                <Line
                  key={c}
                  type="monotone"
                  dataKey={c}
                  name={c}
                  stroke={colorFor(c, i)}
                  strokeWidth={2.5}
                  dot={{ r: 2.5, strokeWidth: 0, fill: colorFor(c, i) }}
                  activeDot={{ r: 4 }}
                  connectNulls
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      </Card>

      {/* Section 3 — Reward Rates */}
      <Card title="Reward Rates" className="mt-6">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse">
            <caption className="sr-only">Reward earn rates by card</caption>
            <thead>
              <tr className="border-b border-border">
                <th scope="col" className={`${thClass} text-left`}>Card</th>
                <th scope="col" className={`${thClass} text-right`}>Points Earned</th>
                <th scope="col" className={`${thClass} text-right`}>Total Spend</th>
                <th scope="col" className={`${thClass} text-right`}>Rate (pts/₹100)</th>
                <th scope="col" className={`${thClass} text-right`}>Latest Balance</th>
              </tr>
            </thead>
            <tbody>
              {rates.map((r) => {
                const isTop = topRate != null && r.rate_per_100 === topRate && r.rate_per_100 > 0
                return (
                  <tr key={r.card} className={`${rowClass} ${isTop ? 'bg-accent/[0.07]' : ''}`}>
                    <td className={`${tdClass} font-sora text-text`}>
                      {r.card}
                      {isTop && (
                        <span className="ml-2 rounded-full border border-accent/40 bg-accent/10 px-2 py-0.5 font-sora text-[11px] text-accent">
                          Best rate
                        </span>
                      )}
                    </td>
                    <td className={`${tdClass} text-right text-text`}>{formatINR(r.total_points)}</td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>
                      {formatRupee(r.total_spend)}
                    </td>
                    <td className={`${tdClass} text-right ${isTop ? 'font-medium text-accent' : 'text-text'}`}>
                      {formatRate(r.rate_per_100)}
                    </td>
                    <td className={`${tdClass} text-right text-muted`}>{formatINR(r.latest_balance)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Section 4 — Category Optimizer */}
      <Card title="Category Optimizer" subtitle="Which card earns most in each category" className="mt-6">
        {optimize.length === 0 ? (
          <p className="font-data text-sm text-muted">
            Parse more statements to unlock category optimization.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] border-collapse">
              <caption className="sr-only">Best-earning card per category</caption>
              <thead>
                <tr className="border-b border-border">
                  <th scope="col" className={`${thClass} text-left`}>Category</th>
                  <th scope="col" className={`${thClass} text-left`}>Best Card</th>
                  <th scope="col" className={`${thClass} text-right`}>Rate (pts/₹100)</th>
                  <th scope="col" className={`${thClass} text-left`}>All Cards Ranked</th>
                </tr>
              </thead>
              <tbody>
                {optimize.map((o) => (
                  <tr key={o.category} className={rowClass}>
                    <td className={`${tdClass} font-sora text-text`}>{o.category}</td>
                    <td className={`${tdClass} font-sora font-medium text-accent`}>{o.best_card}</td>
                    <td className={`${tdClass} text-right text-text`}>{formatRate(o.rate_per_100)}</td>
                    <td className={`${tdClass} font-data text-xs leading-relaxed text-muted`}>
                      {o.all_cards.map((c) => `${c.card} (${formatRate(c.rate)})`).join(' · ')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  )
}
