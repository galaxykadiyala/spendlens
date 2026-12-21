import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, CATEGORIES, plural } from '../api'
import {
  Card, PageHeader, Loading, ErrorState, inputClass, btnClass, thClass, tdClass, rowClass,
} from '../components/Common'

/** Categorization rules editor: user rules (editable, win over built-ins)
 *  plus a read-only view of the built-in keyword rules. */
export default function Rules() {
  const [userRules, setUserRules] = useState([])
  const [builtinRules, setBuiltinRules] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  // Add-rule form.
  const [newPattern, setNewPattern] = useState('')
  const [newCategory, setNewCategory] = useState('')
  const [preview, setPreview] = useState(null)
  const [applyRetro, setApplyRetro] = useState(true)
  // Inline edit: original pattern -> {pattern, category}.
  const [editing, setEditing] = useState(null)
  const [builtinQuery, setBuiltinQuery] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api.rules()
      .then((d) => {
        setUserRules(d.user_rules || [])
        setBuiltinRules(d.builtin_rules || [])
      })
      .catch(() => setError('Rules could not be fetched. Check that the backend is running, then try again.'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  // Live preview of how many existing transactions the new pattern touches.
  useEffect(() => {
    const pattern = newPattern.trim()
    if (pattern.length < 2) {
      setPreview(null)
      return undefined
    }
    let cancelled = false
    const timer = setTimeout(() => {
      api.rulePreview(pattern)
        .then((d) => { if (!cancelled) setPreview(d.match_count) })
        .catch(() => { if (!cancelled) setPreview(null) })
    }, 300)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [newPattern])

  const report = (verb, pattern, category, retro) => {
    setNotice(
      `${verb} rule “${pattern}” → ${category}` +
      (retro ? ` · retroactively re-tagged ${plural(retro, 'transaction')}` : ''),
    )
  }

  const addRule = async () => {
    if (newPattern.trim().length < 2 || !newCategory) return
    try {
      const res = await api.createRule({
        pattern: newPattern.trim(), category: newCategory,
        apply_retroactively: applyRetro,
      })
      report('Saved', res.pattern, res.category, res.retroactive_updated)
      setNewPattern('')
      setNewCategory('')
      setPreview(null)
      load()
    } catch (e) {
      setError(e?.response?.data?.detail || 'Could not save that rule.')
    }
  }

  const saveEdit = async () => {
    if (!editing) return
    try {
      const res = await api.updateRule({
        pattern: editing.original,
        new_pattern: editing.pattern.trim(),
        category: editing.category,
        apply_retroactively: true,
      })
      report('Updated', res.pattern, res.category, res.retroactive_updated)
      setEditing(null)
      load()
    } catch (e) {
      setError(e?.response?.data?.detail || 'Could not update that rule.')
    }
  }

  const removeRule = async (rule) => {
    if (!window.confirm(
      `Delete rule “${rule.pattern}” → ${rule.category}? Already-categorized transactions keep their category.`,
    )) return
    try {
      await api.deleteRule(rule.pattern)
      setNotice(`Deleted rule “${rule.pattern}”.`)
      load()
    } catch (e) {
      setError(e?.response?.data?.detail || 'Could not delete that rule.')
    }
  }

  const visibleBuiltins = useMemo(() => {
    const q = builtinQuery.trim().toLowerCase()
    if (!q) return builtinRules
    return builtinRules
      .map((r) => ({
        category: r.category,
        keywords: r.keywords.filter(
          (k) => k.includes(q) || r.category.toLowerCase().includes(q)),
      }))
      .filter((r) => r.keywords.length)
  }, [builtinRules, builtinQuery])

  if (loading) return (<><PageHeader title="Categorization Rules" /><Loading /></>)
  if (error && !userRules.length && !builtinRules.length) {
    return (<><PageHeader title="Categorization Rules" /><ErrorState message={error} onRetry={load} /></>)
  }

  return (
    <>
      <PageHeader
        title="Categorization Rules"
        subtitle="Your rules are checked first and always win over the built-in keyword rules"
      />

      {error && <p role="alert" className="mb-4 font-data text-sm text-red">{error}</p>}
      {notice && (
        <p role="status" className="mb-4 rounded-xl border border-green/40 bg-green/[0.07] px-4 py-3 font-data text-sm text-green">
          {notice}
        </p>
      )}

      <Card title="Add a rule" subtitle="A pattern is matched case-insensitively inside the transaction description">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 font-data text-xs text-muted">
            Pattern
            <input
              type="text"
              placeholder="e.g. example eats"
              value={newPattern}
              onChange={(e) => setNewPattern(e.target.value)}
              className={`${inputClass} w-56`}
            />
          </label>
          <label className="flex flex-col gap-1 font-data text-xs text-muted">
            Category
            <select
              value={newCategory}
              onChange={(e) => setNewCategory(e.target.value)}
              className={`${inputClass} min-w-44 font-sora`}
            >
              <option value="">-- Select --</option>
              {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2 pb-2 font-data text-xs text-muted">
            <input
              type="checkbox"
              checked={applyRetro}
              onChange={(e) => setApplyRetro(e.target.checked)}
              className="h-4 w-4 accent-current"
            />
            Apply to existing transactions
          </label>
          <button
            type="button"
            onClick={addRule}
            disabled={newPattern.trim().length < 2 || !newCategory}
            className="rounded-lg border border-accent/50 bg-accent/15 px-5 py-2 font-sora text-sm font-semibold text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Add rule
          </button>
        </div>
        {preview != null && (
          <p className="mt-3 font-data text-xs text-muted">
            This pattern currently matches {plural(preview, 'transaction')}
            {applyRetro && preview > 0 ? ' — they will be re-tagged.' : '.'}
          </p>
        )}
      </Card>

      <Card title="Your rules" subtitle={plural(userRules.length, 'rule')} className="mt-6">
        {userRules.length === 0 ? (
          <p className="font-data text-sm text-muted">
            No rules yet. Confirming a category in the Review Queue learns one
            automatically (unless you opt out), or add one above.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] border-collapse">
              <caption className="sr-only">Your categorization rules</caption>
              <thead>
                <tr className="border-b border-border">
                  <th scope="col" className={`${thClass} text-left`}>Pattern</th>
                  <th scope="col" className={`${thClass} text-left`}>Category</th>
                  <th scope="col" className={`${thClass} text-right`}>Matches</th>
                  <th scope="col" className={`${thClass} text-right`}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {userRules.map((rule) => {
                  const isEditing = editing?.original === rule.pattern
                  return (
                    <tr key={rule.pattern} className={rowClass}>
                      <td className={`${tdClass} font-data text-text`}>
                        {isEditing ? (
                          <input
                            type="text"
                            aria-label="Rule pattern"
                            value={editing.pattern}
                            onChange={(e) => setEditing({ ...editing, pattern: e.target.value })}
                            className={`${inputClass} w-52`}
                          />
                        ) : rule.pattern}
                      </td>
                      <td className={`${tdClass} font-sora text-text`}>
                        {isEditing ? (
                          <select
                            aria-label="Rule category"
                            value={editing.category}
                            onChange={(e) => setEditing({ ...editing, category: e.target.value })}
                            className={`${inputClass} min-w-40 font-sora`}
                          >
                            {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
                          </select>
                        ) : rule.category}
                      </td>
                      <td className={`${tdClass} text-right font-data text-muted`}>
                        {plural(rule.match_count, 'transaction')}
                      </td>
                      <td className={`${tdClass} text-right`}>
                        {isEditing ? (
                          <span className="inline-flex gap-2">
                            <button type="button" onClick={saveEdit} className={`${btnClass} px-3 py-1`}>
                              Save
                            </button>
                            <button type="button" onClick={() => setEditing(null)} className={`${btnClass} px-3 py-1`}>
                              Cancel
                            </button>
                          </span>
                        ) : (
                          <span className="inline-flex gap-2">
                            <button
                              type="button"
                              onClick={() => setEditing({
                                original: rule.pattern, pattern: rule.pattern,
                                category: rule.category,
                              })}
                              className={`${btnClass} px-3 py-1`}
                            >
                              Edit
                            </button>
                            <button type="button" onClick={() => removeRule(rule)} className={`${btnClass} px-3 py-1 hover:text-red`}>
                              Delete
                            </button>
                          </span>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card
        title="Built-in rules"
        subtitle="Read-only keyword rules shipped with SpendLens; your rules above take precedence"
        className="mt-6"
      >
        <input
          type="search"
          placeholder="Search keywords or categories…"
          value={builtinQuery}
          onChange={(e) => setBuiltinQuery(e.target.value)}
          aria-label="Search built-in rules"
          className={`${inputClass} mb-4 w-full max-w-sm`}
        />
        {visibleBuiltins.length === 0 ? (
          <p className="font-data text-sm text-muted">No built-in rule matches that search.</p>
        ) : (
          <div className="grid grid-cols-1 gap-4">
            {visibleBuiltins.map((rule) => (
              <div key={rule.category}>
                <h3 className="font-sora text-sm font-semibold text-text">
                  {rule.category}
                  <span className="ml-2 font-data text-xs font-normal text-faint">
                    {plural(rule.keywords.length, 'keyword')}
                  </span>
                </h3>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {rule.keywords.map((k) => (
                    <span
                      key={k}
                      className="rounded-full border border-border/80 bg-white/[0.03] px-2 py-0.5 font-data text-[11px] text-muted"
                    >
                      {k}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </>
  )
}
