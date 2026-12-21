import { useEffect, useState } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { api, plural } from '../api'
import { toggleTheme, useTheme } from '../theme'
import Icon from './icons'

export const NAV_GROUPS = [
  {
    label: 'Spend',
    links: [
      { to: '/', label: 'Overview', icon: 'overview', end: true },
      { to: '/monthly', label: 'Monthly', icon: 'monthly' },
      { to: '/categories', label: 'Categories', icon: 'categories' },
      { to: '/cards', label: 'Cards', icon: 'cards' },
      { to: '/merchants', label: 'Merchants', icon: 'merchants' },
      { to: '/transactions', label: 'Transactions', icon: 'transactions' },
    ],
  },
  {
    label: 'Plan',
    links: [
      { to: '/statements', label: 'Statements', icon: 'statements' },
      { to: '/emi', label: 'EMI', icon: 'emi' },
      { to: '/budgets', label: 'Budgets', icon: 'budgets' },
      { to: '/rewards', label: 'Rewards', icon: 'rewards' },
      { to: '/insights', label: 'Insights', icon: 'insights' },
    ],
  },
  {
    label: 'Tidy',
    links: [
      { to: '/review', label: 'Review Queue', icon: 'review' },
      { to: '/rules', label: 'Rules', icon: 'rules' },
    ],
  },
]

const BOTTOM_LINKS = [
  { to: '/', label: 'Overview', icon: 'overview', end: true },
  { to: '/monthly', label: 'Monthly', icon: 'monthly' },
  { to: '/cards', label: 'Cards', icon: 'cards' },
  { to: '/transactions', label: 'Activity', icon: 'transactions' },
  { to: '/review', label: 'Review', icon: 'review' },
]

function Logo({ compact = false }) {
  return (
    <NavLink to="/" aria-label="SpendLens home" className="flex items-center gap-2.5 rounded-xl">
      <span
        aria-hidden="true"
        className="bg-gradient-accent flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-on-accent shadow-glow"
      >
        <Icon name="lens" className="h-5 w-5" />
      </span>
      {!compact && (
        <span className="text-lg font-bold tracking-tight text-text">
          Spend<span className="text-gradient">Lens</span>
        </span>
      )}
    </NavLink>
  )
}

function ThemeToggle({ compact = false }) {
  const theme = useTheme()
  const dark = theme === 'dark'
  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}
      title={dark ? 'Light theme' : 'Dark theme'}
      className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm text-muted transition-colors hover:bg-surface hover:text-text ${
        compact ? 'justify-center px-2' : 'w-full'
      }`}
    >
      <Icon name={dark ? 'sun' : 'moon'} className="h-5 w-5 shrink-0" />
      {!compact && <span>{dark ? 'Light theme' : 'Dark theme'}</span>}
    </button>
  )
}

function SearchButton({ compact = false }) {
  return (
    <button
      type="button"
      onClick={() => window.dispatchEvent(new CustomEvent('spendlens:palette'))}
      aria-label="Search and jump to a view (Ctrl K)"
      className={`flex items-center gap-2.5 rounded-xl border border-border/70 bg-surface/50 px-3 py-2 text-sm text-faint transition-colors hover:border-accent/50 hover:text-text ${
        compact ? 'justify-center px-2' : 'w-full'
      }`}
    >
      <Icon name="search" className="h-5 w-5 shrink-0" />
      {!compact && (
        <>
          <span className="flex-1 text-left">Search…</span>
          <kbd>⌃K</kbd>
        </>
      )}
    </button>
  )
}

function NavList({ reviewCount, compact = false, onNavigate }) {
  return (
    <nav aria-label="Primary" className="flex-1 space-y-6 overflow-y-auto px-3 py-4">
      {NAV_GROUPS.map((group) => (
        <div key={group.label}>
          {!compact && (
            <p className="px-3 pb-1.5 text-xs font-semibold uppercase tracking-wide text-muted">{group.label}</p>
          )}
          <ul className="space-y-0.5">
            {group.links.map((l) => (
              <li key={l.to}>
                <NavLink
                  to={l.to}
                  end={l.end}
                  onClick={onNavigate}
                  title={compact ? l.label : undefined}
                  aria-label={
                    l.to === '/review' && reviewCount > 0
                      ? `Review Queue, ${plural(reviewCount, 'transaction')} waiting`
                      : compact
                        ? l.label
                        : undefined
                  }
                  className={({ isActive }) =>
                    `group relative flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition-all duration-200 ${
                      compact ? 'justify-center px-2' : ''
                    } ${
                      isActive
                        ? 'bg-accent/12 font-semibold text-accent shadow-sm'
                        : 'font-medium text-text/75 hover:translate-x-0.5 hover:bg-surface hover:text-text'
                    }`
                  }
                >
                  {({ isActive }) => (
                    <>
                      {isActive && (
                        <span
                          aria-hidden="true"
                          className="bg-gradient-accent absolute left-0 top-1/2 h-5 w-1 -translate-y-1/2 rounded-full"
                        />
                      )}
                      <Icon name={l.icon} className="h-5 w-5 shrink-0" />
                      {!compact && <span className="flex-1">{l.label}</span>}
                      {l.to === '/review' && reviewCount > 0 && (
                        <span
                          aria-hidden="true"
                          className={`inline-flex min-w-[20px] items-center justify-center rounded-full bg-red/12 px-1.5 py-0.5 text-[11px] font-semibold leading-none text-red ring-1 ring-inset ring-red/25 ${
                            compact ? 'absolute -right-0.5 -top-0.5' : ''
                          }`}
                        >
                          {reviewCount}
                        </span>
                      )}
                    </>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  )
}

export default function NavBar({ collapsed, onToggleCollapse }) {
  const [reviewCount, setReviewCount] = useState(0)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const location = useLocation()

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

  useEffect(() => setDrawerOpen(false), [location.pathname])

  return (
    <>
      {/* Desktop sidebar */}
      <aside
        className={`glass fixed inset-y-0 left-0 z-30 hidden flex-col border-r border-border/70 transition-[width] duration-300 lg:flex ${
          collapsed ? 'w-[76px]' : 'w-60'
        }`}
      >
        <div className={`flex items-center px-4 pb-2 pt-5 ${collapsed ? 'justify-center px-2' : ''}`}>
          <Logo compact={collapsed} />
        </div>
        <div className="px-3 pt-2">
          <SearchButton compact={collapsed} />
        </div>
        <NavList reviewCount={reviewCount} compact={collapsed} />
        <div className="space-y-1 border-t border-border/60 px-3 py-3">
          {!collapsed && (
            <div className="mb-2 flex items-center gap-2.5 rounded-2xl border border-border/60 bg-card/70 px-3 py-2.5">
              <span
                aria-hidden="true"
                className="bg-gradient-accent flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[13px] font-bold"
              >
                S
              </span>
              <span className="min-w-0">
                <span className="block truncate text-[13px] font-semibold leading-tight text-text">
                  Personal workspace
                </span>
                <span className="block text-[11.5px] leading-tight text-faint">
                  Local data only
                </span>
              </span>
            </div>
          )}
          <ThemeToggle compact={collapsed} />
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm text-muted transition-colors hover:bg-surface hover:text-text ${
              collapsed ? 'w-full justify-center px-2' : 'w-full'
            }`}
          >
            <Icon name={collapsed ? 'expand' : 'collapse'} className="h-5 w-5 shrink-0" />
            {!collapsed && <span>Collapse</span>}
          </button>
        </div>
      </aside>

      {/* Mobile top bar */}
      <header className="glass sticky top-0 z-30 flex h-14 items-center gap-2 border-b border-border/70 px-4 lg:hidden">
        <button
          type="button"
          onClick={() => setDrawerOpen(true)}
          aria-label="Open navigation"
          className="rounded-xl p-2 text-muted transition-colors hover:bg-surface hover:text-text"
        >
          <Icon name="menu" className="h-5 w-5" />
        </button>
        <Logo />
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={() => window.dispatchEvent(new CustomEvent('spendlens:palette'))}
            aria-label="Search and jump to a view"
            className="rounded-xl p-2 text-muted transition-colors hover:bg-surface hover:text-text"
          >
            <Icon name="search" className="h-5 w-5" />
          </button>
          <ThemeToggle compact />
        </div>
      </header>

      {/* Mobile drawer */}
      {drawerOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <button
            type="button"
            aria-label="Close navigation"
            onClick={() => setDrawerOpen(false)}
            className="absolute inset-0 bg-scrim/50 backdrop-blur-sm"
          />
          <div className="glass animate-pop-in absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col border-r border-border/70">
            <div className="flex items-center justify-between px-4 pb-2 pt-5">
              <Logo />
              <button
                type="button"
                onClick={() => setDrawerOpen(false)}
                aria-label="Close navigation"
                className="rounded-xl p-2 text-muted transition-colors hover:bg-surface hover:text-text"
              >
                <Icon name="close" className="h-5 w-5" />
              </button>
            </div>
            <NavList reviewCount={reviewCount} onNavigate={() => setDrawerOpen(false)} />
            <div className="border-t border-border/60 px-3 py-3">
              <ThemeToggle />
            </div>
          </div>
        </div>
      )}

      {/* Mobile bottom bar */}
      <nav
        aria-label="Primary"
        className="glass fixed inset-x-0 bottom-0 z-30 border-t border-border/70 pb-[env(safe-area-inset-bottom)] lg:hidden"
      >
        <ul className="grid grid-cols-5">
          {BOTTOM_LINKS.map((l) => (
            <li key={l.to}>
              <NavLink
                to={l.to}
                end={l.end}
                aria-label={
                  l.to === '/review' && reviewCount > 0
                    ? `Review Queue, ${plural(reviewCount, 'transaction')} waiting`
                    : l.label
                }
                className={({ isActive }) =>
                  `relative flex flex-col items-center gap-0.5 py-2 text-[11px] transition-colors ${
                    isActive ? 'font-semibold text-accent' : 'text-faint hover:text-text'
                  }`
                }
              >
                <Icon name={l.icon} className="h-5 w-5" />
                {l.label}
                {l.to === '/review' && reviewCount > 0 && (
                  <span
                    aria-hidden="true"
                    className="absolute right-[calc(50%-18px)] top-1 inline-flex min-w-[18px] items-center justify-center rounded-full bg-red/12 px-1 py-0.5 text-[10px] font-semibold leading-none text-red ring-1 ring-inset ring-red/25"
                  >
                    {reviewCount}
                  </span>
                )}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
    </>
  )
}
