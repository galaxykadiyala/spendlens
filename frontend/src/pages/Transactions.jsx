import { useEffect, useMemo, useState } from 'react'
import {
  api, formatINR, formatRupee, formatSignedRupee, signedAmount,
  txnType, txnTypeLabel, TXN_TYPES, colorFor, CATEGORIES, formatMonth, plural,
} from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState,
  inputClass, btnClass, thClass, tdClass, rowClass,
} from '../components/Common'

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

  const onAutoMatch = () => {
    postJson('/api/transactions/auto-exclude-refunds').then((d) => {
      showToast(`${plural(d.pairs_found || 0, 'refund')} matched to original purchases`)
      load()
    })
  }

  const Th = ({ label, k, right }) => (
    <th
      scope="col"
      aria-sort={sort === k ? (dir === 'ASC' ? 'ascending' : 'descending') : undefined}
      className={`${thClass} ${right ? 'text-right' : 'text-left'}`}
    >
      <button
        type="button"
        onClick={() => toggleSort(k)}
        aria-label={`Sort by ${label}`}
        className={`inline-flex items-center gap-1 uppercase tracking-[0.08em] transition-colors hover:text-text ${sort === k ? 'text-accent' : ''}`}
      >
        {label}
        <span aria-hidden="true" className="text-[9px]">
          {sort === k ? (dir === 'ASC' ? '▲' : '▼') : '↕'}
        </span>
      </button>
    </th>
  )

  return (
    <>
      <PageHeader title="Transactions" subtitle={`${plural(data.total, 'transaction')} matching`}>
        <button type="button" onClick={onAutoMatch} className={btnClass}>
⟲ Match refunds
        </button>
        <a
          href={api.exportCsvUrl()}
          className={`${btnClass} border-accent/40 text-accent hover:border-accent/60 hover:text-accent`}
          title="Active transactions as CSV"
        >
          ⬇ Export CSV
        </a>
        <a
          href={api.exportJsonUrl()}
          className={btnClass}
          title="Full export: all transactions (incl. excluded), statements, rewards"
        >
          ⬇ Export JSON
        </a>
        <a
          href={api.exportStatementsCsvUrl()}
          className={btnClass}
          title="Statement records (totals, due dates, reconciliation) as CSV"
        >
          ⬇ Statements CSV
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

      <Card>
        {loading ? (
          <Loading />
        ) : error ? (
          <ErrorState message={error} onRetry={load} />
        ) : data.transactions.length === 0 ? (
          <EmptyState message="No transactions match these filters." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] border-collapse">
              <caption className="sr-only">Transactions matching the current filters</caption>
              <thead>
                <tr className="border-b border-border">
                  <Th label="Date" k="date" />
                  <Th label="Description" k="description" />
                  <Th label="Type" k="txn_type" />
                  <Th label="Amount" k="amount" right />
                  <Th label="Card" k="card" />
                  <th scope="col" className={`${thClass} text-left`}>Category</th>
                  <th scope="col" className={`${thClass} text-center`}>Excl</th>
                </tr>
              </thead>
              <tbody>
                {data.transactions.map((t) => {
                  const ex = !!t.excluded
                  return (
                  <tr
                    key={t.id}
                    className={`${rowClass} ${ex ? 'opacity-50 line-through' : ''}`}
                  >
                    <td className={`${tdClass} whitespace-nowrap text-left text-muted`}>{t.date}</td>
                    <td className={`${tdClass} text-left font-sora text-text`}>{t.description}</td>
                    <td className={`${tdClass} whitespace-nowrap text-left`}>
                      <span className={`rounded-full border px-2 py-0.5 font-sora text-[11px] ${
                        signedAmount(t) < 0
                          ? 'border-green/40 bg-green/10 text-green'
                          : txnType(t) === 'payment'
                            ? 'border-border bg-surface/60 text-muted'
                            : 'border-border bg-surface/60 text-text'
                      }`}>
                        {txnTypeLabel(t)}
                      </span>
                    </td>
                    <td className={`${tdClass} whitespace-nowrap text-right font-medium ${signedAmount(t) < 0 ? 'text-green' : 'text-text'}`}>{formatSignedRupee(t)}</td>
                    <td className={`${tdClass} text-left text-muted`}>{t.card}</td>
                    <td className={`${tdClass} text-left`}>
                      <select
                        value={CATEGORIES.includes(t.category) ? t.category : 'Miscellaneous'}
                        onChange={(e) => onRecategorize(t.id, e.target.value)}
                        aria-label={`Category for ${t.description}`}
                        className="rounded-lg border border-border bg-bg/70 px-2 py-1 font-sora text-xs no-underline transition-colors hover:border-faint/60"
                        style={{ color: colorFor(t.category) }}
                      >
                        {CATEGORIES.map((c) => (<option key={c} value={c}>{c}</option>))}
                      </select>
                    </td>
                    <td className={`${tdClass} text-center`}>
                      <button
                        type="button"
                        onClick={() => onToggleExclude(t)}
                        aria-pressed={ex}
                        aria-label={ex ? 'Excluded from totals; activate to include' : 'Exclude from totals'}
                        title={ex ? 'Excluded — click to include' : 'Click to exclude from totals'}
                        className={`rounded-full px-1 text-base leading-none transition-colors ${ex ? 'text-red' : 'text-faint hover:text-text'}`}
                      >
                        {ex ? '●' : '○'}
                      </button>
                    </td>
                  </tr>
                  )
                })}
              </tbody>
            </table>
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
              ← Prev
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
              Next →
            </button>
          </div>
        )}
      </Card>
    </>
  )
}
