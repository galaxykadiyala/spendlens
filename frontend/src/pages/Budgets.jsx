import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, CATEGORIES, colorFor, formatMonth, formatPct, formatRupee, plural,
  sumRounded,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, CategoryBadge,
  btnClass, inputClass, selectClass,
} from '../components/Common'
import { Avatar, ProgressRing, Stagger } from '../components/ui'
import Icon from '../components/icons'

function currentMonthValue() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
}

function ringColor(budget) {
  if (budget.status === 'over') return 'rgb(var(--c-red))'
  if (budget.status === 'warning') return 'rgb(var(--c-amber))'
  return colorFor(budget.category)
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
    <article className="surface card-hover flex h-full flex-col rounded-[24px] border border-border/70 p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <Avatar name={budget.category} size={42} />
          <div className="min-w-0">
            <p className="truncate text-[15px] font-bold tracking-tight text-text">{budget.category}</p>
            <p className="text-[12.5px] text-faint">{plural(budget.count, 'transaction')}</p>
          </div>
        </div>
        <span className={`pill shrink-0 ${status.classes}`}>{status.text}</span>
      </div>

      <div className="mt-5 flex items-center gap-5">
        <ProgressRing
          pct={pct}
          size={104}
          stroke={10}
          color={ringColor(budget)}
          label={formatPct(pct)}
          sublabel="used"
        />
        <div className="min-w-0">
          <p className="font-data text-[26px] font-bold leading-tight tracking-tight text-text">
            {formatRupee(budget.spent)}
          </p>
          <p className="text-sm text-muted">of {formatRupee(budget.monthly_limit)} limit</p>
          <p className="mt-2 text-[12.5px] leading-relaxed text-faint">
            Gross {formatRupee(budget.gross_spend)}
            {budget.refunds > 0 && <> · refunds −{formatRupee(budget.refunds)}</>}
            {budget.cashback > 0 && <> · cashback −{formatRupee(budget.cashback)}</>}
          </p>
          {budget.projected_spend != null && (
            <p className="mt-1 text-[12.5px] text-faint">
              Projected {formatRupee(budget.projected_spend)} at this pace
              {budget.projected_over && budget.status !== 'over' && (
                <span className="font-semibold text-amber"> — over budget</span>
              )}
            </p>
          )}
        </div>
      </div>

      <div className="mt-auto pt-5">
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
              className={`${btnClass} hover:text-red`}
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
        meta={[
          <span key="month"><strong>{formatMonth(month)}</strong></span>,
          ...(budgets.length
            ? [
                <span key="spent">{formatRupee(totalSpent)} spent</span>,
                <span key="limit">of {formatRupee(totalLimit)} budgeted</span>,
                <span key="net">net of refunds</span>,
              ]
            : [<span key="none">no budgets yet</span>]),
        ]}
      >
        <label className="text-[13px] font-medium text-muted" htmlFor="budget-month">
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
          <p className="flex items-center gap-2 text-sm font-semibold text-red">
            Over budget in {formatMonth(month)}:{' '}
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
            Close to the limit:{' '}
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
            <label className="text-[13px] font-medium text-muted" htmlFor="budget-category">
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
            <label className="text-[13px] font-medium text-muted" htmlFor="budget-limit">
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
            showCommand={false}
          />
        </div>
      ) : (
        <section className="mt-8" aria-label={`${formatMonth(month)} budget progress`}>
          <div className="mb-3">
            <h2 className="text-[17px] font-bold tracking-tight text-text">
              {formatMonth(month)} progress
            </h2>
            <p className="mt-0.5 text-[13px] text-muted">
              {isCurrentMonth
                ? 'Most at-risk first · projection is a linear pace estimate'
                : 'Most at-risk first'}
            </p>
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {budgets.map((budget, i) => (
            <Stagger key={budget.id} index={i} className="h-full">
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
            </Stagger>
          ))}
          </div>
          <p className="mt-4 text-[12px] leading-relaxed text-faint">
            Spend is net: debits minus refunds, cashback and reversals,
            with a matched refund counted in its purchase's category.
            Fees, interest and bill payments never count toward a budget.
          </p>
        </section>
      )}
    </>
  )
}
