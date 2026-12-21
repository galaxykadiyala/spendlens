import { useEffect, useRef, useState } from 'react'

/** Count up to the numeric value (Indian grouping), respecting
 *  prefers-reduced-motion. Non-numeric values render as-is. */
function useAnimatedValue(value) {
  const numeric = Number(String(value).replace(/[^0-9.-]/g, ''))
  const isNumeric = String(value).trim() !== '' && Number.isFinite(numeric)
  const [display, setDisplay] = useState(isNumeric ? 0 : value)
  const frame = useRef(null)

  useEffect(() => {
    if (!isNumeric) {
      setDisplay(value)
      return undefined
    }
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setDisplay(numeric)
      return undefined
    }
    const start = performance.now()
    const duration = 700
    const tick = (now) => {
      const t = Math.min((now - start) / duration, 1)
      const eased = 1 - Math.pow(1 - t, 3)
      setDisplay(numeric * eased)
      if (t < 1) frame.current = requestAnimationFrame(tick)
    }
    frame.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame.current)
  }, [value, numeric, isNumeric])

  if (!isNumeric) return value
  const decimals = (String(value).split('.')[1] || '').replace(/[^0-9]/g, '').length
  const formatted = Number(display).toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
  return String(value).trim().endsWith('%') ? `${formatted}%` : formatted
}

/** Tiny inline sparkline (no chart lib needed). */
function Sparkline({ data, className = 'text-accent' }) {
  if (!data || data.length < 2) return null
  const w = 96
  const h = 28
  const min = Math.min(...data)
  const max = Math.max(...data)
  const range = max - min || 1
  const points = data
    .map((v, i) => `${(i / (data.length - 1)) * w},${h - 3 - ((v - min) / range) * (h - 6)}`)
    .join(' ')
  const area = `0,${h} ${points} ${w},${h}`
  return (
    <svg
      aria-hidden="true"
      viewBox={`0 0 ${w} ${h}`}
      className={`h-7 w-24 ${className}`}
      preserveAspectRatio="none"
    >
      <polygon points={area} fill="currentColor" opacity="0.14" />
      <polyline
        points={points}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

export default function StatCard({ label, value, sub, accent = 'text', prefix = '', spark }) {
  const animated = useAnimatedValue(value)
  const accentClass = {
    text: 'text-text',
    accent: 'text-accent',
    green: 'text-green',
    red: 'text-red',
  }[accent]
  const barClass = {
    text: 'bg-faint/40',
    accent: 'bg-gradient-accent',
    green: 'bg-green',
    red: 'bg-red',
  }[accent]

  return (
    <div className="surface card-hover relative overflow-hidden rounded-3xl border border-border/70 p-5">
      <span aria-hidden="true" className={`absolute inset-x-0 top-0 h-1 ${barClass}`} />
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-[13px] font-medium text-muted">{label}</div>
          <div
            className={`font-data mt-1.5 truncate text-[30px] font-bold leading-tight tracking-tight sm:text-[34px] ${accentClass}`}
            title={`${prefix}${value}`}
          >
            {prefix}
            {animated}
          </div>
          {sub && <div className="mt-1 text-[13px] text-faint">{sub}</div>}
        </div>
        <Sparkline data={spark} className={accent === 'text' ? 'text-accent' : accentClass} />
      </div>
    </div>
  )
}
