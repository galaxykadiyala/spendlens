import { useCallback, useEffect, useState } from 'react'
import { api, formatRupee, formatCount, formatDate, colorFor, plural, sumRounded } from '../api'
import {
  PageHeader, Loading, EmptyState, ErrorState, CategoryBadge, RoundingNote,
} from '../components/Common'
import { Avatar, Stagger } from '../components/ui'

export default function Merchants() {
  const [merchants, setMerchants] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.merchants()
      .then(setMerchants)
      .catch(() => setError('Merchant data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  if (loading) return (<><PageHeader title="Top Merchants" /><Loading /></>)
  if (error) return (<><PageHeader title="Top Merchants" /><ErrorState message={error} onRetry={load} /></>)
  if (!merchants.length) return (<><PageHeader title="Top Merchants" /><EmptyState /></>)

  const listedTotal = sumRounded(merchants.map((m) => m.total))
  const topTotal = Math.max(1, ...merchants.map((m) => m.total))

  return (
    <>
      <PageHeader
        title="Top Merchants"
        meta={[
          <span key="count">top {plural(merchants.length, 'merchant')}</span>,
          <span key="total"><strong>{formatRupee(listedTotal)}</strong> combined net</span>,
        ]}
      />
      <section className="surface overflow-hidden rounded-[22px] border border-border/70" aria-label="Merchants ranked by net spend">
        {merchants.map((m, i) => (
          <Stagger key={m.merchant} index={i}>
            <div className="flex items-center gap-3.5 border-b border-border/50 px-4 py-3.5 transition-colors last:border-0 hover:bg-surface/60 sm:px-5">
              <span className="font-data w-6 shrink-0 text-center text-sm font-bold text-faint">
                {i + 1}
              </span>
              <Avatar name={m.merchant} size={44} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-[15px] font-semibold tracking-tight text-text">{m.merchant}</p>
                <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-faint">
                  <CategoryBadge category={m.category} color={colorFor(m.category)} />
                  <span>{plural(m.count, 'transaction')}</span>
                  {m.last_seen && <span>last {formatDate(m.last_seen)}</span>}
                  {m.refunds > 0 && <span className="font-medium text-green">refunds −{formatRupee(m.refunds)}</span>}
                </p>
                <div
                  aria-hidden="true"
                  className="mt-2 h-1.5 max-w-md overflow-hidden rounded-full bg-surface-2"
                >
                  <div
                    className="h-full rounded-full transition-all duration-700"
                    style={{
                      width: `${Math.max(2, (m.total / topTotal) * 100)}%`,
                      background: colorFor(m.category),
                    }}
                  />
                </div>
              </div>
              <p className="font-data shrink-0 text-right text-[16px] font-bold tracking-tight text-text">
                {formatRupee(m.total)}
                <span className="block text-[11.5px] font-medium text-faint">
                  {formatCount(m.count)} txns
                </span>
              </p>
            </div>
          </Stagger>
        ))}
      </section>
      <RoundingNote className="mt-3" />
    </>
  )
}
