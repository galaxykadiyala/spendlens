import { useEffect, useState } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { api, plural } from '../api'

const LINKS = [
  { to: '/', label: 'Overview', end: true },
  { to: '/categories', label: 'Categories' },
  { to: '/monthly', label: 'Monthly' },
  { to: '/cards', label: 'Cards' },
  { to: '/statements', label: 'Statements' },
  { to: '/merchants', label: 'Merchants' },
  { to: '/rewards', label: 'Rewards' },
  { to: '/emi', label: 'EMI' },
  { to: '/transactions', label: 'Transactions' },
  { to: '/budgets', label: 'Budgets' },
  { to: '/insights', label: 'Insights' },
  { to: '/review', label: 'Review Queue' },
  { to: '/rules', label: 'Rules' },
]

export default function NavBar() {
  const [reviewCount, setReviewCount] = useState(0)
  const location = useLocation()

  // Refresh the badge on mount and whenever the route changes (e.g. after
  // confirming items in the queue).
  useEffect(() => {
    let cancelled = false
    api
      .reviewQueue()
      .then((d) => {
        if (!cancelled) setReviewCount(d.total || 0)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [location.pathname])

  return (
    <header className="sticky top-0 z-20 border-b border-border/80 bg-bg/85 backdrop-blur-md">
      {/*
        Single row at every width: the link strip scrolls horizontally on
        narrow screens instead of wrapping (which used to double the header
        height by dropping "Review Queue" onto a second row).
      */}
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-3 px-4 sm:gap-5 sm:px-6">
        <NavLink
          to="/"
          aria-label="SpendLens home"
          className="flex shrink-0 items-center gap-2 rounded-lg"
        >
          <span
            aria-hidden="true"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-accent/30 bg-accent/10 text-base"
          >
            💳
          </span>
          <span className="hidden font-sora text-lg font-bold tracking-tight text-text min-[420px]:block">
            Spend<span className="text-accent">Lens</span>
          </span>
        </NavLink>

        <nav aria-label="Primary" className="no-scrollbar -mr-4 min-w-0 flex-1 overflow-x-auto sm:-mr-6">
          <ul className="flex w-max items-center gap-0.5 pr-4 sm:pr-6 lg:gap-1">
            {LINKS.map((l) => (
              <li key={l.to} className="shrink-0">
                <NavLink
                  to={l.to}
                  end={l.end}
                  aria-label={
                    l.to === '/review' && reviewCount > 0
                      ? `Review Queue, ${plural(reviewCount, 'transaction')} waiting`
                      : undefined
                  }
                  className={({ isActive }) =>
                    `relative inline-flex items-center whitespace-nowrap rounded-lg px-2.5 py-1.5 font-sora text-[13px] transition-colors xl:px-3 xl:text-sm ${
                      isActive
                        ? 'bg-accent/15 font-semibold text-accent'
                        : 'text-muted hover:bg-white/[0.05] hover:text-text'
                    }`
                  }
                >
                  {l.label}
                  {l.to === '/review' && reviewCount > 0 && (
                    <span
                      aria-hidden="true"
                      className="ml-1.5 inline-flex min-w-[18px] items-center justify-center rounded-full bg-red px-1.5 py-0.5 font-data text-[10px] font-medium leading-none text-[#1a0505]"
                    >
                      {reviewCount}
                    </span>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      </div>
    </header>
  )
}
