import { useState } from 'react'
import { api, formatINR, formatRupee, CATEGORIES } from '../api'
import { Card, inputClass, btnClass } from './Common'

const SOURCE_LABEL = {
  configured_category: 'configured category rate',
  configured_base: 'configured base rate',
  observed: 'observed from statements',
  none: 'no rate configured',
}

/** "Which card should I use?" — rank cards for an amount + category by
 *  configured reward rates (falling back to observed historical rates). */
export default function WhichCard({ className = '' }) {
  const [amount, setAmount] = useState('')
  const [category, setCategory] = useState('')
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const check = async () => {
    const value = Number(amount)
    if (!value || value <= 0) {
      setError('Enter an amount above ₹0.')
      return
    }
    setBusy(true)
    setError('')
    try {
      setResult(await api.rewards.whichCard(value, category))
    } catch {
      setError('Could not rank cards. Check that the backend is running.')
      setResult(null)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card
      title="Which card should I use?"
      subtitle="Ranked by rupee value earned (points × point value), not raw points"
      className={className}
    >
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 font-data text-xs text-muted">
          Amount (₹)
          <input
            type="number"
            min="1"
            inputMode="numeric"
            placeholder="e.g. 5000"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && check()}
            className={`${inputClass} w-36`}
          />
        </label>
        <label className="flex flex-col gap-1 font-data text-xs text-muted">
          Category
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className={`${inputClass} min-w-44 font-sora`}
          >
            <option value="">Any / base rate</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          onClick={check}
          disabled={busy}
          className="rounded-lg border border-accent/50 bg-accent/15 px-5 py-2 font-sora text-sm font-semibold text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? 'Checking…' : 'Rank cards'}
        </button>
      </div>

      {error && <p role="alert" className="mt-3 font-data text-sm text-red">{error}</p>}

      {result && (
        result.recommendations.length === 0 ? (
          <p className="mt-4 font-data text-sm text-muted">
            No cards yet — add one on the Cards page and set its reward rates.
          </p>
        ) : (
          <>
            <p className="mt-4 font-data text-sm text-muted">
              For {formatRupee(result.amount)}
              {result.category ? ` on ${result.category}` : ''}:
              {result.best_card
                ? <> use <span className="font-sora font-semibold text-accent">{result.best_card}</span>.</>
                : ' no card has a reward rate for this yet — configure rates on the Cards page.'}
            </p>
            <ol className="mt-3 grid grid-cols-1 gap-2">
              {result.recommendations.map((r) => (
                <li
                  key={r.card_id}
                  className={`flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 rounded-xl border px-4 py-3 ${
                    r.recommended
                      ? 'border-accent/50 bg-accent/[0.08]'
                      : 'border-border/70 bg-surface/50'
                  }`}
                >
                  <span className="font-sora text-sm text-text">
                    <span className="mr-2 font-data text-xs text-faint">#{r.rank}</span>
                    {r.card}
                    {r.recommended && (
                      <span className="ml-2 rounded-full border border-accent/40 bg-accent/10 px-2 py-0.5 font-sora text-[11px] text-accent">
                        Best
                      </span>
                    )}
                    {r.top3 && !r.recommended && (
                      <span className="ml-2 rounded-full border border-border px-2 py-0.5 font-sora text-[11px] text-muted">
                        Top 3
                      </span>
                    )}
                    {r.points_expiry_warning && (
                      <span className="ml-2 rounded-full border border-red/40 bg-red/10 px-2 py-0.5 font-sora text-[11px] text-red">
                        points expiring soon
                      </span>
                    )}
                  </span>
                  <span className="font-data text-xs text-muted">
                    {r.estimated_value_inr != null && (
                      <strong className="text-text">≈ {formatRupee(r.estimated_value_inr)}</strong>
                    )}
                    {r.effective_return_pct != null && <> · {r.effective_return_pct}% back</>}
                    {' · '}{formatINR(r.estimated_points)} pts
                    {r.point_value_inr != null && <> @ ₹{r.point_value_inr}/pt</>}
                    {' '}({SOURCE_LABEL[r.rate_source] || r.rate_source})
                    {r.top3 && !r.recommended && r.value_diff_vs_best_inr > 0 && (
                      <> · {formatRupee(r.value_diff_vs_best_inr)} less than best</>
                    )}
                    {r.fee_waiver_remaining != null && !r.fee_waiver_met && (
                      <> · {formatRupee(r.fee_waiver_remaining)} to fee waiver</>
                    )}
                    {r.fee_waiver_met && <> · fee waiver met</>}
                  </span>
                </li>
              ))}
            </ol>
          </>
        )
      )}
    </Card>
  )
}
