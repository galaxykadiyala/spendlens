export default function StatCard({ label, value, sub, accent = 'text', prefix = '' }) {
  const accentClass = {
    text: 'text-text',
    accent: 'text-accent',
    green: 'text-green',
    red: 'text-red',
  }[accent]
  const barClass = {
    text: 'bg-faint/50',
    accent: 'bg-accent',
    green: 'bg-green',
    red: 'bg-red',
  }[accent]

  return (
    <div className="surface relative overflow-hidden rounded-2xl border border-border/80 p-5">
      <span aria-hidden="true" className={`absolute inset-x-0 top-0 h-0.5 ${barClass}`} />
      <div className="font-sora text-[11px] font-semibold uppercase tracking-[0.09em] text-muted">
        {label}
      </div>
      <div
        className={`mt-2 truncate font-data text-[28px] font-medium leading-tight tracking-tight sm:text-[32px] ${accentClass}`}
        title={`${prefix}${value}`}
      >
        {prefix}
        {value}
      </div>
      {sub && <div className="mt-1.5 font-data text-xs text-faint">{sub}</div>}
    </div>
  )
}
