import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, CATEGORIES, colorFor, formatMonth, formatPct, formatRupee, plural,
  sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, CategoryBadge,
  btnClass, inputClass, selectClass,
} from '../components/Common'

function currentMonthValue() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
}

function barColor(budget) {
  if (budget.status === 'over') return 'bg-red'
  if (budget.status === 'warning') return 'bg-accent'
  return 'bg-green'
}

function statusLabel(budget) {
  if (budget.status === 'over') {
    return {
      text: `Over by ${formatRupee(budget.over_by)}`,
      classes: 'border-red/40 bg-red/10 text-red',
    }
  }
  if (budget.status === 'warning') {
    return {
      text: `${formatRupee(budget.remaining)} left`,
      classes: 'border-accent/40 bg-accent/10 text-accent',
    }
  }
  return {
    text: `${formatRupee(budget.remaining)} left`,
    classes: 'border-green/40 bg-green/10 text-green',
  }
}

function BudgetRow({ budget, onSave, onDelete, busy }) {
  const [limit, setLimit] = useState(String(Math.round(budget.monthly_limit)))
  const [editing, setEditing] = useState(false)
  const pct = Math.max(0, budget.pct_used || 0)
  const status = statusLabel(budget)

  useEffect(() => {
    setLimit(String(Math.round(budget.monthly_limit)))
  }, [budget.monthly_limit])

  const save = async () => {
    const value = Number(limit)
    if (!Number.isFinite(value) || value <= 0) return
    await onSave(budget.id, value)
    setEditing(false)
  }

  return (
    <article className="border-b border-border/50 py-4 last:border-0">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <div className="flex min-w-0 items-center gap-2">
          <CategoryBadge category={budget.category} color={colorFor(budget.category)} />
          <span className="font-data text-sm text-muted">
            {formatRupee(budget.spent)} of {formatRupee(budget.monthly_limit)}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span
            className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 font-sora text-xs ${status.classes}`}
          >
            {status.text}
          </span>
          <span className="font-data text-sm font-medium text-text">
            {formatPct(pct)}
          </span>
        </div>
      </div>

      <div
        className="mt-2.5 h-2 overflow-hidden rounded-full bg-white/[0.07]"
        role="progressbar"
        aria-valuenow={Math.round(Math.min(pct, 100))}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={`${budget.category} budget ${formatPct(pct)} used`}
      >
        <div
          className={`h-full rounded-full transition-[width] ${barColor(budget)}`}
          style={{ width: `${Math.min(pct, 100)}%` }}
        />
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <p className="font-data text-[11px] leading-relaxed text-faint">
          Gross {formatRupee(budget.gross_spend)}
          {budget.refunds > 0 && <> · refunds −{formatRupee(budget.refunds)}</>}
          {budget.cashback > 0 && <> · cashback −{formatRupee(budget.cashback)}</>}
          {' · '}{plural(budget.count, 'transaction')}
          {budget.projected_spend != null && (
            <>
              {' · '}projected {formatRupee(budget.projected_spend)} at this pace
              {budget.projected_over && budget.status !== 'over' && (
                <span className="text-accent"> — over budget</span>
              )}
            </>
          )}
        </p>
        {editing ? (
          <div className="flex items-center gap-1.5">
            <label className="sr-only" htmlFor={`limit-${budget.id}`}>
              Monthly limit for {budget.category} in rupees
            </label>
            <input
              id={`limit-${budget.id}`}
              type="number"
              min="1"
              step="100"
              value={limit}
              onChange={(e) => setLimit(e.target.value)}
              className={`${inputClass} w-28 px-2 py-1 text-right`}
            />
            <button type="button" onClick={save} disabled={busy} className={btnClass}>
              Save
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              disabled={busy}
              className={btnClass}
            >
              Cancel
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setEditing(true)}
              disabled={busy}
              className={btnClass}
            >
              Edit limit
            </button>
            <button
              type="button"
              onClick={() => onDelete(budget)}
              disabled={busy}
              className={btnClass}
              aria-label={`Delete ${budget.category} budget`}
            >
              Delete
            </button>
          </div>
        )}
      </div>
    </article>
  )
}

export default function Budgets() {
  const [budgets, setBudgets] = useState([])
  const [knownCategories, setKnownCategories] = useState(CATEGORIES)
  const [month, setMonth] = useState(currentMonthValue)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [formError, setFormError] = useState('')
  const [newCategory, setNewCategory] = useState('')
  const [newLimit, setNewLimit] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.budgets.list(month)
      .then((rows) => setBudgets(Array.isArray(rows) ? rows : []))
      .catch(() => setError('Budgets could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [month])

  useEffect(load, [load])

  // Offer categories that actually appear in the data alongside the
  // built-in list, so custom/override categories can be budgeted too.
  useEffect(() => {
    api.categories()
      .then((rows) => {
        const fromData = (rows || []).map((r) => r.category).filter(Boolean)
        setKnownCategories([...new Set([...CATEGORIES, ...fromData])].sort())
      })
      .catch(() => {})
  }, [])

  const budgetedCategories = useMemo(
    () => new Set(budgets.map((b) => b.category)),
    [budgets]
  )
  const availableCategories = knownCategories.filter(
    (c) => !budgetedCategories.has(c)
  )

  const mutate = async (fn) => {
    setBusy(true)
    setFormError('')
    try {
      await fn()
      load()
      return true
    } catch (err) {
      setFormError(
        err?.response?.data?.detail ||
        'That change could not be saved. Check the values and try again.'
      )
      return false
    } finally {
      setBusy(false)
    }
  }

  const addBudget = async (e) => {
    e.preventDefault()
    const value = Number(newLimit)
    if (!newCategory || !Number.isFinite(value) || value <= 0) {
      setFormError('Pick a category and a monthly limit above ₹0.')
      return
    }
    const ok = await mutate(() =>
      api.budgets.create({ category: newCategory, monthly_limit: value })
    )
    if (ok) {
      setNewCategory('')
      setNewLimit('')
    }
  }

  if (loading) return (<><PageHeader title="Budgets" /><Loading /></>)
  if (error) return (<><PageHeader title="Budgets" /><ErrorState message={error} onRetry={load} /></>)

  const over = budgets.filter((b) => b.status === 'over')
  const warning = budgets.filter((b) => b.status === 'warning')
  const totalLimit = sumRounded(budgets.map((b) => b.monthly_limit))
  const totalSpent = sumRounded(budgets.map((b) => b.spent))
  const isCurrentMonth = month === currentMonthValue()

  return (
    <>
      <PageHeader
        title="Budgets"
        subtitle={
          budgets.length
            ? `${formatMonth(month)} · ${formatRupee(totalSpent)} spent of ${formatRupee(totalLimit)} budgeted (net of refunds/cashback)`
            : `${formatMonth(month)} · no budgets yet`
        }
      >
        <label className="font-data text-sm text-muted" htmlFor="budget-month">
          Month
        </label>
        <input
          id="budget-month"
          type="month"
          value={month}
          onChange={(e) => setMonth(e.target.value || currentMonthValue())}
          className={inputClass}
        />
      </PageHeader>

      {over.length > 0 && (
        <div
          role="alert"
          className="mb-4 rounded-2xl border border-red/40 bg-red/[0.06] px-5 py-4"
        >
          <p className="font-sora text-sm font-semibold text-red">
            🚨 Over budget in {formatMonth(month)}:{' '}
            {over.map((b) => `${b.category} by ${formatRupee(b.over_by)}`).join(' · ')}
          </p>
        </div>
      )}
      {over.length === 0 && warning.length > 0 && (
        <div
          role="alert"
          className="mb-4 rounded-2xl border border-accent/40 bg-accent/[0.06] px-5 py-4"
        >
          <p className="font-sora text-sm font-semibold text-accent">
            ⚠️ Close to the limit:{' '}
            {warning
              .map((b) => `${b.category} (${formatPct(b.pct_used)} used)`)
              .join(' · ')}
          </p>
        </div>
      )}

      <Card
        title="Add a budget"
        subtitle="One monthly limit per category, measured against net spend"
      >
        <form onSubmit={addBudget} className="flex flex-wrap items-end gap-2">
          <div className="flex flex-col gap-1">
            <label className="font-data text-xs text-muted" htmlFor="budget-category">
              Category
            </label>
            <select
              id="budget-category"
              value={newCategory}
              onChange={(e) => setNewCategory(e.target.value)}
              className={`${selectClass} px-3 py-2 text-sm`}
            >
              <option value="">Choose a category…</option>
              {availableCategories.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label className="font-data text-xs text-muted" htmlFor="budget-limit">
              Monthly limit (₹)
            </label>
            <input
              id="budget-limit"
              type="number"
              min="1"
              step="100"
              placeholder="10000"
              value={newLimit}
              onChange={(e) => setNewLimit(e.target.value)}
              className={`${inputClass} w-36 text-right`}
            />
          </div>
          <button type="submit" disabled={busy} className={btnClass}>
            Add budget
          </button>
        </form>
        {formError && (
          <p className="mt-3 font-data text-[13px] text-red" role="alert">
            {formError}
          </p>
        )}
      </Card>

      {budgets.length === 0 ? (
        <div className="mt-6">
          <EmptyState
            title="No budgets yet"
            message="Add a monthly limit for a category above — progress is tracked against net spend, so refunds and cashback count in your favour."
          />
        </div>
      ) : (
        <Card
          title={`${formatMonth(month)} progress`}
          subtitle={
            isCurrentMonth
              ? 'Most at-risk first · projection is a linear pace estimate'
              : 'Most at-risk first'
          }
          className="mt-6"
        >
          {budgets.map((budget) => (
            <BudgetRow
              key={budget.id}
              budget={budget}
              busy={busy}
              onSave={(id, value) =>
                mutate(() => api.budgets.update(id, { monthly_limit: value }))}
              onDelete={(b) => {
                if (window.confirm(`Delete the ${b.category} budget?`)) {
                  mutate(() => api.budgets.remove(b.id))
                }
              }}
            />
          ))}
          <p className="mt-4 font-data text-[11px] leading-relaxed text-faint">
            Spend is net: debits minus refunds, cashback and reversals,
            with a matched refund counted in its purchase's category.
            Fees, interest and bill payments never count toward a budget.
          </p>
        </Card>
      )}
    </>
  )
}
