import Icon from './icons'

/*
 * SpendLens design-system primitives (v2 revamp).
 *
 * One visual language across every view: identity avatars, radial
 * progress, trend badges, area sparklines and staggered entrances.
 * Colours resolve through the --c-* tokens; the only literals are the
 * identity hues below, which are saturated mid-tones chosen to stay
 * readable with white initials in both themes.
 */

const IDENTITY_HUES = [262, 199, 160, 330, 24, 217, 280, 174, 350, 96, 45, 190]

/** Stable identity hue for a name (merchant, card, category). */
export function hueFor(name = '') {
  let hash = 0
  for (const ch of String(name)) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  return IDENTITY_HUES[hash % IDENTITY_HUES.length]
}

export function identityGradient(name = '', angle = 130) {
  const hue = hueFor(name)
  return `linear-gradient(${angle}deg, hsl(${hue} 72% 46%), hsl(${(hue + 42) % 360} 76% 38%))`
}

function initials(name = '') {
  const words = String(name).replace(/[^a-zA-Z0-9 ]/g, ' ').split(/\s+/).filter(Boolean)
  if (!words.length) return '?'
  return (words[0][0] + (words[1]?.[0] || '')).toUpperCase()
}

/** Merchant / card identity avatar with deterministic gradient. */
export function Avatar({ name, size = 40, className = '' }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-flex shrink-0 select-none items-center justify-center rounded-[13px] font-semibold text-on-accent shadow-card ${className}`}
      style={{
        width: size,
        height: size,
        backgroundImage: identityGradient(name),
        fontSize: Math.max(11, size * 0.36),
        letterSpacing: '-0.02em',
      }}
    >
      {initials(name)}
    </span>
  )
}

/** Radial progress ring with a centred label (budgets, categories). */
export function ProgressRing({ pct = 0, size = 84, stroke = 8, color, label, sublabel }) {
  const clamped = Math.max(0, Math.min(Number(pct) || 0, 100))
  const radius = (size - stroke) / 2
  const circumference = 2 * Math.PI * radius
  const ringColor = color || 'rgb(var(--c-accent))'
  return (
    <span
      className="relative inline-flex shrink-0 items-center justify-center"
      style={{ width: size, height: size }}
      role="img"
      aria-label={`${Math.round(clamped)}%${sublabel ? ` ${sublabel}` : ''}`}
    >
      <svg width={size} height={size} className="-rotate-90" aria-hidden="true">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="rgb(var(--c-surface-2))"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={ringColor}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - clamped / 100)}
          style={{ transition: 'stroke-dashoffset 0.7s cubic-bezier(0.22, 1, 0.36, 1)' }}
        />
      </svg>
      <span className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="font-data text-base font-bold leading-none tracking-tight text-text">
          {label ?? `${Math.round(clamped)}%`}
        </span>
        {sublabel && <span className="mt-1 px-2 text-[10.5px] leading-tight text-faint">{sublabel}</span>}
      </span>
    </span>
  )
}

/** Up/down trend badge. `invert` when down is good (spend). */
export function TrendBadge({ pct, invert = true, suffix = 'vs prev month' }) {
  if (pct == null || !Number.isFinite(pct)) return null
  const up = pct > 0.05
  const down = pct < -0.05
  const good = invert ? down : up
  const bad = invert ? up : down
  const classes = good
    ? 'border-green/35 bg-green/10 text-green'
    : bad
      ? 'border-red/35 bg-red/10 text-red'
      : 'border-border bg-surface/70 text-muted'
  return (
    <span className={`pill font-data ${classes}`}>
      <Icon name={up ? 'arrowUp' : down ? 'arrowDown' : 'check'} className="h-3.5 w-3.5" />
      <strong className="text-inherit">{Math.abs(pct).toFixed(0)}%</strong>
      {suffix}
    </span>
  )
}

/** Smooth area sparkline with gradient fill (hero cards, KPIs). */
export function AreaSpark({ data = [], height = 72, className = 'text-accent' }) {
  const values = data.map(Number).filter(Number.isFinite)
  if (values.length < 2) return null
  const w = 320
  const h = 96
  const min = Math.min(...values)
  const max = Math.max(...values)
  const range = max - min || 1
  const pts = values.map((v, i) => [
    (i / (values.length - 1)) * w,
    h - 8 - ((v - min) / range) * (h - 22),
  ])
  // Catmull-Rom -> cubic bezier for a smooth, modern curve.
  let line = `M ${pts[0][0]},${pts[0][1]}`
  for (let i = 0; i < pts.length - 1; i += 1) {
    const p0 = pts[Math.max(0, i - 1)]
    const p1 = pts[i]
    const p2 = pts[i + 1]
    const p3 = pts[Math.min(pts.length - 1, i + 2)]
    const c1x = p1[0] + (p2[0] - p0[0]) / 6
    const c1y = p1[1] + (p2[1] - p0[1]) / 6
    const c2x = p2[0] - (p3[0] - p1[0]) / 6
    const c2y = p2[1] - (p3[1] - p1[1]) / 6
    line += ` C ${c1x},${c1y} ${c2x},${c2y} ${p2[0]},${p2[1]}`
  }
  const area = `${line} L ${w},${h} L 0,${h} Z`
  const last = pts[pts.length - 1]
  return (
    <svg
      aria-hidden="true"
      viewBox={`0 0 ${w} ${h}`}
      preserveAspectRatio="none"
      className={`w-full ${className}`}
      style={{ height }}
    >
      <defs>
        <linearGradient id="area-spark-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="currentColor" stopOpacity="0.32" />
          <stop offset="100%" stopColor="currentColor" stopOpacity="0.02" />
        </linearGradient>
      </defs>
      <path d={area} fill="url(#area-spark-fill)" />
      <path
        d={line}
        fill="none"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
      <circle cx={last[0]} cy={last[1]} r="3.5" fill="currentColor" />
    </svg>
  )
}

/** Staggered entrance wrapper: children rise in sequence. */
export function Stagger({ index = 0, className = '', children, as: Tag = 'div' }) {
  return (
    <Tag
      className={`animate-fade-up ${className}`}
      style={{ animationDelay: `${Math.min(index, 10) * 55}ms` }}
    >
      {children}
    </Tag>
  )
}

/** Section heading with optional action, used inside feed layouts. */
export function SectionHeader({ title, subtitle, action, className = '' }) {
  return (
    <div className={`mb-3 mt-8 flex flex-wrap items-end justify-between gap-2 first:mt-0 ${className}`}>
      <div>
        <h2 className="text-[17px] font-bold tracking-tight text-text">{title}</h2>
        {subtitle && <p className="mt-0.5 text-[13px] text-muted">{subtitle}</p>}
      </div>
      {action}
    </div>
  )
}
