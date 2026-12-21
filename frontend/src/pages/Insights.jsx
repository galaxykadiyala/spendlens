import { useCallback, useEffect, useState } from 'react'
import { api, plural } from '../api'
import { PageHeader, Loading, EmptyState, ErrorState, InsightCard } from '../components/Common'
import { Stagger } from '../components/ui'

export default function Insights() {
  const [insights, setInsights] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.insights()
      .then(setInsights)
      .catch(() => setError('Insights could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  if (loading) return (<><PageHeader title="Insights" /><Loading /></>)
  if (error) return (<><PageHeader title="Insights" /><ErrorState message={error} onRetry={load} /></>)

  const counts = insights.reduce(
    (acc, i) => {
      acc[i.level] = (acc[i.level] || 0) + 1
      return acc
    },
    { red: 0, amber: 0, green: 0 }
  )

  return (
    <>
      <PageHeader
        title="Insights"
        meta={[
          <span key="alerts"><strong>{plural(counts.red, 'alert')}</strong></span>,
          <span key="watch">{counts.amber} to watch</span>,
          <span key="good">{counts.green} looking good</span>,
        ]}
      />
      {insights.length === 0 ? (
        <EmptyState message="No insights yet. Parse statements to generate insights." />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {insights.map((ins, i) => (
            <Stagger key={i} index={i} className="h-full">
              <InsightCard insight={ins} />
            </Stagger>
          ))}
        </div>
      )}
    </>
  )
}
