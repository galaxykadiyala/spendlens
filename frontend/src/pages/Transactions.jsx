import { useEffect, useMemo, useState } from 'react'
import {
  api, formatINR, formatRupee, formatSignedRupee, signedAmount,
  txnType, txnTypeLabel, TXN_TYPES, colorFor, CATEGORIES, formatMonth, formatDate, plural,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState,
  inputClass, btnClass, CategoryBadge,
} from '../components/Common'
import { Avatar, Stagger } from '../components/ui'
import Icon from '../components/icons'

export default function Transactions() {
  const [data, setData] = useState({ transactions: [], total: 0, pages: 1 })
  const [summary, setSummary] = useState(null)
  const [loading, setLoading] = useState(true)

  // Filters
  const [q, setQ] = useState('')
  const [card, setCard] = useState('')
  const [category, setCategory] = useState('')
  const [month, setMonth] = useState('')
  const [txnTypeFilter, setTxnTypeFilter] = useState('')
  const [maxRange, setMaxRange] = useState(100000)
  const [amountCap, setAmountCap] = useState(100000)
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState('date')
  const [dir, setDir] = useState('DESC')
  const [showExcluded, setShowExcluded] = useState(false)
  const [toast, setToast] = useState('')
  const [error, setError] = useState('')

  const perPage = 50

  const showToast = (msg) => {
    setToast(msg)
    setTimeout(() => setToast(''), 3500)
  }

  const postJson = (url, body) =>
    fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    }).then((r) => r.json())

  // Load summary once for filter option lists + amount slider bounds.
  useEffect(() => {
    api.summary().then((s) => {
      setSummary(s)
    })
  }, [])

  // Determine a sensible slider max from the largest transaction (loaded lazily).
  useEffect(() => {
    api.transactions({ per_page: 1, sort: 'amount', dir: 'DESC' }).then((d) => {
      const top = d.transactions[0]?.amount || 100000
      const ceiling = Math.ceil(top / 1000) * 1000 || 100000
      setMaxRange(ceiling)
      setAmountCap(ceiling)
    })
  }, [])

  const cards = summary?.cards || []

  const load = () => {
    setLoading(true)
    setError('')
    const params = { page, per_page: perPage, sort, dir }
    if (q) params.q = q
    if (card) params.card = card
    if (category) params.category = category
    if (month) params.month = month
    if (txnTypeFilter) params.txn_type = txnTypeFilter
    if (amountCap < maxRange) params.max_amount = amountCap
    if (!showExcluded) params.excluded = 0 // hide excluded unless toggled on
    api
      .transactions(params)
      .then(setData)
      .catch(() =>
        setError('Transactions could not be fetched. Check that the backend is running, then try again.')
      )
      .finally(() => setLoading(false))
  }

  // Reload on any filter/sort/page change (debounced for search text).
  useEffect(() => {
    const id = setTimeout(load, 250)
    return () => clearTimeout(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, card, category, month, txnTypeFilter, amountCap, page, sort, dir, showExcluded])

  // Reset to page 1 when filters change.
  useEffect(() => {
    setPage(1)
  }, [q, card, category, month, txnTypeFilter, amountCap, sort, dir, showExcluded])

  const months = summary?.months || []
  const cardOptions = useMemo(() => {
    // Derive cards from current page if summary lacks them.
    const set = new Set(data.transactions.map((t) => t.card).filter(Boolean))
    return [...set].sort()
  }, [data])

  const toggleSort = (key) => {
    if (sort === key) setDir(dir === 'ASC' ? 'DESC' : 'ASC')
    else {
      setSort(key)
      setDir('DESC')
    }
  }

  const onRecategorize = (id, newCat) => {
    api.recategorize({ id, category: newCat }).then(() => load())
  }

  const onToggleExclude = (t) => {
    postJson(`/api/transactions/${t.id}/exclude`, { excluded: !t.excluded }).then(() => load())
  }

  const onRefundPair = (t) => {
    postJson(`/api/transactions/${t.id}/refund-pair`, { enabled: !t.user_refund_pair })
      .then((d) => {
        showToast(d.refund_pair ? 'Marked as refund pair — nets against spend' : 'Refund-pair mark removed')
        load()
      })
  }

  const onAutoMatch = () => {
    postJson('/api/transactions/auto-exclude-refunds').then((d) => {
      showToast(`${plural(d.pairs_found || 0, 'refund')} matched to original purchases`)
      load()
    })
  }

  const sortOptions = [
    ['date', 'Date'],
    ['amount', 'Amount'],
    ['description', 'Name'],
    ['card', 'Card'],
    ['txn_type', 'Type'],
  ]

  // Group the page into a day-by-day feed (order follows the sort).
  const groups = useMemo(() => {
    const out = []
    const byDay = new Map()
    for (const t of data.transactions) {
      const day = t.date || 'Unknown date'
      if (!byDay.has(day)) {
        const group = { day, items: [], total: 0 }
        byDay.set(day, group)
        out.push(group)
      }
      const group = byDay.get(day)
      group.items.push(t)
      if (!t.excluded) group.total += signedAmount(t)
    }
    return out
  }, [data.transactions])

  const dayLabel = (day) => {
    const today = new Date()
    const iso = (d) => d.toISOString().slice(0, 10)
    const yesterday = new Date(today)
    yesterday.setDate(today.getDate() - 1)
    if (day === iso(today)) return 'Today'
    if (day === iso(yesterday)) return 'Yesterday'
    return formatDate(day)
  }

  return (
    <>
      <PageHeader
        title="Transactions"
        meta={[
          <span key="total"><strong>{plural(data.total, 'transaction')}</strong> matching</span>,
          <span key="page">page {formatINR(page)} of {formatINR(data.pages)}</span>,
        ]}
      >
        <button type="button" onClick={onAutoMatch} className={btnClass}>
Match refunds
        </button>
        <a
          href={api.exportCsvUrl()}
          className={`${btnClass} border-accent/40 text-accent hover:border-accent/60 hover:text-accent`}
          title="Active transactions as CSV"
        >
          Export CSV
        </a>
        <a
          href={api.exportJsonUrl()}
          className={btnClass}
          title="Full export: all transactions (incl. excluded), statements, rewards"
        >
          Export JSON
        </a>
        <a
          href={api.exportStatementsCsvUrl()}
          className={btnClass}
          title="Statement records (totals, due dates, reconciliation) as CSV"
        >
          Statements CSV
        </a>
      </PageHeader>

      {toast && (
        <div role="status" className="mb-4 rounded-xl border border-green/40 bg-green/10 px-4 py-2.5 font-data text-sm text-green">
          {toast}
        </div>
      )}

      <Card className="mb-4">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search description…"
            aria-label="Search description"
            className={inputClass}
          />
          <select
            value={card}
            onChange={(e) => setCard(e.target.value)}
            aria-label="Filter by card"
            className={`${inputClass} font-data`}
          >
            <option value="">All cards</option>
            {(cards.length ? cards : cardOptions).map((c) => (<option key={c} value={c}>{c}</option>))}
          </select>
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            aria-label="Filter by category"
            className={inputClass}
          >
            <option value="">All categories</option>
            {CATEGORIES.map((c) => (<option key={c} value={c}>{c}</option>))}
          </select>
          <select
            value={month}
            onChange={(e) => setMonth(e.target.value)}
            aria-label="Filter by month"
            className={inputClass}
          >
            <option value="">All months</option>
            {months.map((m) => (<option key={m} value={m}>{formatMonth(m)}</option>))}
          </select>
          <select
            value={txnTypeFilter}
            onChange={(e) => setTxnTypeFilter(e.target.value)}
            aria-label="Filter by transaction type"
            className={inputClass}
          >
            <option value="">All types</option>
            {TXN_TYPES.map((t) => (<option key={t.key} value={t.key}>{t.label}</option>))}
          </select>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <label htmlFor="txn-max-amount" className="font-data text-xs text-muted">Max amount</label>
          <input
            id="txn-max-amount"
            type="range"
            min={0}
            max={maxRange}
            step={500}
            value={amountCap}
            onChange={(e) => setAmountCap(Number(e.target.value))}
            className="min-w-40 flex-1"
          />
          <span className="font-data text-sm text-accent">≤ {formatRupee(amountCap)}</span>
          <label className="ml-4 flex items-center gap-2 font-data text-xs text-muted">
            <input
              type="checkbox"
              checked={showExcluded}
              onChange={(e) => setShowExcluded(e.target.checked)}
            />
            Show excluded
          </label>
        </div>
      </Card>

      <div className="mb-3 flex flex-wrap items-center gap-1.5" role="group" aria-label="Sort transactions">
        <span className="mr-1 text-[13px] font-medium text-muted">Sort</span>
        {sortOptions.map(([key, label]) => (
          <button
            key={key}
            type="button"
            aria-pressed={sort === key}
            onClick={() => toggleSort(key)}
            className={`pill transition-colors ${
              sort === key ? 'border-accent/50 bg-accent/12 font-semibold text-accent' : 'hover:text-text'
            }`}
          >
            {label}
            {sort === key && (
              <Icon name={dir === 'ASC' ? 'arrowUp' : 'arrowDown'} className="h-3.5 w-3.5" />
            )}
          </button>
        ))}
      </div>

      {loading ? (
        <Loading />
      ) : error ? (
        <ErrorState message={error} onRetry={load} />
      ) : data.transactions.length === 0 ? (
        <EmptyState
          title="No matches"
          message="No transactions match these filters. Try widening the search or clearing a filter."
          showCommand={false}
        />
      ) : (
        <div className="space-y-6">
          {groups.map((group, gi) => (
            <section key={group.day} aria-label={`Transactions on ${dayLabel(group.day)}`}>
              <div className="mb-2 flex items-baseline justify-between px-1">
                <h2 className="text-sm font-bold tracking-tight text-text">
                  {dayLabel(group.day)}
                  <span className="ml-2 font-medium text-faint">{plural(group.items.length, 'transaction')}</span>
                </h2>
                <span className={`font-data text-sm font-semibold ${group.total < 0 ? 'text-green' : 'text-muted'}`}>
                  {group.total < 0 ? '−' : ''}{formatRupee(Math.abs(group.total))}
                </span>
              </div>
              <div className="surface overflow-hidden rounded-[22px] border border-border/70">
                {group.items.map((t, i) => {
                  const ex = !!t.excluded
                  const credit = signedAmount(t) < 0
                  return (
                    <Stagger key={t.id} index={Math.min(gi * 2 + i, 10)}>
                      <div
                        className={`flex items-center gap-3 border-b border-border/50 px-4 py-3 transition-colors last:border-0 hover:bg-surface/60 ${
                          ex ? 'opacity-50' : ''
                        }`}
                      >
                        <Avatar name={t.description || t.category} size={42} />
                        <div className="min-w-0 flex-1">
                          <p className={`truncate text-sm font-semibold text-text ${ex ? 'line-through' : ''}`}>
                            {t.description}
                          </p>
                          <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-faint">
                            <span>{t.card}</span>
                            <span aria-hidden="true">·</span>
                            <span className={credit ? 'font-medium text-green' : ''}>{txnTypeLabel(t)}</span>
                          </p>
                        </div>
                        <div className="hidden shrink-0 sm:block">
                          <CategoryBadge category={t.effective_category || t.category} color={colorFor(t.effective_category || t.category)} />
                        </div>
                        <select
                          value={CATEGORIES.includes(t.effective_category || t.category) ? (t.effective_category || t.category) : 'Miscellaneous'}
                          onChange={(e) => onRecategorize(t.id, e.target.value)}
                          aria-label={`Category for ${t.description}`}
                          className="hidden w-36 shrink-0 rounded-[10px] border border-border bg-input px-2 py-1.5 text-[12.5px] font-medium text-text md:block"
                        >
                          {CATEGORIES.map((c) => (<option key={c} value={c}>{c}</option>))}
                        </select>
                        <p className={`font-data w-24 shrink-0 text-right text-[15px] font-bold tracking-tight ${credit ? 'text-green' : 'text-text'}`}>
                          {formatSignedRupee(t)}
                        </p>
                        {(t.is_credit || credit) && (
                          <button
                            type="button"
                            onClick={() => onRefundPair(t)}
                            aria-pressed={!!t.user_refund_pair}
                            title={t.user_refund_pair ? 'User-confirmed refund pair — click to undo' : 'Mark as refund pair (nets against spend)'}
                            className={`shrink-0 rounded-full border px-2.5 py-1 text-[11.5px] font-semibold transition-colors ${t.user_refund_pair ? 'border-green/50 bg-green/10 text-green' : 'border-border text-faint hover:text-text'}`}
                          >
                            {t.user_refund_pair ? 'Refund pair ✓' : 'Refund pair'}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => onToggleExclude(t)}
                          aria-pressed={ex}
                          aria-label={ex ? 'Excluded from totals; activate to include' : 'Exclude from totals'}
                          title={ex ? 'Excluded — click to include' : 'Click to exclude from totals'}
                          className={`shrink-0 rounded-full p-1.5 transition-colors ${ex ? 'text-red' : 'text-faint hover:bg-surface hover:text-text'}`}
                        >
                          <Icon name={ex ? 'close' : 'check'} className="h-4 w-4" />
                        </button>
                      </div>
                    </Stagger>
                  )
                })}
              </div>
            </section>
          ))}
        </div>
      )}

      {data.pages > 1 && (
          <div className="mt-4 flex items-center justify-between font-data text-sm text-muted">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className={btnClass}
            >
              Prev
            </button>
            <span>
              Page {formatINR(page)} / {formatINR(data.pages)}
            </span>
            <button
              type="button"
              disabled={page >= data.pages}
              onClick={() => setPage((p) => Math.min(data.pages, p + 1))}
              className={btnClass}
            >
              Next
            </button>
        </div>
      )}
    </>
  )
}
