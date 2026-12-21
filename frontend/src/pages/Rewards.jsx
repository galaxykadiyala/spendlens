import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts'
import {
  api, formatINR, formatRupee, formatMonth, formatMonthShort, colorFor, plural, roundINR,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, thClass, tdClass, rowClass,
  Takeaway, Chip, Disclosure, BarRow,
} from '../components/Common'
import { TooltipBox } from '../components/Charts'
import { Avatar, SectionHeader, Stagger } from '../components/ui'
import WhichCard from '../components/WhichCard'
import { chartColors, useTheme } from '../theme'

function formatRate(n) {
  const num = Number(n)
  if (!Number.isFinite(num)) return '—'
  return String(Math.round(num * 100) / 100)
}

/** Winner tile: category, big return %, winning card. Runner-up on hover/expand. */
function MatrixTile({ row, maxPct }) {
  const runner = row.ranked?.[1]
  return (
    <div className="surface card-hover rounded-[22px] border border-border/70 p-5">
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-semibold text-muted">{row.category}</p>
        <Chip tone="green">Best</Chip>
      </div>
      <p className="mt-2 font-data text-[40px] font-bold leading-none tracking-tight text-text">
        {formatRate(row.best_return_pct)}<span className="text-xl text-faint">%</span>
      </p>
      <p className="mt-1 text-xs text-faint">back, at best redemption</p>
      <div className="mt-4 flex items-center gap-2.5">
        <Avatar name={row.best_card} size={34} />
        <p className="min-w-0 truncate font-semibold text-text" title={row.best_card}>{row.best_card}</p>
      </div>
      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface-2" aria-hidden="true">
        <div className="h-full rounded-full bg-accent" style={{ width: `${maxPct ? (row.best_return_pct / maxPct) * 100 : 0}%` }} />
      </div>
      {runner && (
        <p className="mt-2 truncate text-xs text-faint" title={`${runner.card} · ${formatRate(runner.return_pct)}%`}>
          Next: {runner.card} · {formatRate(runner.return_pct)}%
        </p>
      )}
      {row.ranked?.length > 2 && (
        <Disclosure title="All cards" hint={`${row.ranked.length}`} className="mt-3">
          <ul className="space-y-1.5 text-sm">
            {row.ranked.map((c) => (
              <li key={c.card} className="flex justify-between gap-3">
                <span className="truncate text-muted">{c.card}</span>
                <span className="font-data font-semibold text-text">{formatRate(c.return_pct)}%</span>
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
    </div>
  )
}

function ActionColumn({ title, tone, items, empty }) {
  return (
    <div className="surface rounded-[22px] border border-border/70 p-5">
      <Chip tone={tone}>{title}</Chip>
      {items.length ? (
        <ul className="mt-4 space-y-3">
          {items.slice(0, 5).map((item, i) => (
            <li key={i} className="text-sm leading-relaxed text-text">
              <span className="font-semibold">{item.card}</span>
              <span className="text-muted"> — {item.text}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-4 text-sm text-muted">{empty}</p>
      )}
      {items.length > 5 && (
        <Disclosure title={`${items.length - 5} more`} className="mt-4">
          <ul className="space-y-2 text-sm text-muted">
            {items.slice(5).map((item, i) => (
              <li key={i}><span className="font-semibold text-text">{item.card}</span> — {item.text}</li>
            ))}
          </ul>
        </Disclosure>
      )}
    </div>
  )
}

export default function Rewards() {
  const chart = chartColors(useTheme())
  const [summary, setSummary] = useState([])
  const [rates, setRates] = useState([])
  const [optimize, setOptimize] = useState([])
  const [matrix, setMatrix] = useState([])
  const [missed, setMissed] = useState(null)
  const [playbook, setPlaybook] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    Promise.all([
      api.rewards.summary(), api.rewards.rates(), api.rewards.optimize(),
      api.rewards.matrix().catch(() => []),
      api.rewards.missed().catch(() => null),
      api.rewards.playbook().catch(() => null),
    ])
      .then(([s, r, o, m, missedData, pb]) => {
        setSummary(s); setRates(r); setOptimize(o); setMatrix(m)
        setMissed(missedData); setPlaybook(pb)
      })
      .catch(() => setError('Rewards data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const latestEarned = useMemo(() => {
    const m = {}
    for (const row of summary) {
      if (!m[row.card] || row.statement_month > m[row.card].month) {
        m[row.card] = { month: row.statement_month, earned: row.earned }
      }
    }
    return m
  }, [summary])

  const { trend, cards } = useMemo(() => {
    const byMonth = {}
    const cardSet = new Set()
    for (const row of summary) {
      cardSet.add(row.card)
      byMonth[row.statement_month] = byMonth[row.statement_month] || { month: row.statement_month }
      byMonth[row.statement_month][row.card] = roundINR(row.closing_balance)
    }
    return {
      trend: Object.values(byMonth).sort((a, b) => a.month.localeCompare(b.month)),
      cards: [...cardSet].sort(),
    }
  }, [summary])

  const playByCard = useMemo(() => {
    const m = {}
    for (const c of playbook?.cards || []) m[c.card] = c
    return m
  }, [playbook])

  if (loading) return (<><PageHeader title="Rewards" /><Loading /></>)
  if (error) return (<><PageHeader title="Rewards" /><ErrorState message={error} onRetry={load} /></>)

  if (!summary.length && !matrix.length) {
    return (
      <>
        <PageHeader title="Rewards" />
        <WhichCard className="mb-6" />
        <EmptyState message="No rewards data yet. Re-parse your statements, or set card rates on the Cards page." />
      </>
    )
  }

  const totalPoints = rates.reduce((a, r) => a + (Number(r.latest_balance) || 0), 0)
  const totalWorth = rates.reduce((a, r) => a + (Number(r.balance_value_inr) || 0), 0)
  const sortedRates = [...rates].sort((a, b) => (b.balance_value_inr || 0) - (a.balance_value_inr || 0))
  const matrixRows = matrix.filter((m) => m.best_card)
    .sort((a, b) => (b.best_return_pct || 0) - (a.best_return_pct || 0))
  const maxPct = matrixRows[0]?.best_return_pct || 0
  const topCats = matrixRows.slice(0, 4)
  const missedInr = missed?.totals?.missed_inr || 0

  // Playbook -> Do / Avoid / Watch, short lines only.
  const doItems = []
  const avoidItems = []
  const watchItems = []
  for (const c of playbook?.cards || []) {
    if (c.best_redemption) doItems.push({ card: c.card, text: `redeem via ${c.best_redemption}` })
    for (const a of c.actions || []) {
      if (/never/i.test(a)) avoidItems.push({ card: c.card, text: a })
      else watchItems.push({ card: c.card, text: a })
    }
    if (c.caps) watchItems.push({ card: c.card, text: `cap: ${c.caps}` })
    if (c.expiry) watchItems.push({ card: c.card, text: `expiry: ${c.expiry}` })
  }

  const crowded = trend.length > 7

  return (
    <>
      <PageHeader
        title="Rewards"
        takeaway={totalWorth > 0
          ? `Your points are worth about ${formatRupee(totalWorth)}. Use the right card below and that number grows faster.`
          : 'Which card to swipe, what your points are worth, and what to avoid.'}
        meta={[plural(cards.length, 'card'), plural(summary.length, 'statement month')]}
      />

      {/* Hero: worth first, best categories at a glance */}
      <section className="grid grid-cols-1 gap-4 lg:grid-cols-5">
        <div className="surface card-hover relative overflow-hidden rounded-[22px] border border-border/70 p-6 lg:col-span-2">
          <p className="text-sm font-semibold text-muted">Points worth</p>
          <p className="mt-1 font-data text-[48px] font-bold leading-none tracking-tight text-text">
            {formatRupee(totalWorth)}
          </p>
          <p className="mt-2 text-sm text-muted">
            {formatINR(totalPoints)} points · at best-value redemption
          </p>
          {missedInr > 0 && (
            <p className="mt-4"><Chip tone="amber">≈ {formatRupee(missedInr)} left on the table</Chip></p>
          )}
          <Disclosure title="How is this valued?" className="mt-4">
            <p className="text-sm leading-relaxed text-muted">
              Each card’s points × its best redemption value (travel, vouchers or cashback,
              whichever pays most). Cash redemption often pays far less — see Avoid below.
              Rates are editable on the Cards page.
            </p>
          </Disclosure>
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:col-span-3">
          {topCats.map((row, i) => (
            <Stagger key={row.category} index={i}>
              <div className="surface card-hover h-full rounded-[22px] border border-border/70 p-5">
                <p className="text-sm font-semibold text-muted">{row.category}</p>
                <p className="mt-1 font-data text-[32px] font-bold leading-none tracking-tight text-text">
                  {formatRate(row.best_return_pct)}<span className="text-lg text-faint">% back</span>
                </p>
                <div className="mt-3 flex items-center gap-2.5">
                  <Avatar name={row.best_card} size={30} />
                  <p className="truncate text-sm font-semibold text-text" title={row.best_card}>{row.best_card}</p>
                </div>
              </div>
            </Stagger>
          ))}
        </div>
      </section>

      <WhichCard className="mt-6" />

      {/* Best-card matrix */}
      {matrixRows.length > 0 && (
        <>
          <SectionHeader title="Where to use which card" subtitle="Winner per category, biggest return first" />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {matrixRows.slice(0, 6).map((row, i) => (
              <Stagger key={row.category} index={i}><MatrixTile row={row} maxPct={maxPct} /></Stagger>
            ))}
          </div>
          {matrixRows.length > 6 && (
            <Disclosure title="More categories" hint={`${matrixRows.length - 6} more`} className="mt-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {matrixRows.slice(6).map((row) => <MatrixTile key={row.category} row={row} maxPct={maxPct} />)}
              </div>
            </Disclosure>
          )}
        </>
      )}

      {/* Missed earnings */}
      {missed && missed.totals.transactions > 0 && (
        <>
          <SectionHeader title="Left on the table" subtitle={`Estimate · last ${missed.months} months`} />
          <Card>
            <Takeaway tone={missedInr > 0 ? 'amber' : 'green'}>
              {missedInr > 0
                ? `Routing spend to the best card would have earned about ${formatRupee(missedInr)} more.`
                : 'You are already routing spend well — nothing meaningful missed.'}
            </Takeaway>
            <div className="mt-5 grid grid-cols-1 gap-6 md:grid-cols-2">
              <div className="space-y-4">
                <BarRow label="You earned" value={formatRupee(missed.totals.earned_inr)}
                  pct={missed.totals.optimal_inr ? (missed.totals.earned_inr / missed.totals.optimal_inr) * 100 : 0} tone="green" />
                <BarRow label="Best routing" value={formatRupee(missed.totals.optimal_inr)} pct={100} />
                <BarRow label="Missed" value={formatRupee(missedInr)}
                  pct={missed.totals.optimal_inr ? (missedInr / missed.totals.optimal_inr) * 100 : 0} tone="amber" />
              </div>
              <div className="space-y-4">
                {missed.by_category.filter((c) => c.missed_inr > 0).slice(0, 5).map((c) => (
                  <BarRow key={c.category} label={c.category} value={formatRupee(c.missed_inr)}
                    pct={missedInr ? (c.missed_inr / missedInr) * 100 : 0} tone="amber"
                    sub={`on ${formatRupee(c.spend)} spend`} />
                ))}
              </div>
            </div>
            <Disclosure title="Assumptions" className="mt-5">
              <p className="text-sm leading-relaxed text-muted">{missed.assumptions}</p>
              <ul className="mt-3 space-y-1 text-sm text-muted">
                {missed.by_month.slice(-6).map((m) => (
                  <li key={m.month} className="flex justify-between">
                    <span>{formatMonth(m.month)}</span>
                    <span className="font-data font-semibold text-text">missed ≈ {formatRupee(m.missed_inr)}</span>
                  </li>
                ))}
              </ul>
            </Disclosure>
          </Card>
        </>
      )}

      {/* Playbook */}
      {(doItems.length || avoidItems.length || watchItems.length) > 0 && (
        <>
          <SectionHeader title="Playbook" subtitle="Short version — details per card below" />
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <ActionColumn title="Do" tone="green" items={doItems} empty="No redemption routes configured yet." />
            <ActionColumn title="Avoid" tone="red" items={avoidItems} empty="No value traps flagged." />
            <ActionColumn title="Watch" tone="amber" items={watchItems} empty="No caps, expiry or waiver deadlines flagged." />
          </div>
        </>
      )}

      {/* Per-card, expandable */}
      <SectionHeader title="Your cards" subtitle="Sorted by points worth — tap a card for detail" />
      <div className="space-y-3">
        {sortedRates.map((r) => {
          const play = playByCard[r.card] || {}
          const traps = (play.actions || []).filter((a) => /never/i.test(a))
          return (
            <details key={r.card} className="group surface rounded-[22px] border border-border/70">
              <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-4 gap-y-2 px-5 py-4 [&::-webkit-details-marker]:hidden">
                <Avatar name={r.card} size={38} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold text-text">{r.card}</span>
                  <span className="block text-xs text-faint">
                    {formatINR(r.latest_balance)} pts{r.point_value_inr != null && <> · ₹{r.point_value_inr}/pt</>}
                    {' · '}{formatRate(r.rate_per_100)} pts/₹100
                  </span>
                </span>
                {traps.length > 0 && <Chip tone="red">Value trap</Chip>}
                <span className="font-data text-[26px] font-bold leading-none tracking-tight text-text">
                  {r.balance_value_inr != null ? formatRupee(r.balance_value_inr) : '—'}
                </span>
                <span aria-hidden="true" className="text-faint transition-transform group-open:rotate-90">›</span>
              </summary>
              <div className="space-y-2 border-t border-border/60 px-5 py-4 text-sm leading-relaxed text-muted">
                {r.best_redemption && <p><span className="font-semibold text-text">Redeem:</span> {r.best_redemption}</p>}
                <p>
                  Earned +{formatINR(latestEarned[r.card]?.earned || 0)} in{' '}
                  {latestEarned[r.card] ? formatMonth(latestEarned[r.card].month) : 'latest month'}
                  {' · '}{formatINR(r.total_points)} pts on {formatRupee(r.total_spend)} tracked spend
                </p>
                {play.caps && <p><span className="font-semibold text-text">Caps:</span> {play.caps}</p>}
                {play.expiry && <p><span className="font-semibold text-text">Expiry:</span> {play.expiry}</p>}
                {play.notes && <p>{play.notes}</p>}
                {(play.actions || []).map((a) => (
                  <p key={a}><Chip tone={/never/i.test(a) ? 'red' : 'amber'}>{/never/i.test(a) ? 'Avoid' : 'Watch'}</Chip>{' '}{a}</p>
                ))}
              </div>
            </details>
          )
        })}
      </div>

      {/* Detail on demand */}
      <div className="mt-8 space-y-3">
        <Disclosure title="Points trend" hint="balance per statement month">
          <div role="img" aria-label="Line chart of points balance per card over time">
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={trend} margin={{ left: 4, right: 12, top: 8, bottom: crowded ? 8 : 0 }}>
                <CartesianGrid stroke={chart.grid} vertical={false} />
                <XAxis dataKey="month" tick={{ fontSize: 12, fill: chart.axis }} tickLine={false}
                  axisLine={{ stroke: chart.grid }} tickFormatter={formatMonthShort} interval={0}
                  angle={crowded ? -35 : 0} textAnchor={crowded ? 'end' : 'middle'}
                  height={crowded ? 52 : 30} tickMargin={8} />
                <YAxis tick={{ fontSize: 12, fill: chart.axis }} tickLine={false} axisLine={false}
                  width={64} tickFormatter={(v) => formatINR(v)} />
                <Tooltip content={<TooltipBox unit="pts" labelFormatter={formatMonth} />}
                  cursor={{ stroke: chart.accent, strokeOpacity: 0.45, strokeDasharray: '4 4' }} />
                <Legend verticalAlign="top" align="right" iconType="circle" iconSize={8}
                  wrapperStyle={{ fontSize: 12, color: chart.legend, paddingBottom: 12 }} />
                {cards.map((c, i) => (
                  <Line key={c} type="monotone" dataKey={c} name={c} stroke={colorFor(c, i)}
                    strokeWidth={2.5} dot={{ r: 2.5, strokeWidth: 0, fill: colorFor(c, i) }}
                    activeDot={{ r: 4 }} connectNulls />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
        </Disclosure>

        <Disclosure title="Earn rates table" hint="points per ₹100, observed">
          <div className="table-scroll">
            <table className="w-full min-w-[640px] border-collapse">
              <caption className="sr-only">Reward earn rates by card</caption>
              <thead>
                <tr className="border-b border-border">
                  <th scope="col" className={`${thClass} text-left`}>Card</th>
                  <th scope="col" className={`${thClass} text-right`}>Points earned</th>
                  <th scope="col" className={`${thClass} text-right`}>Spend</th>
                  <th scope="col" className={`${thClass} text-right`}>pts/₹100</th>
                  <th scope="col" className={`${thClass} text-right`}>Balance</th>
                </tr>
              </thead>
              <tbody>
                {rates.map((r) => (
                  <tr key={r.card} className={rowClass}>
                    <td className={`${tdClass} font-semibold`}>{r.card}</td>
                    <td className={`${tdClass} text-right`}>{formatINR(r.total_points)}</td>
                    <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>{formatRupee(r.total_spend)}</td>
                    <td className={`${tdClass} text-right`}>{formatRate(r.rate_per_100)}</td>
                    <td className={`${tdClass} text-right text-muted`}>{formatINR(r.latest_balance)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Disclosure>

        {optimize.length > 0 && (
          <Disclosure title="Observed category rates" hint="from your statements">
            <ul className="space-y-2 text-sm">
              {optimize.map((o) => (
                <li key={o.category} className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-medium text-text">{o.category}</span>
                  <span className="text-muted">
                    {o.best_card} · <span className="font-data font-semibold text-text">{formatRate(o.rate_per_100)} pts/₹100</span>
                  </span>
                </li>
              ))}
            </ul>
          </Disclosure>
        )}
      </div>
    </>
  )
}
