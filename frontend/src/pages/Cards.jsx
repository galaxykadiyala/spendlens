import { useCallback, useEffect, useState } from 'react'
import {
  api, formatRupee, formatPct, formatINR, formatDate, plural, roundINR, sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, RoundingNote, inputClass, btnClass,
} from '../components/Common'
import { HorizontalBarChart, DonutChart } from '../components/Charts'
import WhichCard from '../components/WhichCard'

const EMPTY_FORM = {
  name: '', credit_limit: '', annual_fee: '', fee_waiver_threshold: '',
  fee_waiver_period_months: 12, points_balance: '', points_expiry: '',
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
        subtitle={`${plural(cards.length, 'card')} · ${formatRupee(grandTotal)} net spend (refunds netted)`}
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

      <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
        {rounded.map((c) => (
          <Card key={c.id} title={c.name}>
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

            <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 font-data text-xs">
              {c.credit_limit != null && (
                <><dt className="text-faint">Credit limit</dt>
                <dd className="text-right text-text">{formatRupee(c.credit_limit)}</dd></>
              )}
              {c.annual_fee != null && (
                <><dt className="text-faint">Annual fee</dt>
                <dd className="text-right text-text">{formatRupee(c.annual_fee)}</dd></>
              )}
              {c.points_balance != null && (
                <><dt className="text-faint">Points balance</dt>
                <dd className="text-right text-text">
                  {formatINR(c.points_balance)}
                  {c.points_balance_source === 'statement' ? ' (statement)' : ''}
                </dd></>
              )}
              {c.points_expiry && (
                <><dt className="text-faint">Points expiry</dt>
                <dd className={`text-right ${c.points_expiry_warning ? 'font-medium text-red' : 'text-text'}`}>
                  {formatDate(c.points_expiry)}
                </dd></>
              )}
              {c.base_rate_per_100 != null && (
                <><dt className="text-faint">Base rate</dt>
                <dd className="text-right text-text">{c.base_rate_per_100} pts/₹100</dd></>
              )}
              {(c.reward_rates || []).filter((r) => r.category).map((r) => (
                <span key={r.category} className="contents">
                  <dt className="text-faint">{r.category} rate</dt>
                  <dd className="text-right text-text">{r.rate_per_100} pts/₹100</dd>
                </span>
              ))}
            </dl>

            <WaiverProgress waiver={c.fee_waiver} />

            {c.categories.length > 0 && (
              <DonutChart
                data={c.categories.slice(0, 6).map((x) => ({ name: x.category, value: roundINR(x.total) }))}
                height={220}
              />
            )}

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
              <div className="mt-4 flex gap-2">
                <button type="button" onClick={() => setEditingId(c.id)} className={`${btnClass} px-4 py-1.5`}>
                  Edit
                </button>
                <button type="button" onClick={() => remove(c)} className={`${btnClass} px-4 py-1.5 hover:text-red`}>
                  Remove
                </button>
              </div>
            )}
          </Card>
        ))}
      </div>
    </>
  )
}
