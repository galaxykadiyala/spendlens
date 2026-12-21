import { useEffect, useMemo, useState } from 'react'
import { api, formatRupee, CATEGORIES, plural } from '../api'
import { PageHeader, Loading, ErrorState, inputClass, btnClass } from '../components/Common'
import Icon from '../components/icons'

export default function Review() {
  const [queue, setQueue] = useState([])
  const [loading, setLoading] = useState(true)
  // Per-id chosen category in the dropdowns.
  const [choices, setChoices] = useState({})
  // Ids currently animating out after confirmation.
  const [leaving, setLeaving] = useState({})
  // Ids fully removed from view (confirmed).
  const [confirmed, setConfirmed] = useState({})
  const [saving, setSaving] = useState(false)
  // Rows the user has explicitly touched (changed or confirmed) — only these save.
  const [touched, setTouched] = useState(new Set())
  // Minimum amount filter (0 = no filter).
  const [minAmount, setMinAmount] = useState(0)
  const [error, setError] = useState('')
  // Multi-select for bulk categorize.
  const [selected, setSelected] = useState(new Set())
  const [bulkCategory, setBulkCategory] = useState('')
  // Learn a merchant rule from each correction (opt out to change only the
  // selected transactions).
  const [learn, setLearn] = useState(true)
  const [notice, setNotice] = useState('')

  const load = () => {
    setLoading(true)
    setError('')
    api
      .reviewQueue()
      .then((d) => {
        setQueue(d.transactions)
        // Default priority: confident suggestion → current (non-Misc) category →
        // unselected (""), so nothing is saved unless the user picks it.
        const init = {}
        d.transactions.forEach((t) => {
          if (
            t.suggested_category &&
            CATEGORIES.includes(t.suggested_category) &&
            (t.confidence || 0) >= 0.7
          ) {
            init[t.id] = t.suggested_category
          } else if (t.category && t.category !== 'Miscellaneous' && CATEGORIES.includes(t.category)) {
            init[t.id] = t.category
          } else {
            init[t.id] = ''
          }
        })
        setChoices(init)
        setConfirmed({})
        setLeaving({})
        setTouched(new Set())
        setSelected(new Set())
      })
      .catch(() =>
        setError('The review queue could not be fetched. Check that the backend is running, then try again.')
      )
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [])

  // Rows still awaiting review (ignoring the amount filter).
  const pending = useMemo(
    () => queue.filter((t) => !confirmed[t.id]),
    [queue, confirmed]
  )
  // Rows actually shown (after the amount filter).
  const visible = useMemo(
    () => pending.filter((t) => !minAmount || t.amount >= minAmount),
    [pending, minAmount]
  )

  const total = queue.length
  const reviewedCount = Object.keys(confirmed).length
  const pct = total ? Math.round((reviewedCount / total) * 100) : 0

  const markTouched = (id) => setTouched((s) => new Set(s).add(id))
  const setChoice = (id, cat) => {
    setChoices((c) => ({ ...c, [id]: cat }))
    markTouched(id)
  }

  // Animate a card out, then mark it confirmed (removed from the list).
  const animateOut = (ids) => {
    const mark = {}
    ids.forEach((id) => (mark[id] = true))
    setLeaving((l) => ({ ...l, ...mark }))
    setTimeout(() => {
      setConfirmed((c) => ({ ...c, ...mark }))
    }, 300)
  }

  // Summarize a bulk-categorize response, incl. retroactive rule applies.
  const reportResult = (res) => {
    if (!res) return
    const parts = [`Categorized ${plural(res.updated, 'transaction')}`]
    if (res.learned?.length) {
      parts.push(
        `learned ${plural(res.learned.length, 'merchant rule')} ` +
        `(${res.learned.map((l) => `“${l.pattern}” → ${l.category}`).join(', ')})`,
      )
      if (res.retroactive_updated) {
        parts.push(`retroactively re-tagged ${plural(res.retroactive_updated, 'transaction')}`)
      }
    }
    setNotice(parts.join(' · '))
  }

  const confirmOne = async (id) => {
    const category = choices[id]
    if (!category) return
    markTouched(id)
    try {
      const res = await api.bulkCategorize([{ id, category, learn }])
      reportResult(res)
      animateOut([id])
    } catch (e) {
      // Leave the card in place on failure.
    }
  }

  const toggleSelected = (id) =>
    setSelected((sel) => {
      const next = new Set(sel)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const applyToSelected = async () => {
    const items = visible
      .filter((t) => selected.has(t.id) && bulkCategory)
      .map((t) => ({ id: t.id, category: bulkCategory, learn }))
    if (!items.length) return
    setSaving(true)
    try {
      const res = await api.bulkCategorize(items)
      reportResult(res)
      animateOut(items.map((i) => i.id))
      setSelected(new Set())
    } catch (e) {
      // Leave the cards in place on failure.
    } finally {
      setSaving(false)
    }
  }

  // Only save rows the user explicitly touched AND that have a category chosen.
  const saveReviewed = async () => {
    const items = visible
      .filter((t) => touched.has(t.id) && choices[t.id])
      .map((t) => ({ id: t.id, category: choices[t.id], learn }))
    if (!items.length) return
    setSaving(true)
    try {
      const res = await api.bulkCategorize(items)
      reportResult(res)
      animateOut(items.map((i) => i.id))
    } catch (e) {
      // no-op
    } finally {
      setSaving(false)
    }
  }

  if (loading) return (<><PageHeader title="Review Queue" /><Loading /></>)
  if (error) {
    return (
      <>
        <PageHeader title="Review Queue" />
        <ErrorState message={error} onRetry={load} />
      </>
    )
  }

  // Empty / all-done state (only when nothing is left to review at all).
  if (total === 0 || pending.length === 0) {
    return (
      <>
        <PageHeader title="Review Queue" />
        <div className="surface mx-auto flex max-w-lg flex-col items-center gap-3 rounded-[22px] border border-green/30 bg-green/[0.06] px-6 py-10 text-center">
          <span aria-hidden="true" className="flex h-16 w-16 items-center justify-center rounded-full bg-green/15 text-green">
            <Icon name="check" className="h-8 w-8" />
          </span>
          <h2 className="text-xl font-bold tracking-tight text-text">All transactions categorized</h2>
          <p className="text-sm text-muted">Nothing in the review queue. Nice work.</p>
        </div>
      </>
    )
  }

  return (
    <div className="pb-28">
      <PageHeader
        title="Review Queue"
        subtitle={`${plural(visible.length, 'transaction')} need${visible.length === 1 ? 's' : ''} categorization`}
      />

      {/* Progress bar */}
      <div className="mb-6">
        <div className="mb-1 flex justify-between font-data text-xs text-muted">
          <span>
            {reviewedCount} of {total} reviewed
          </span>
          <span>{pct}%</span>
        </div>
        <div
          role="progressbar"
          aria-label="Review progress"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-2 w-full overflow-hidden rounded-full bg-surface-2"
        >
          <div
            className="h-full rounded-full bg-green transition-all duration-300"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>

      {/* Amount filter */}
      <div className="mb-4 flex items-center gap-3">
        <label htmlFor="review-min-amount" className="font-data text-xs text-muted">
          Minimum amount
        </label>
        <input
          id="review-min-amount"
          type="number"
          min={0}
          placeholder="Min ₹ amount"
          value={minAmount || ''}
          onChange={(e) => setMinAmount(Number(e.target.value) || 0)}
          className={`${inputClass} w-44`}
        />
      </div>

      {notice && (
        <p role="status" className="mb-4 rounded-xl border border-green/40 bg-green/[0.07] px-4 py-3 font-data text-sm text-green">
          {notice}
        </p>
      )}

      {/* Bulk categorize: select rows, pick one category, apply to all. */}
      <div className="mb-4 flex flex-wrap items-center gap-3 rounded-2xl border border-border/80 bg-surface/50 px-4 py-3">
        <label className="flex items-center gap-2 font-data text-xs text-muted">
          <input
            type="checkbox"
            aria-label="Select all visible transactions"
            checked={visible.length > 0 && visible.every((t) => selected.has(t.id))}
            onChange={(e) =>
              setSelected(e.target.checked ? new Set(visible.map((t) => t.id)) : new Set())}
            className="h-4 w-4 accent-current"
          />
          Select all visible
        </label>
        <span className="font-data text-xs text-muted">
          {plural(selected.size, 'transaction')} selected
        </span>
        <select
          value={bulkCategory}
          onChange={(e) => setBulkCategory(e.target.value)}
          aria-label="Category to apply to selected transactions"
          className={`${inputClass} min-w-44 font-sora`}
        >
          <option value="">-- Category for selected --</option>
          {CATEGORIES.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
        <button
          type="button"
          onClick={applyToSelected}
          disabled={saving || selected.size === 0 || !bulkCategory}
          className="rounded-lg border border-accent/50 bg-accent/15 px-4 py-2 font-sora text-sm font-semibold text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Apply to selected ({selected.size})
        </button>
        <label className="flex items-center gap-2 font-data text-xs text-muted">
          <input
            type="checkbox"
            checked={learn}
            onChange={(e) => setLearn(e.target.checked)}
            className="h-4 w-4 accent-current"
          />
          Learn merchant rules from corrections
        </label>
      </div>

      {visible.length === 0 && (
        <p className="mb-4 font-data text-sm text-muted">
          No transactions ≥ {formatRupee(minAmount)} — lower the minimum to see more.
        </p>
      )}

      <div className="grid grid-cols-1 gap-3">
        {visible.map((t) => {
          const isLeaving = leaving[t.id]
          return (
            <div
              key={t.id}
              className={`surface rounded-2xl border border-border/80 p-4 transition-all duration-300 sm:p-5 ${
                isLeaving ? 'translate-x-8 opacity-0' : 'translate-x-0 opacity-100'
              }`}
            >
              <div className="flex items-start justify-between gap-4">
                <input
                  type="checkbox"
                  aria-label={`Select ${t.description} for bulk categorize`}
                  checked={selected.has(t.id)}
                  onChange={() => toggleSelected(t.id)}
                  className="mt-1.5 h-4 w-4 shrink-0 accent-current"
                />
                <div className="min-w-0 flex-1">
                  <div className="font-sora text-base font-semibold text-text">{t.description}</div>
                  <div className="mt-0.5 font-data text-xs text-muted">
                    {t.date} · {t.card}
                    {t.suggested_category ? (
                      <span className="ml-2 text-accent">suggested: {t.suggested_category} ({Math.round((t.confidence || 0) * 100)}%)</span>
                    ) : null}
                  </div>
                </div>
                <div className="whitespace-nowrap font-data text-lg font-medium text-accent">
                  {formatRupee(t.amount)}
                </div>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-2 sm:gap-3">
                <select
                  value={choices[t.id] || ''}
                  onChange={(e) => setChoice(t.id, e.target.value)}
                  aria-label={`Category for ${t.description}`}
                  className={`${inputClass} min-w-44 flex-1 font-sora`}
                >
                  <option value="">-- Select --</option>
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => confirmOne(t.id)}
                  disabled={!choices[t.id]}
                  className="rounded-lg border border-green/50 bg-green/10 px-4 py-2 font-sora text-sm text-green transition-colors hover:bg-green/20 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  ✓ Confirm
                </button>
                <button type="button" onClick={() => animateOut([t.id])} className={`${btnClass} px-4 py-2`}>
                  Skip
                </button>
              </div>
            </div>
          )
        })}
      </div>

      {/* Sticky save — only persists rows you actually reviewed. */}
      <div className="fixed inset-x-0 bottom-0 z-30 border-t border-border bg-bg/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6">
          <span className="font-data text-sm text-muted">
            {plural(pending.length, 'transaction')} pending · {touched.size} reviewed
          </span>
          <button
            type="button"
            onClick={saveReviewed}
            disabled={saving || touched.size === 0}
            className="rounded-lg border border-accent/50 bg-accent/15 px-6 py-2 font-sora text-sm font-semibold text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {saving ? 'Saving…' : `Save Reviewed (${touched.size})`}
          </button>
        </div>
      </div>
    </div>
  )
}
