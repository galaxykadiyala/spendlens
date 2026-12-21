import { useCallback, useEffect, useState } from 'react'
import { api, formatRupee, formatCount, colorFor, plural, sumRounded } from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState, CategoryBadge,
  thClass, tdClass, rowClass,
} from '../components/Common'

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

  return (
    <>
      <PageHeader
        title="Top Merchants"
        subtitle={`Top ${plural(merchants.length, 'merchant')} by net spend · ${formatRupee(listedTotal)} combined`}
      />
      <Card>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[680px] border-collapse">
            <caption className="sr-only">Merchants ranked by total spend</caption>
            <thead>
              <tr className="border-b border-border">
                <th scope="col" className={`${thClass} text-left`}>#</th>
                <th scope="col" className={`${thClass} text-left`}>Merchant</th>
                <th scope="col" className={`${thClass} text-left`}>Category</th>
                <th scope="col" className={`${thClass} text-right`}>Net</th>
                <th scope="col" className={`${thClass} text-right`}>Refunds</th>
                <th scope="col" className={`${thClass} text-right`}>Txns</th>
                <th scope="col" className={`${thClass} text-right`}>Last Seen</th>
              </tr>
            </thead>
            <tbody>
              {merchants.map((m, i) => (
                <tr key={m.merchant} className={rowClass}>
                  <td className={`${tdClass} text-faint`}>{i + 1}</td>
                  <td className={`${tdClass} font-sora text-text`}>{m.merchant}</td>
                  <td className={`${tdClass}`}>
                    <CategoryBadge category={m.category} color={colorFor(m.category)} />
                  </td>
                  <td className={`${tdClass} whitespace-nowrap text-right font-medium text-text`}>
                    {formatRupee(m.total)}
                  </td>
                  <td className={`${tdClass} whitespace-nowrap text-right ${m.refunds > 0 ? 'text-green' : 'text-faint'}`}>
                    {m.refunds > 0 ? `−${formatRupee(m.refunds)}` : '—'}
                  </td>
                  <td className={`${tdClass} text-right text-muted`}>{formatCount(m.count)}</td>
                  <td className={`${tdClass} whitespace-nowrap text-right text-muted`}>{m.last_seen}</td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="border-t border-border">
                <td colSpan={3} className={`${tdClass} font-sora text-muted`}>
                  Combined ({plural(merchants.length, 'merchant')})
                </td>
                <td className={`${tdClass} whitespace-nowrap text-right font-medium text-accent`}>
                  {formatRupee(listedTotal)}
                </td>
                <td colSpan={3} />
              </tr>
            </tfoot>
          </table>
        </div>
      </Card>
    </>
  )
}
