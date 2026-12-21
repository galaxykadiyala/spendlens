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
  // Preserve a currency/sign prefix (e.g. ₹ or -₹) and % suffix that
  // the numeric animation would otherwise strip.
  const text = String(value).trim()
  const prefix = (text.match(/^-?[^0-9.-]+/) || [''])[0]
  const sign = numeric < 0 && !prefix.includes('-') ? '-' : ''
  return `${sign}${prefix}${formatted}${text.endsWith('%') ? '%' : ''}`
}

/** Tiny inline sparkline (no chart lib needed). */
function Sparkline({ data, className = 'text-accent' }) {
  if (!data || data.length < 2) return null
  const w = 320
  const h = 44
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
      className={`block h-11 w-full ${className}`}
      preserveAspectRatio="none"
    >
      <polygon points={area} fill="currentColor" opacity="0.16" />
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
    text: 'text-accent',
    accent: 'text-accent',
    green: 'text-green',
    red: 'text-red',
  }[accent]

  return (
    <div className="surface card-hover relative overflow-hidden rounded-[22px] border border-border/70 p-5 pb-0">
      <div className="text-[13px] font-semibold text-muted">{label}</div>
      <div
        className="font-data mt-1 truncate text-[34px] font-bold leading-tight tracking-tight text-text"
        title={`${prefix}${value}`}
      >
        {prefix}
        {animated}
      </div>
      {sub && <div className="mt-0.5 text-[13px] text-faint">{sub}</div>}
      <div className="-mx-5 mt-3">
        <Sparkline data={spark} className={accentClass} />
      </div>
    </div>
  )
}
