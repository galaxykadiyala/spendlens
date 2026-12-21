import axios from 'axios'

// Relative base — Vite proxies /api to the FastAPI backend in dev.
const client = axios.create({ baseURL: '/' })

export const api = {
  summary: () => client.get('/api/summary').then((r) => r.data),
  // Optional: older backends may not expose statements yet. Callers must
  // treat a failure here as "not available", not as a page error.
  statements: () => client.get('/api/statements').then((r) => r.data),
  statementsLatest: () => client.get('/api/statements/latest').then((r) => r.data),
  generateReport: (month) =>
    client.post('/api/reports/monthly', null, { params: { month } }).then((r) => r.data),
  reportUrl: (month) => `/api/reports/monthly?month=${encodeURIComponent(month)}`,
  transactions: (params) => client.get('/api/transactions', { params }).then((r) => r.data),
  categories: () => client.get('/api/categories').then((r) => r.data),
  monthly: () => client.get('/api/monthly').then((r) => r.data),
  merchants: () => client.get('/api/merchants').then((r) => r.data),
  cards: () => client.get('/api/cards').then((r) => r.data),
  emi: () => client.get('/api/emi').then((r) => r.data),
  emiReview: (planId, decision) =>
    client.post('/api/emi/review', { plan_id: planId, decision }).then((r) => r.data),
  createCard: (body) => client.post('/api/cards', body).then((r) => r.data),
  updateCard: (id, body) => client.put(`/api/cards/${id}`, body).then((r) => r.data),
  deleteCard: (id) => client.delete(`/api/cards/${id}`).then((r) => r.data),
  insights: () => client.get('/api/insights').then((r) => r.data),
  budgets: {
    list: (month) =>
      client.get('/api/budgets', { params: month ? { month } : {} }).then((r) => r.data),
    create: (body) => client.post('/api/budgets', body).then((r) => r.data),
    update: (id, body) => client.put(`/api/budgets/${id}`, body).then((r) => r.data),
    remove: (id) => client.delete(`/api/budgets/${id}`).then((r) => r.data),
  },
  recategorize: (body) => client.post('/api/recategorize', body).then((r) => r.data),
  reviewQueue: () => client.get('/api/review-queue').then((r) => r.data),
  bulkCategorize: (items) => client.post('/api/bulk-categorize', items).then((r) => r.data),
  rules: () => client.get('/api/rules').then((r) => r.data),
  rulePreview: (pattern) =>
    client.get('/api/rules/preview', { params: { pattern } }).then((r) => r.data),
  createRule: (body) => client.post('/api/rules', body).then((r) => r.data),
  updateRule: (body) => client.put('/api/rules', body).then((r) => r.data),
  deleteRule: (pattern) =>
    client.delete('/api/rules', { params: { pattern } }).then((r) => r.data),
  rewards: {
    summary: () => client.get('/api/rewards/summary').then((r) => r.data),
    rates: () => client.get('/api/rewards/rates').then((r) => r.data),
    optimize: () => client.get('/api/rewards/optimize').then((r) => r.data),
    matrix: () => client.get('/api/rewards/matrix').then((r) => r.data),
    missed: (months = 12) =>
      client.get('/api/rewards/missed', { params: { months } }).then((r) => r.data),
    playbook: () => client.get('/api/rewards/playbook').then((r) => r.data),
    whichCard: (amount, category) =>
      client
        .get('/api/rewards/which-card', { params: { amount, category: category || undefined } })
        .then((r) => r.data),
  },
  parse: () => client.post('/api/parse').then((r) => r.data),
  exportCsvUrl: () => '/api/export/csv',
  exportJsonUrl: () => '/api/export/json',
  exportStatementsCsvUrl: () => '/api/export/statements.csv',
}

// Shared category palette (stable colors across charts).
export const CATEGORY_COLORS = {
  Fuel: '#d97742',
  Groceries: '#12a150',
  'Food Delivery': '#e5484d',
  'Food & Dining': '#f06a8a',
  Medical: '#2f9fd8',
  Education: '#8b7cf0',
  Shopping: '#e563b8',
  'Health & Wellness': '#1db584',
  Transport: '#b98a2f',
  'Bills & Utilities': '#4a90e2',
  Subscriptions: '#a86fe0',
  'Personal Care': '#f08cae',
  'Household Help': '#c98a4b',
  Entertainment: '#17a8c4',
  Kids: '#4cb944',
  Insurance: '#6f7fe8',
  'Health Insurance': '#2f9fd8',
  EMI: '#b98a2f',
  'EMI Interest': '#e05d5d',
  Interest: '#e05d5d',
  Investments: '#14b8a6',
  Travel: '#1d9bd1',
  Rent: '#c95fd6',
  Jewellery: '#a98a3a',
  'Fees & Charges': '#e05d5d',
  Refunds: '#1db584',
  Cashback: '#4cb944',
  Payments: '#7c8aa0',
  Miscellaneous: '#8fa0b5',
  // Monthly chart roll-up bucket: fixed muted grey so legend, bars and
  // tooltip agree in both themes and it never reads as a real category.
  Other: '#94a3b8',
}

// Full category list (mirrors backend categorizer rules) for inline editing.
export const CATEGORIES = [
  'Fuel', 'Groceries', 'Food Delivery', 'Food & Dining', 'Medical', 'Education',
  'Shopping', 'Jewellery', 'Health & Wellness', 'Transport', 'Travel', 'Bills & Utilities',
  'Subscriptions', 'Personal Care', 'Household Help', 'Entertainment', 'Kids',
  'Health Insurance', 'Insurance', 'Investments', 'Rent', 'Fees & Charges', 'EMI',
  'EMI Interest', 'Interest', 'Refunds', 'Cashback',
  'Payments', 'Miscellaneous',
]

export const PALETTE = [
  '#6352e8', '#12a150', '#2f9fd8', '#e563b8', '#008091', '#17a8c4',
  '#4a90e2', '#a86fe0', '#1db584', '#f06a8a', '#6f7fe8', '#d97742',
]

export function colorFor(category, i = 0) {
  return CATEGORY_COLORS[category] || PALETTE[i % PALETTE.length]
}

/* ------------------------------------------------------------------ */
/* Shared formatting.                                                  */
/*                                                                     */
/* Rounding rule for the whole UI: every rupee figure is shown        */
/* rounded to the nearest rupee, and any headline total is the sum    */
/* of the already-rounded figures shown beneath it. That way a total  */
/* always reconciles exactly with the rows a reader can add up.       */
/* ------------------------------------------------------------------ */

/** Round to the nearest rupee (the unit every figure is displayed in). */
export function roundINR(n) {
  const num = Number(n)
  return Number.isFinite(num) ? Math.round(num) : 0
}

/** Sum of the rounded values — use for any total displayed above its rows. */
export function sumRounded(values) {
  return (values || []).reduce((acc, v) => acc + roundINR(v), 0)
}

/** Indian digit grouping, e.g. 1234567 -> "12,34,567". No currency sign. */
export function formatINR(n, withDecimals = false) {
  const num = Number(n)
  const safe = Number.isFinite(num) ? num : 0
  const value = withDecimals ? safe : roundINR(safe)
  return value.toLocaleString('en-IN', {
    maximumFractionDigits: withDecimals ? 2 : 0,
    minimumFractionDigits: withDecimals ? 2 : 0,
  })
}

/** "₹12,34,567" (sign before the symbol for negatives: "-₹500"). */
export function formatRupee(n, withDecimals = false) {
  const rounded = withDecimals ? Number(n) || 0 : roundINR(n)
  return rounded < 0
    ? `-₹${formatINR(Math.abs(rounded), withDecimals)}`
    : `₹${formatINR(rounded, withDecimals)}`
}

/** Compact axis labels: ₹950, ₹12k, ₹1.2L, ₹3.4Cr. */
export function formatCompactINR(n) {
  const num = Number(n) || 0
  const abs = Math.abs(num)
  const trim = (v) => String(Math.round(v * 10) / 10).replace(/\.0$/, '')
  if (abs >= 1e7) return `₹${trim(num / 1e7)}Cr`
  if (abs >= 1e5) return `₹${trim(num / 1e5)}L`
  if (abs >= 1e3) return `₹${trim(num / 1e3)}k`
  return `₹${formatINR(num)}`
}

/** Plain count with Indian grouping, e.g. points or transactions. */
export function formatCount(n) {
  return formatINR(n)
}

/** "1 card", "2 cards", "1 category", "3 categories", "1 statement month". */
export function plural(count, singular, pluralForm) {
  const n = Number(count) || 0
  const word =
    n === 1
      ? singular
      : pluralForm ||
        (/(s|x|z|ch|sh)$/i.test(singular)
          ? `${singular}es`
          : /[^aeiou]y$/i.test(singular)
            ? `${singular.slice(0, -1)}ies`
            : `${singular}s`)
  return `${formatCount(n)} ${word}`
}

/** Percentage with one decimal, trailing ".0" dropped: "12%", "12.5%". */
export function formatPct(n) {
  const num = Number(n)
  if (!Number.isFinite(num)) return '—'
  return `${String(Math.round(num * 10) / 10).replace(/\.0$/, '')}%`
}

// Display helpers. DISPLAY ONLY — never send the result back to the API.

/** "2024-04" -> "Apr 2024" */
export function formatMonth(yyyymm) {
  if (!yyyymm || typeof yyyymm !== 'string') return ''
  const [year, month] = yyyymm.split('-').map(Number)
  if (!year || !month) return yyyymm
  return new Date(year, month - 1).toLocaleString('en-IN', {
    month: 'short',
    year: 'numeric',
  })
}

/** "2024-04" -> "Apr ’24" (chart axes, where every month must fit). */
export function formatMonthShort(yyyymm) {
  if (!yyyymm || typeof yyyymm !== 'string') return ''
  const [year, month] = yyyymm.split('-').map(Number)
  if (!year || !month) return yyyymm
  const name = new Date(year, month - 1).toLocaleString('en-IN', { month: 'short' })
  return `${name} ’${String(year).slice(-2)}`
}

/** "2026-12-21" (or an ISO datetime) -> "21 Dec 2026". */
export function formatDate(value) {
  if (!value) return ''
  const m = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (!m) return String(value)
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

/** Whole days from today until a YYYY-MM-DD date (negative = past). */
export function daysUntil(value) {
  const m = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (!m) return null
  const target = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return Math.round((target - today) / 86400000)
}

/* Transaction types: amount is always positive; type carries direction.
   Net spend = debits - refunds - cashback - reversals. Fees/interest are
   net-cost only; payments are never spend. */
export const TXN_TYPES = [
  { key: 'debit', label: 'Purchase' },
  { key: 'refund', label: 'Refund' },
  { key: 'cashback', label: 'Cashback' },
  { key: 'reversal', label: 'Reversal' },
  { key: 'fee', label: 'Fee' },
  { key: 'interest', label: 'Interest' },
  { key: 'payment', label: 'Payment' },
  { key: 'unmatched_credit', label: 'Unmatched credit' },
  { key: 'duplicate_credit', label: 'Duplicate credit' },
]

export function txnType(t) {
  return t?.txn_type || (t?.is_credit ? 'unmatched_credit' : 'debit')
}

export function txnTypeLabel(t) {
  const found = TXN_TYPES.find((x) => x.key === txnType(t))
  return found ? found.label : 'Purchase'
}

/** Signed contribution to net spend (credits negative, fee/payment 0). */
export function signedAmount(t) {
  if (t && Number.isFinite(Number(t.signed_amount))) return Number(t.signed_amount)
  const amount = Math.abs(Number(t?.amount) || 0)
  const type = txnType(t)
  if (type === 'debit') return amount
  if (type === 'refund' || type === 'cashback' || type === 'reversal') return -amount
  return 0
}

/** Display amount with sign: credits show as -₹x, payments as ₹x (settled). */
export function formatSignedRupee(t) {
  const type = txnType(t)
  const amount = Math.abs(Number(t?.amount) || 0)
  if (type === 'refund' || type === 'cashback' || type === 'reversal') {
    return formatRupee(-amount)
  }
  return formatRupee(amount)
}
