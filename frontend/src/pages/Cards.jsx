import { useCallback, useEffect, useState } from 'react'
import {
  api, formatRupee, formatPct, formatINR, formatDate, plural, roundINR, sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, RoundingNote, inputClass, btnClass,
} from '../components/Common'
import { HorizontalBarChart } from '../components/Charts'
import { Avatar, Stagger, identityGradient } from '../components/ui'
import Icon from '../components/icons'
import WhichCard from '../components/WhichCard'

const EMPTY_FORM = {
  name: '', credit_limit: '', annual_fee: '', fee_waiver_threshold: '',
  fee_waiver_period_months: 12, points_balance: '', points_expiry: '',
  point_value_inr: '', cash_value_inr: '', best_redemption: '',
  base_rate: '', category_rates: '',
}

/** "Fuel: 5\nGroceries: 3" <-> [{category, rate_per_100}] (base rate separate). */
function ratesToText(rates) {
  return (rates || [])
    .filter((r) => r.category)
    .map((r) => `${r.category}: ${r.rate_per_100}`)
    .join('\n')
}

function formFromCard(c) {
  return {
    name: c.name || '',
    credit_limit: c.credit_limit ?? '',
    annual_fee: c.annual_fee ?? '',
    fee_waiver_threshold: c.fee_waiver_threshold ?? '',
    fee_waiver_period_months: c.fee_waiver_period_months ?? 12,
    points_balance: c.points_balance_source === 'configured' ? c.points_balance ?? '' : '',
    points_expiry: c.points_expiry || '',
    point_value_inr: c.point_value_inr ?? '',
    cash_value_inr: c.cash_value_inr ?? '',
    best_redemption: c.best_redemption || '',
    base_rate: c.base_rate_per_100 ?? '',
    category_rates: ratesToText(c.reward_rates),
  }
}

function payloadFromForm(form) {
  const num = (v) => (v === '' || v == null ? null : Number(v))
  const rates = []
  if (form.base_rate !== '' && form.base_rate != null) {
    rates.push({ category: '', rate_per_100: Number(form.base_rate) })
  }
  for (const line of String(form.category_rates || '').split('\n')) {
    const m = line.match(/^\s*(.+?)\s*[:=]\s*([\d.]+)\s*$/)
    if (m) rates.push({ category: m[1].trim(), rate_per_100: Number(m[2]) })
  }
  return {
    name: form.name.trim(),
    credit_limit: num(form.credit_limit),
    annual_fee: num(form.annual_fee),
    fee_waiver_threshold: num(form.fee_waiver_threshold),
    fee_waiver_period_months: Number(form.fee_waiver_period_months) || 12,
    points_balance: num(form.points_balance),
    points_expiry: form.points_expiry || null,
    point_value_inr: num(form.point_value_inr),
    cash_value_inr: num(form.cash_value_inr),
    best_redemption: form.best_redemption || null,
    reward_rates: rates,
  }
}

function CardForm({ initial, submitLabel, onSubmit, onCancel }) {
  const [form, setForm] = useState(initial)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }))

  const submit = async () => {
    if (!form.name.trim()) {
      setError('Card name is required.')
      return
    }
    setBusy(true)
    setError('')
    try {
      await onSubmit(payloadFromForm(form))
    } catch (e) {
      setError(e?.response?.data?.detail || 'Could not save this card.')
    } finally {
      setBusy(false)
    }
  }

  const fields = [
    ['name', 'Card name', 'text', 'e.g. Example Rewards Card'],
    ['credit_limit', 'Credit limit (₹)', 'number', 'Optional'],
    ['annual_fee', 'Annual fee (₹)', 'number', 'Optional'],
    ['fee_waiver_threshold', 'Fee-waiver spend threshold (₹)', 'number', 'Optional'],
    ['fee_waiver_period_months', 'Waiver period (months)', 'number', '12'],
    ['points_balance', 'Points balance (blank = from statements)', 'number', 'Optional'],
    ['points_expiry', 'Points expiry date', 'date', ''],
    ['base_rate', 'Base reward rate (pts per ₹100)', 'number', 'Optional'],
    ['point_value_inr', 'Point value at best redemption (₹/pt)', 'number', 'e.g. 1 or 0.25'],
    ['cash_value_inr', 'Point value as cash/statement credit (₹/pt)', 'number', 'Optional'],
    ['best_redemption', 'Best redemption route', 'text', 'Optional'],
  ]
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {fields.map(([key, label, type, placeholder]) => (
        <label key={key} className="flex flex-col gap-1 font-data text-xs text-muted">
          {label}
          <input
            type={type}
            min={type === 'number' ? 0 : undefined}
            placeholder={placeholder}
            value={form[key]}
            onChange={set(key)}
            className={inputClass}
          />
        </label>
      ))}
      <label className="flex flex-col gap-1 font-data text-xs text-muted sm:col-span-2">
        Category reward rates (one per line, “Category: pts per ₹100”)
        <textarea
          rows={3}
          placeholder={'Fuel: 5\nGroceries: 3'}
          value={form.category_rates}
          onChange={set('category_rates')}
          className={inputClass}
        />
      </label>
      {error && <p role="alert" className="font-data text-sm text-red sm:col-span-2">{error}</p>}
      <div className="flex gap-2 sm:col-span-2">
        <button
          type="button"
          onClick={submit}
          disabled={busy}
          className="rounded-lg border border-accent/50 bg-accent/15 px-5 py-2 font-sora text-sm font-semibold text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? 'Saving…' : submitLabel}
        </button>
        <button type="button" onClick={onCancel} className={`${btnClass} px-4 py-2`}>
          Cancel
        </button>
      </div>
    </div>
  )
}

function WaiverProgress({ waiver }) {
  if (!waiver) return null
  return (
    <div className="mt-3">
      <div className="flex flex-wrap justify-between gap-2 font-data text-xs">
        <span className="text-muted">
          Fee waiver: {formatRupee(waiver.trailing_spend)} of {formatRupee(waiver.threshold)}
          {' '}in trailing {waiver.period_months} months
        </span>
        <span className={waiver.met ? 'text-green' : 'text-accent'}>
          {waiver.met ? 'Waiver met ✓' : `${formatRupee(waiver.remaining)} to go`}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label="Fee waiver progress"
        aria-valuenow={Math.round(waiver.pct)}
        aria-valuemin={0}
        aria-valuemax={100}
        className="mt-1 h-2 w-full overflow-hidden rounded-full bg-border"
      >
        <div
          className={`h-full rounded-full transition-all ${waiver.met ? 'bg-green' : 'bg-accent'}`}
          style={{ width: `${Math.min(waiver.pct, 100)}%` }}
        />
      </div>
    </div>
  )
}

export default function Cards() {
  const [cards, setCards] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [editingId, setEditingId] = useState(null)

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.cards()
      .then(setCards)
      .catch(() => setError('Card data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const remove = async (c) => {
    if (!window.confirm(`Remove ${c.name}? Its transactions stay; re-adding the same name restores these settings.`)) return
    try {
      await api.deleteCard(c.id)
      load()
    } catch {
      setError('Could not remove that card.')
    }
  }

  if (loading) return (<><PageHeader title="Cards" /><Loading /></>)
  if (error && !cards.length) {
    return (<><PageHeader title="Cards" /><ErrorState message={error} onRetry={load} /></>)
  }

  const rounded = cards.map((c) => ({ ...c, total: roundINR(c.total) }))
  const grandTotal = sumRounded(rounded.map((c) => c.total))
  const barData = rounded.filter((c) => c.total > 0).map((c) => ({ name: c.card, total: c.total }))
  const expiring = cards.filter((c) => c.points_expiry_warning)

  return (
    <>
      <PageHeader
        title="Cards"
        meta={[
          <span key="count">{plural(cards.length, 'card')}</span>,
          <span key="total"><strong>{formatRupee(grandTotal)}</strong> net spend</span>,
          <span key="note">refunds netted</span>,
        ]}
      >
        <button type="button" onClick={() => setAdding((v) => !v)} className={`${btnClass} px-4 py-2`}>
          {adding ? 'Close' : '+ Add card'}
        </button>
      </PageHeader>

      {error && <p role="alert" className="mb-4 font-data text-sm text-red">{error}</p>}

      {expiring.length > 0 && (
        <div role="alert" className="mb-6 rounded-2xl border border-red/40 bg-red/[0.06] p-4">
          <p className="font-sora text-sm font-semibold text-red">Points expiring soon</p>
          <ul className="mt-1 grid gap-1 font-data text-sm text-muted">
            {expiring.map((c) => (
              <li key={c.id}>
                {c.name}: {formatINR(c.points_balance)} points{' '}
                {c.points_expired
                  ? `expired on ${formatDate(c.points_expiry)}`
                  : `expire on ${formatDate(c.points_expiry)} (${plural(c.points_expiry_days, 'day')} left)`}
              </li>
            ))}
          </ul>
        </div>
      )}

      {adding && (
        <Card title="Add a card" className="mb-6">
          <CardForm
            initial={EMPTY_FORM}
            submitLabel="Add card"
            onCancel={() => setAdding(false)}
            onSubmit={async (payload) => {
              await api.createCard(payload)
              setAdding(false)
              load()
            }}
          />
        </Card>
      )}

      {!cards.length && !adding && (
        <EmptyState message="No cards yet. Parse some statements, or add a card manually above." />
      )}

      {barData.length > 0 && (
        <Card title="Spend by Card">
          <HorizontalBarChart
            data={barData}
            dataKey="total"
            nameKey="name"
            seriesName="Spend"
            height={Math.max(220, barData.length * 48)}
          />
          <RoundingNote className="mt-2" />
        </Card>
      )}

      <WhichCard className="mt-6" />

      {/* Wallet: each card is a visual tile with its own identity. */}
      <div className="mt-6 grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
        {rounded.map((c, cardIndex) => {
          const share = grandTotal ? (c.total / grandTotal) * 100 : 0
          const topCats = c.categories.filter((x) => x.total > 0).slice(0, 3)
          return (
          <Stagger key={c.id} index={cardIndex}>
          <article className="surface card-hover group overflow-hidden rounded-[26px] border border-border/70">
            {/* Card artwork header */}
            <div
              className="relative overflow-hidden px-5 pb-5 pt-4 text-on-accent"
              style={{ backgroundImage: identityGradient(c.name, 125) }}
            >
              <div
                aria-hidden="true"
                className="absolute -right-10 -top-14 h-40 w-40 rounded-full border-[22px] border-on-accent/15 transition-transform duration-500 group-hover:scale-110"
              />
              <div
                aria-hidden="true"
                className="absolute -bottom-16 right-16 h-32 w-32 rounded-full bg-on-accent/10"
              />
              <div className="relative flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate text-[15px] font-bold tracking-tight">{c.name}</p>
                  <p className="text-[12px] font-medium opacity-80">
                    {formatPct(share)} of net spend
                    {c.last4 && (
                      <span className="font-data"> · •••• {c.last4}</span>
                    )}
                  </p>
                </div>
                <Icon name="cards" className="h-6 w-6 shrink-0 opacity-90" />
              </div>
              {/* Chip motif */}
              <div aria-hidden="true" className="relative mt-5 h-8 w-11 rounded-md border border-on-accent/50 bg-on-accent/20">
                <span className="absolute inset-x-0 top-1/2 h-px bg-on-accent/50" />
                <span className="absolute inset-y-0 left-1/2 w-px bg-on-accent/50" />
              </div>
              <p className="font-data relative mt-4 text-[30px] font-bold leading-none tracking-tight">
                {formatRupee(c.total)}
              </p>
              <p className="relative mt-1.5 text-[12.5px] font-medium opacity-85">
                Gross {formatRupee(c.gross_spend ?? c.total)}
                {c.refunds > 0 && <> · refunds −{formatRupee(c.refunds)}</>}
                {c.cashback > 0 && <> · cashback −{formatRupee(c.cashback)}</>}
              </p>
            </div>

            <div className="p-5 pt-4">
              {/* Share-of-spend bar */}
              <div
                role="progressbar"
                aria-label={`${c.name} share of net spend`}
                aria-valuenow={Math.round(share)}
                aria-valuemin={0}
                aria-valuemax={100}
                className="h-2 overflow-hidden rounded-full bg-surface-2"
              >
                <div
                  className="h-full rounded-full transition-all duration-700"
                  style={{ width: `${Math.min(Math.max(share, 0), 100)}%`, backgroundImage: identityGradient(c.name, 90) }}
                />
              </div>

              {topCats.length > 0 ? (
                <ul className="mt-4 space-y-2">
                  {topCats.map((x) => (
                    <li key={x.category} className="flex items-center gap-2.5 text-sm">
                      <Avatar name={x.category} size={26} className="rounded-[8px]" />
                      <span className="min-w-0 flex-1 truncate font-medium text-text">{x.category}</span>
                      <span className="font-data font-semibold text-text">{formatRupee(x.total)}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-4 text-sm text-faint">No category spend yet.</p>
              )}

              {(c.fees > 0 || c.interest > 0) && (
                <p className="mt-3 text-[12.5px] text-muted">
                  Fees + interest {formatRupee((c.fees || 0) + (c.interest || 0))} · net cost{' '}
                  <strong className="text-text">{formatRupee(c.net_cost ?? c.total)}</strong>
                </p>
              )}

            <dl className="mt-4 grid grid-cols-2 gap-x-3 gap-y-1.5 border-t border-border/60 pt-3 text-[12.5px]">
              {c.credit_limit != null && (
                <><dt className="text-faint">Credit limit</dt>
                <dd className="font-data text-right font-medium text-text">{formatRupee(c.credit_limit)}</dd></>
              )}
              {c.annual_fee != null && (
                <><dt className="text-faint">Annual fee</dt>
                <dd className="font-data text-right font-medium text-text">{formatRupee(c.annual_fee)}</dd></>
              )}
              {c.points_balance != null && (
                <><dt className="text-faint">Points balance</dt>
                <dd className="font-data text-right font-medium text-text">
                  {formatINR(c.points_balance)}
                  {c.points_balance_source === 'statement' ? ' (statement)' : ''}
                </dd></>
              )}
              {c.points_expiry && (
                <><dt className="text-faint">Points expiry</dt>
                <dd className={`text-right font-medium ${c.points_expiry_warning ? 'text-red' : 'text-text'}`}>
                  {formatDate(c.points_expiry)}
                </dd></>
              )}
              {c.point_value_inr != null && (
                <><dt className="text-faint">Point value</dt>
                <dd className="font-data text-right font-medium text-text">
                  ₹{c.point_value_inr}/pt{c.cash_value_inr != null ? ` (cash ₹${c.cash_value_inr})` : ''}
                </dd></>
              )}
              {c.points_value_inr != null && (
                <><dt className="text-faint">Points worth</dt>
                <dd className="font-data text-right font-medium text-text">
                  {formatRupee(c.points_value_inr)}
                  {c.points_cash_value_inr != null && c.points_cash_value_inr !== c.points_value_inr
                    ? ` (cash ${formatRupee(c.points_cash_value_inr)})` : ''}
                </dd></>
              )}
              {c.base_return_pct != null && (
                <><dt className="text-faint">Base return</dt>
                <dd className="font-data text-right font-medium text-text">{c.base_return_pct}%</dd></>
              )}
              {c.best_redemption && (
                <><dt className="text-faint">Best redemption</dt>
                <dd className="text-right font-medium text-text">{c.best_redemption}</dd></>
              )}
              {c.base_rate_per_100 != null && (
                <><dt className="text-faint">Base rate</dt>
                <dd className="font-data text-right font-medium text-text">{c.base_rate_per_100} pts/₹100</dd></>
              )}
              {(c.reward_rates || []).filter((r) => r.category).map((r) => (
                <span key={r.category} className="contents">
                  <dt className="text-faint">{r.category} rate</dt>
                  <dd className="font-data text-right font-medium text-text">{r.rate_per_100} pts/₹100</dd>
                </span>
              ))}
            </dl>

            <WaiverProgress waiver={c.fee_waiver} />

            {editingId === c.id ? (
              <div className="mt-4 border-t border-border/60 pt-4">
                <CardForm
                  initial={formFromCard(c)}
                  submitLabel="Save changes"
                  onCancel={() => setEditingId(null)}
                  onSubmit={async (payload) => {
                    await api.updateCard(c.id, payload)
                    setEditingId(null)
                    load()
                  }}
                />
              </div>
            ) : (
              <div className="mt-4 flex justify-end">
                <details className="group/menu relative">
                  <summary
                    aria-label={`Actions for ${c.name}`}
                    className="flex h-8 w-8 cursor-pointer list-none items-center justify-center rounded-full text-lg leading-none text-muted transition-colors hover:bg-surface hover:text-text [&::-webkit-details-marker]:hidden"
                  >
                    ⋯
                  </summary>
                  <div className="surface absolute bottom-10 right-0 z-20 w-36 rounded-2xl border border-border/70 p-1.5 shadow-lift">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.currentTarget.closest('details')?.removeAttribute('open')
                        setEditingId(c.id)
                      }}
                      className="block w-full rounded-xl px-3 py-2 text-left text-sm font-medium text-text transition-colors hover:bg-surface"
                    >
                      Edit card
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.currentTarget.closest('details')?.removeAttribute('open')
                        remove(c)
                      }}
                      className="block w-full rounded-xl px-3 py-2 text-left text-sm font-medium text-red transition-colors hover:bg-red/10"
                    >
                      Remove card
                    </button>
                  </div>
                </details>
              </div>
            )}
            </div>
          </article>
          </Stagger>
          )
        })}
      </div>
    </>
  )
}
