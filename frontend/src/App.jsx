import { useEffect, useState } from 'react'
import { Routes, Route, useLocation } from 'react-router-dom'
import NavBar from './components/NavBar'
import CommandPalette from './components/CommandPalette'
import Overview from './pages/Overview'
import Categories from './pages/Categories'
import Monthly from './pages/Monthly'
import Cards from './pages/Cards'
import Merchants from './pages/Merchants'
import Transactions from './pages/Transactions'
import Insights from './pages/Insights'
import Review from './pages/Review'
import Rules from './pages/Rules'
import Rewards from './pages/Rewards'
import Emi from './pages/Emi'
import Statements from './pages/Statements'
import Budgets from './pages/Budgets'

export default function App() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem('spendlens-sidebar') === 'collapsed'
    } catch {
      return false
    }
  })
  const location = useLocation()

  useEffect(() => {
    try {
      localStorage.setItem('spendlens-sidebar', collapsed ? 'collapsed' : 'expanded')
    } catch {
      /* ignore */
    }
  }, [collapsed])

  return (
    <div className="min-h-screen">
      <NavBar collapsed={collapsed} onToggleCollapse={() => setCollapsed((v) => !v)} />
      <CommandPalette />
      <div
        className={`flex min-h-screen flex-col transition-[padding] duration-300 ${
          collapsed ? 'lg:pl-[76px]' : 'lg:pl-60'
        }`}
      >
        {/* key on pathname replays the enter animation per view */}
        <main
          key={location.pathname}
          className="animate-fade-up mx-auto w-full max-w-6xl flex-1 px-4 pb-24 pt-6 sm:px-6 sm:pt-8 lg:pb-10"
        >
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/categories" element={<Categories />} />
            <Route path="/monthly" element={<Monthly />} />
            <Route path="/cards" element={<Cards />} />
            <Route path="/merchants" element={<Merchants />} />
            <Route path="/rewards" element={<Rewards />} />
            <Route path="/emi" element={<Emi />} />
            <Route path="/transactions" element={<Transactions />} />
            <Route path="/insights" element={<Insights />} />
            <Route path="/review" element={<Review />} />
            <Route path="/rules" element={<Rules />} />
            <Route path="/statements" element={<Statements />} />
            <Route path="/budgets" element={<Budgets />} />
          </Routes>
        </main>
        <footer className="hidden border-t border-border/60 py-4 lg:block">
          <p className="mx-auto max-w-6xl px-6 text-xs text-faint">
            SpendLens · your statements, parsed and summarised locally. Press{' '}
            <kbd className="rounded border border-border bg-card px-1 font-mono text-[10px]">Ctrl K</kbd>{' '}
            to jump anywhere.
          </p>
        </footer>
      </div>
    </div>
  )
}
