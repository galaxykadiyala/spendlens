import {
  PieChart, Pie, Cell, ResponsiveContainer, Tooltip, Legend,
  BarChart, Bar, XAxis, YAxis, CartesianGrid, LabelList,
  Line, ComposedChart,
} from 'recharts'
import { colorFor, formatINR, formatCompactINR, formatMonth, roundINR } from '../api'
import { chartColors, useTheme } from '../theme'

const FONT = 'Inter, -apple-system, BlinkMacSystemFont, sans-serif'
const axisTick = (c) => ({ fontSize: 12, fill: c.axis, fontFamily: FONT })
const legendStyle = (c) => ({ fontSize: 12, fontFamily: FONT, color: c.legend })

/**
 * Shared tooltip. `unit` is '₹' for money or e.g. 'pts' for reward points.
 * When a payload carries the stacked-chart total (`__total`) it is pulled
 * out and shown as a separated footer row instead of one more series.
 */
export function TooltipBox({ active, payload, label, unit = '₹', labelFormatter }) {
  if (!active || !payload || !payload.length) return null
  const totalRow = payload.find((p) => p.dataKey === '__total')
  // Stacked charts carry every series in every month (zeros included, so
  // legend/stack stay stable); the tooltip lists only what was spent.
  const rows = payload.filter(
    (p) => p.value != null && p.dataKey !== '__total' && (!totalRow || p.value !== 0)
  )
  const sorted = [...rows].sort((a, b) => (b.value || 0) - (a.value || 0))
  const fmt = (v) => (unit === '₹' ? `₹${formatINR(v)}` : `${formatINR(v)} ${unit}`)

  return (
    <div className="glass min-w-44 rounded-2xl border border-border/80 px-3.5 py-3 shadow-lift">
      {label != null && label !== '' && (
        <div className="mb-1.5 font-sora text-xs font-semibold text-text">
          {labelFormatter ? labelFormatter(label) : label}
        </div>
      )}
      <div className="space-y-1">
        {sorted.map((p, i) => (
          <div key={i} className="flex items-center gap-2 font-data text-xs">
            <span
              aria-hidden="true"
              className="inline-block h-2 w-2 shrink-0 rounded-sm"
              style={{ background: p.color || p.fill || p.payload?.fill }}
            />
            <span className="min-w-0 flex-1 truncate text-muted">{p.name}</span>
            <span className="text-text">{fmt(p.value)}</span>
          </div>
        ))}
      </div>
      {totalRow && (
        <div className="mt-2 flex items-center gap-2 border-t border-border/70 pt-2 font-data text-xs font-medium">
          <span aria-hidden="true" className="inline-block h-0.5 w-3 shrink-0 rounded bg-accent" />
          <span className="flex-1 text-muted">Monthly total</span>
          <span className="text-accent">{fmt(totalRow.value)}</span>
        </div>
      )}
    </div>
  )
}

export function DonutChart({ data, height = 280, unit = '₹' }) {
  const c = chartColors(useTheme())
  // data: [{ name, value }] — values are rounded by callers so the legend,
  // tooltip and any table beside the chart all agree.
  const total = data.reduce((acc, d) => acc + roundINR(d.value), 0)
  return (
    <div role="img" aria-label={`Donut chart of ${data.map((d) => d.name).join(', ')}`}>
      <ResponsiveContainer width="100%" height={height}>
        <PieChart>
          <Pie
            data={data}
            dataKey="value"
            nameKey="name"
            innerRadius="58%"
            outerRadius="82%"
            paddingAngle={2}
            label={({ percent }) =>
              percent >= 0.12 ? `${Math.round(percent * 100)}%` : ''
            }
            labelLine={false}
            cornerRadius={6}
            stroke={c.donutStroke}
            strokeWidth={2}
          >
            {data.map((d, i) => (
              <Cell key={d.name} fill={colorFor(d.name, i)} />
            ))}
          </Pie>
          <Tooltip content={<TooltipBox unit={unit} />} />
          <Legend
            iconType="circle"
            iconSize={8}
            wrapperStyle={legendStyle(c)}
            formatter={(value) => {
              const row = data.find((d) => d.name === value)
              const pct = row && total ? Math.round((roundINR(row.value) / total) * 100) : 0
              return `${value} · ${pct}%`
            }}
          />
        </PieChart>
      </ResponsiveContainer>
    </div>
  )
}

export function HorizontalBarChart({ data, dataKey = 'total', nameKey = 'name', height = 320, seriesName = 'Spend' }) {
  const c = chartColors(useTheme())
  return (
    <div role="img" aria-label={`Bar chart of ${seriesName.toLowerCase()} by ${nameKey}`}>
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout="vertical" margin={{ left: 8, right: 56, top: 4, bottom: 4 }}>
          <defs>
            {data.map((d, i) => (
              <linearGradient key={d[nameKey]} id={`bar-grad-${i}`} x1="0" y1="0" x2="1" y2="0">
                <stop offset="0%" stopColor={colorFor(d[nameKey], i)} stopOpacity={0.55} />
                <stop offset="100%" stopColor={colorFor(d[nameKey], i)} />
              </linearGradient>
            ))}
          </defs>
          <CartesianGrid stroke={c.grid} horizontal={false} />
          <XAxis
            type="number"
            tick={axisTick(c)}
            axisLine={{ stroke: c.grid }}
            tickLine={false}
            tickFormatter={(v) => formatCompactINR(v)}
          />
          <YAxis type="category" dataKey={nameKey} tick={axisTick(c)} tickLine={false} axisLine={false} width={132} />
          <Tooltip content={<TooltipBox />} cursor={{ fill: c.cursor }} />
          <Bar dataKey={dataKey} name={seriesName} radius={[0, 8, 8, 0]} maxBarSize={26}>
            {data.map((d, i) => (
              <Cell key={d[nameKey]} fill={`url(#bar-grad-${i})`} />
            ))}
            <LabelList
              dataKey={dataKey}
              position="right"
              formatter={(v) => formatCompactINR(v)}
              style={{ fontSize: 12, fill: c.legend, fontFamily: FONT }}
            />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

/**
 * Stacked category bars per month (top categories + Other) with the
 * month's total as a line. Discrete bars, no smoothing: months are
 * buckets, not a continuum, and a smoothed area invents values between
 * them. Every month gets a tick (interval 0); labels shorten and angle
 * as the range grows so no month is silently skipped. Category colours
 * are fixed hexes (same in both themes); axis/legend/grid come from the
 * theme tokens, so legend, bars and tooltip always agree.
 */
export function StackedBarChart({ data, categories, onMonthClick, height = 380, xTickFormatter }) {
  const c = chartColors(useTheme())
  const crowded = data.length > 7
  return (
    <div
      role="img"
      aria-label="Stacked bar chart of spend by category per month, with the monthly total as a line"
    >
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart
          data={data}
          margin={{ left: 4, right: 12, top: 8, bottom: crowded ? 8 : 0 }}
          barCategoryGap="28%"
          onClick={(e) => {
            if (onMonthClick && e && e.activeLabel) onMonthClick(e.activeLabel)
          }}
          style={onMonthClick ? { cursor: 'pointer' } : undefined}
        >
          <CartesianGrid stroke={c.grid} vertical={false} />
          <XAxis
            dataKey="month"
            tick={axisTick(c)}
            tickLine={false}
            axisLine={{ stroke: c.grid }}
            tickFormatter={xTickFormatter}
            interval={0}
            angle={crowded ? -35 : 0}
            textAnchor={crowded ? 'end' : 'middle'}
            height={crowded ? 52 : 30}
            tickMargin={8}
          />
          <YAxis
            tick={axisTick(c)}
            tickLine={false}
            axisLine={false}
            width={64}
            tickFormatter={(v) => formatCompactINR(v)}
          />
          <Tooltip
            content={<TooltipBox labelFormatter={formatMonth} />}
            cursor={{ fill: c.cursor }}
          />
          <Legend
            verticalAlign="top"
            align="right"
            iconType="circle"
            iconSize={8}
            wrapperStyle={{ ...legendStyle(c), paddingBottom: 12 }}
            formatter={(value) => (value === '__total' ? 'Monthly total (line)' : value)}
          />
          {categories.map((cat, i) => (
            <Bar
              key={cat}
              dataKey={cat}
              name={cat}
              stackId="1"
              fill={colorFor(cat, i)}
              fillOpacity={cat === 'Other' ? 0.55 : 0.88}
              maxBarSize={44}
              radius={i === categories.length - 1 ? [4, 4, 0, 0] : [0, 0, 0, 0]}
            />
          ))}
          <Line
            type="linear"
            dataKey="__total"
            name="Monthly total (line)"
            stroke={c.accent}
            strokeWidth={2.5}
            dot={{ r: 2.5, fill: c.accent, strokeWidth: 0 }}
            activeDot={{ r: 4 }}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}

export function IncomeSpendBar({ income, spend, height = 92 }) {
  const c = chartColors(useTheme())
  const saved = Math.max(roundINR(income) - roundINR(spend), 0)
  const data = [{ name: 'Monthly', Spent: roundINR(spend), Saved: saved }]
  return (
    <div role="img" aria-label="Bar comparing average monthly spend with the amount saved">
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout="vertical" margin={{ left: 0, right: 0, top: 6, bottom: 0 }}>
          <XAxis type="number" hide domain={[0, Math.max(roundINR(income), roundINR(spend), 1)]} />
          <YAxis type="category" dataKey="name" hide />
          <Tooltip content={<TooltipBox />} cursor={false} />
          <Legend iconType="circle" iconSize={8} wrapperStyle={legendStyle(c)} />
          <Bar dataKey="Spent" name="Spent" stackId="a" fill={c.spent} radius={[8, 0, 0, 8]} maxBarSize={34}>
            <LabelList dataKey="Spent" position="insideLeft" offset={10}
              formatter={(v) => (income ? `Spent ${Math.round((v / income) * 100)}%` : '')}
              style={{ fontSize: 12, fontWeight: 600, fill: c.onSpent, fontFamily: FONT }} />
          </Bar>
          <Bar dataKey="Saved" name="Saved" stackId="a" fill={c.saved} radius={[0, 8, 8, 0]} maxBarSize={34}>
            <LabelList dataKey="Saved" position="insideRight" offset={10}
              formatter={(v) => (income && v > 0 ? `Saved ${Math.round((v / income) * 100)}%` : '')}
              style={{ fontSize: 12, fontWeight: 600, fill: c.onSaved, fontFamily: FONT }} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
