import { useCallback, useEffect, useState } from 'react'
import { api, formatMonth, formatRupee, plural, sumRounded } from '../api'
import {
  Card, PageHeader, Loading, EmptyState, ErrorState,
  thClass, tdClass, rowClass,
} from '../components/Common'
import StatCard from '../components/StatCard'

function statusLabel(plan) {
  if (plan.status === 'completed') return 'Completed'
  if (plan.status === 'active') return 'Active'
  return 'Status unknown'
}

function PossiblePlans({ plans, onReview }) {
  if (!plans?.length) return null
  return (
    <details className="mt-6">
      <summary className="cursor-pointer font-sora text-sm font-semibold text-muted">
        Possible EMIs ({plans.length}) — weak signals only, not counted above
      </summary>
      <p className="mt-2 font-data text-xs leading-relaxed text-faint">
        These rows carry a bare EMI badge with no instalment counter, tenure
        or loan reference — often just large purchases. Confirm only the
        ones that really are EMIs; dismissed ones stay hidden.
      </p>
      <div className="mt-3 space-y-3">
        {plans.map((plan) => (
          <Card
            key={plan.id}
            title={`${plan.merchant} · ${plan.card}`}
            subtitle={`${plural(plan.instalments_seen, 'row')} · ${formatRupee(plan.total_paid)} total · since ${formatMonth(plan.first_seen.slice(0, 7))}`}
            action={
              <span className="flex gap-2">
                <button type="button" onClick={() => onReview(plan.id, 'confirmed')}
                  className="rounded-lg border border-border bg-surface/60 px-3 py-1.5 font-sora text-sm text-muted transition-colors hover:text-text">
                  This is an EMI
                </button>
                <button type="button" onClick={() => onReview(plan.id, 'dismissed')}
                  className="rounded-lg border border-border bg-surface/60 px-3 py-1.5 font-sora text-sm text-muted transition-colors hover:text-text">
                  Not an EMI
                </button>
              </span>
            }
          />
        ))}
      </div>
    </details>
  )
}

function PlanCard({ plan, onReview }) {
  const [open, setOpen] = useState(false)
  const progress = plan.tenure_months
    ? Math.min(100, Math.round((plan.instalments_seen / plan.tenure_months) * 100))
    : null
  return (
    <Card
      title={`${plan.merchant} · ${plan.card}`}
      subtitle={`${statusLabel(plan)}${plan.source === 'statement section' ? ' · statement EMI section' : ''} · ${plural(plan.instalments_seen, 'instalment')} seen${
        plan.tenure_months ? ` of ${plan.tenure_months}` : ''
      } · since ${formatMonth(plan.first_seen.slice(0, 7))}`}
      action={
        <span className="flex gap-2">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="rounded-lg border border-border bg-surface/60 px-3 py-1.5 font-sora text-sm text-muted transition-colors hover:border-faint/60 hover:text-text"
          >
            {open ? 'Hide schedule' : 'Schedule'}
          </button>
          <button
            type="button"
            onClick={() => onReview(plan.id, 'dismissed')}
            className="rounded-lg border border-border bg-surface/60 px-3 py-1.5 font-sora text-sm text-muted transition-colors hover:text-text"
          >
            Not an EMI
          </button>
        </span>
      }
    >
      <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2">
        <div>
          <div className="font-data text-2xl font-medium tracking-tight text-text">
            {formatRupee(plan.monthly_amount)}
            <span className="text-sm text-muted"> / month</span>
          </div>
        </div>
        <div className="font-data text-xs text-muted">
          Paid {formatRupee(plan.total_paid)}
          {plan.principal_paid > 0 && (
            <> · principal {formatRupee(plan.principal_paid)}</>
          )}
          {plan.interest_paid > 0 && (
            <> · interest {formatRupee(plan.interest_paid)}</>
          )}
        </div>
        <div className="font-data text-xs text-muted">
          {plan.remaining_instalments != null ? (
            <>
              {plural(plan.remaining_instalments, 'instalment')} left · about{' '}
              {formatRupee(plan.remaining_amount_estimate)} remaining
            </>
          ) : (
            'Remaining instalments unknown (no tenure in descriptions)'
          )}
        </div>
        {plan.next_expected_month && plan.status !== 'completed' && (
          <div className="font-data text-xs text-faint">
            Next expected {formatMonth(plan.next_expected_month)}
          </div>
        )}
      </div>

      {progress != null && (
        <div
          className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface"
          role="progressbar"
          aria-valuenow={progress}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={`${progress}% of instalments seen`}
        >
          <div className="h-full rounded-full bg-accent" style={{ width: `${progress}%` }} />
        </div>
      )}

      {plan.counter_reset && (
        <p className="mt-3 font-data text-xs leading-relaxed text-accent">
          Instalment numbers restart in this group, so two separate plans for
          this merchant may be merged here.
        </p>
      )}

      {plan.double_count_risk && (
        <div className="mt-3 rounded-xl border border-accent/40 bg-accent/[0.06] p-3">
          <p className="font-sora text-sm font-semibold text-text">
            Possible double count — review
          </p>
          <ul className="mt-1 space-y-1 font-data text-xs leading-relaxed text-muted">
            {plan.double_count_risk.candidates.map((c, i) => (
              <li key={c.transaction_id ?? i}>
                {c.date} · {c.description} · {formatRupee(c.amount)} — {c.reason}
              </li>
            ))}
          </ul>
          <p className="mt-1 font-data text-xs text-faint">{plan.double_count_risk.note}</p>
        </div>
      )}

      {open && (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[520px] text-left">
            <thead>
              <tr className="border-b border-border/60">
                <th className={thClass}>Month</th>
                <th className={thClass}>Instalment</th>
                <th className={`${thClass} text-right`}>Principal</th>
                <th className={`${thClass} text-right`}>Interest</th>
                <th className={`${thClass} text-right`}>Total</th>
              </tr>
            </thead>
            <tbody>
              {plan.schedule.map((s) => (
                <tr key={s.month} className={rowClass}>
                  <td className={`${tdClass} font-data text-muted`}>{formatMonth(s.month)}</td>
                  <td className={`${tdClass} font-data text-muted`}>
                    {s.instalment_no
                      ? `${s.instalment_no}${plan.tenure_months ? ` of ${plan.tenure_months}` : ''}`
                      : '—'}
                  </td>
                  <td className={`${tdClass} text-right font-data text-muted`}>
                    {s.principal ? formatRupee(s.principal) : '—'}
                  </td>
                  <td className={`${tdClass} text-right font-data text-muted`}>
                    {s.interest ? formatRupee(s.interest) : '—'}
                  </td>
                  <td className={`${tdClass} text-right font-data text-text`}>
                    {formatRupee(s.amount)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

export default function Emi() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.emi()
      .then(setData)
      .catch(() => setError('EMI data could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const review = useCallback((planId, decision) => {
    api.emiReview(planId, decision).then(load).catch(load)
  }, [load])

  if (loading) return (<><PageHeader title="EMI" /><Loading /></>)
  if (error) return (<><PageHeader title="EMI" /><ErrorState message={error} onRetry={load} /></>)
  if (!data?.plans?.length && !data?.possible_plans?.length) {
    return (
      <>
        <PageHeader title="EMI" />
        <EmptyState
          title="No EMI plans detected"
          message="No transactions with EMI or instalment markers were found in the parsed statements."
        />
      </>
    )
  }

  const { summary, plans, possible_plans: possible, projected_monthly: projected } = data
  // KPIs derive from the plans actually shown, so the counts and the
  // paid-so-far total can never disagree with the list below.
  const activePlans = plans.filter((plan) => plan.status === 'active')
  const paidSoFar = sumRounded(plans.map((plan) => plan.total_paid))
  const monthlyOutflow = sumRounded(activePlans.map((plan) => plan.monthly_amount))
  const remainingEstimate = sumRounded(
    plans.map((plan) => plan.remaining_amount_estimate || 0))
  return (
    <>
      <PageHeader
        title="EMI"
        subtitle={`${plural(plans.length, 'plan')} · ${plural(activePlans.length, 'active plan')}`}
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard
          label="Monthly EMI outflow"
          value={formatRupee(monthlyOutflow)}
          sub="Across active plans, at the latest monthly debit"
          accent="accent"
        />
        <StatCard
          label="Remaining (estimate)"
          value={formatRupee(remainingEstimate)}
          sub="Where tenure could be inferred from descriptions"
        />
        <StatCard
          label="Paid so far"
          value={formatRupee(paidSoFar)}
          sub={
            summary.flagged_plans
              ? `${plural(summary.flagged_plans, 'plan')} flagged for possible double counting`
              : 'No double-count flags'
          }
          accent={summary.flagged_plans ? 'red' : 'text'}
        />
      </div>

      {projected.length > 0 && (
        <Card
          title="Projected monthly outflow"
          subtitle="Active plans with a known remaining count, at the latest monthly debit"
          className="mt-6"
        >
          <div className="flex flex-wrap gap-2">
            {projected.map((m) => (
              <div
                key={m.month}
                className="rounded-xl border border-border/70 bg-surface/50 px-3 py-2"
              >
                <div className="font-data text-xs text-faint">
                  {formatMonth(m.month)}
                </div>
                <div className="font-data text-sm font-medium text-text">
                  {formatRupee(m.amount)}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      <div className="mt-6 space-y-4">
        {plans.map((plan) => (
          <PlanCard key={plan.id} plan={plan} onReview={review} />
        ))}
      </div>

      <PossiblePlans plans={possible} onReview={review} />

      <p className="mt-6 font-data text-[11px] leading-relaxed text-faint">
        Rows printed under a statement EMI/loan section are confirmed
        instalments; main-table rows need an explicit signal (instalment
        counter, tenure, principal/interest split or loan reference), and a
        bare EMI badge beside a large purchase there is ignored. Older
        statements without section information fall back to description
        signals, badge-only rows appearing under Possible EMIs. Rent
        payments are never EMIs, whatever section they were printed
        in, unless the row carries explicit merchant-EMI or
        loan-account wording, and
        “Not an EMI” dismissals stay hidden across re-parses. Re-parse
        with --clear after upgrading so sections are tagged. Remaining
        figures are estimates; possible double counts are flagged for
        review and never excluded automatically.
      </p>
    </>
  )
}
