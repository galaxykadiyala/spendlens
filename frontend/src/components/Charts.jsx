import {
  PieChart, Pie, Cell, ResponsiveContainer, Tooltip, Legend,
  BarChart, Bar, XAxis, YAxis, CartesianGrid, LabelList,
  Area, Line, ComposedChart,
} from 'recharts'
import { colorFor, formatINR, formatCompactINR, formatMonth, roundINR } from '../api'

const AXIS = { fontSize: 11, fill: '#8fa2bc', fontFamily: 'DM Mono, monospace' }
const GRID = 'rgba(148, 163, 184, 0.14)'
const LEGEND_STYLE = { fontSize: 11, fontFamily: 'Sora, sans-serif', color: '#a3b3c9' }

/**
 * Shared tooltip. `unit` is '₹' for money or e.g. 'pts' for reward points.
 * When a payload carries the stacked-chart total (`__total`) it is pulled
 * out and shown as a separated footer row instead of one more series.
 */
export function TooltipBox({ active, payload, label, unit = '₹', labelFormatter }) {
  if (!active || !payload || !payload.length) return null
  const rows = payload.filter((p) => p.value != null && p.dataKey !== '__total')
  const totalRow = payload.find((p) => p.dataKey === '__total')
  const sorted = [...rows].sort((a, b) => (b.value || 0) - (a.value || 0))
  const fmt = (v) => (unit === '₹' ? `₹${formatINR(v)}` : `${formatINR(v)} ${unit}`)

  return (
    <div className="min-w-40 rounded-xl border border-border bg-[#0d1524]/95 px-3 py-2.5 shadow-lift backdrop-blur">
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
            cornerRadius={3}
            stroke="#0d1524"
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
            wrapperStyle={LEGEND_STYLE}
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
  return (
    <div role="img" aria-label={`Bar chart of ${seriesName.toLowerCase()} by ${nameKey}`}>
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout="vertical" margin={{ left: 8, right: 56, top: 4, bottom: 4 }}>
          <CartesianGrid stroke={GRID} horizontal={false} />
          <XAxis
            type="number"
            tick={AXIS}
            axisLine={{ stroke: GRID }}
            tickLine={false}
            tickFormatter={(v) => formatCompactINR(v)}
          />
          <YAxis type="category" dataKey={nameKey} tick={AXIS} tickLine={false} axisLine={false} width={132} />
          <Tooltip content={<TooltipBox />} cursor={{ fill: 'rgba(251,191,36,0.07)' }} />
          <Bar dataKey={dataKey} name={seriesName} radius={[0, 5, 5, 0]} maxBarSize={26}>
            {data.map((d, i) => (
              <Cell key={d[nameKey]} fill={colorFor(d[nameKey], i)} />
            ))}
            <LabelList
              dataKey={dataKey}
              position="right"
              formatter={(v) => formatCompactINR(v)}
              style={{ fontSize: 11, fill: '#a3b3c9', fontFamily: 'DM Mono, monospace' }}
            />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

/**
 * Stacked category areas per month with the month's total as a line.
 * Every month gets a tick (interval 0); labels shorten and angle as the
 * range grows so no month is silently skipped.
 */
export function StackedAreaChart({ data, categories, onMonthClick, height = 380, xTickFormatter }) {
  const crowded = data.length > 7
  return (
    <div
      role="img"
      aria-label="Stacked area chart of spend by category per month, with the monthly total as a line"
    >
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart
          data={data}
          margin={{ left: 4, right: 12, top: 8, bottom: crowded ? 8 : 0 }}
          onClick={(e) => {
            if (onMonthClick && e && e.activeLabel) onMonthClick(e.activeLabel)
          }}
          style={onMonthClick ? { cursor: 'pointer' } : undefined}
        >
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis
            dataKey="month"
            tick={AXIS}
            tickLine={false}
            axisLine={{ stroke: GRID }}
            tickFormatter={xTickFormatter}
            interval={0}
            angle={crowded ? -35 : 0}
            textAnchor={crowded ? 'end' : 'middle'}
            height={crowded ? 52 : 30}
            tickMargin={8}
          />
          <YAxis
            tick={AXIS}
            tickLine={false}
            axisLine={false}
            width={64}
            tickFormatter={(v) => formatCompactINR(v)}
          />
          <Tooltip
            content={<TooltipBox labelFormatter={formatMonth} />}
            cursor={{ stroke: 'rgba(251,191,36,0.35)', strokeDasharray: '4 4' }}
          />
          <Legend
            verticalAlign="top"
            align="right"
            iconType="circle"
            iconSize={8}
            wrapperStyle={{ ...LEGEND_STYLE, paddingBottom: 12 }}
            formatter={(value) => (value === '__total' ? 'Monthly total (line)' : value)}
          />
          {categories.map((cat, i) => (
            <Area
              key={cat}
              type="monotone"
              dataKey={cat}
              name={cat}
              stackId="1"
              stroke={colorFor(cat, i)}
              fill={colorFor(cat, i)}
              fillOpacity={0.45}
              strokeWidth={1}
            />
          ))}
          <Line
            type="monotone"
            dataKey="__total"
            name="Monthly total (line)"
            stroke="#fbbf24"
            strokeWidth={2.5}
            dot={{ r: 2.5, fill: '#fbbf24', strokeWidth: 0 }}
            activeDot={{ r: 4 }}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}

export function IncomeSpendBar({ income, spend, height = 92 }) {
  const saved = Math.max(roundINR(income) - roundINR(spend), 0)
  const data = [{ name: 'Monthly', Spent: roundINR(spend), Saved: saved }]
  return (
    <div role="img" aria-label="Bar comparing average monthly spend with the amount saved">
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout="vertical" margin={{ left: 0, right: 0, top: 6, bottom: 0 }}>
          <XAxis type="number" hide domain={[0, Math.max(roundINR(income), roundINR(spend), 1)]} />
          <YAxis type="category" dataKey="name" hide />
          <Tooltip content={<TooltipBox />} cursor={false} />
          <Legend iconType="circle" iconSize={8} wrapperStyle={LEGEND_STYLE} />
          <Bar dataKey="Spent" name="Spent" stackId="a" fill="#f59e0b" radius={[5, 0, 0, 5]} maxBarSize={30} />
          <Bar dataKey="Saved" name="Saved" stackId="a" fill="#10b981" radius={[0, 5, 5, 0]} maxBarSize={30} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
