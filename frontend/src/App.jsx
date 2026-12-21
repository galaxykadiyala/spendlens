import { Routes, Route } from 'react-router-dom'
import NavBar from './components/NavBar'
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
  return (
    <div className="flex min-h-screen flex-col">
      <NavBar />
      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 animate-fade-up sm:px-6 sm:py-8">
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
      <footer className="border-t border-border/60 py-4">
        <p className="mx-auto max-w-7xl px-4 font-data text-[11px] text-faint sm:px-6">
          SpendLens · your statements, parsed and summarised locally.
        </p>
      </footer>
    </div>
  )
}
