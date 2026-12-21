import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { NAV_GROUPS } from './NavBar'
import { toggleTheme } from '../theme'
import Icon from './icons'

/**
 * Command palette (Ctrl/Cmd+K): fuzzy-jump to any view, or toggle the
 * theme. Opens also via the 'spendlens:palette' window event from nav.
 */
export default function CommandPalette() {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const inputRef = useRef(null)
  const navigate = useNavigate()

  const commands = useMemo(
    () => [
      ...NAV_GROUPS.flatMap((g) =>
        g.links.map((l) => ({
          id: l.to,
          label: l.label,
          hint: g.label,
          icon: l.icon,
          run: () => navigate(l.to),
        }))
      ),
      {
        id: 'theme',
        label: 'Toggle light / dark theme',
        hint: 'Appearance',
        icon: 'moon',
        run: () => toggleTheme(),
      },
    ],
    [navigate]
  )

  const results = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return commands
    return commands.filter(
      (c) => c.label.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q)
    )
  }, [commands, query])

  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen((v) => !v)
      }
    }
    const onEvent = () => setOpen(true)
    window.addEventListener('keydown', onKey)
    window.addEventListener('spendlens:palette', onEvent)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('spendlens:palette', onEvent)
    }
  }, [])

  useEffect(() => {
    if (open) {
      setQuery('')
      setIndex(0)
      requestAnimationFrame(() => inputRef.current?.focus())
    }
  }, [open])

  useEffect(() => setIndex(0), [query])

  if (!open) return null

  const choose = (cmd) => {
    setOpen(false)
    cmd.run()
  }

  const onInputKey = (e) => {
    if (e.key === 'Escape') setOpen(false)
    else if (e.key === 'ArrowDown') {
      e.preventDefault()
      setIndex((i) => Math.min(i + 1, results.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setIndex((i) => Math.max(i - 1, 0))
    } else if (e.key === 'Enter' && results[index]) {
      choose(results[index])
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-[12vh]"
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
    >
      <button
        type="button"
        aria-label="Close command palette"
        onClick={() => setOpen(false)}
        className="absolute inset-0 bg-black/45 backdrop-blur-sm"
      />
      <div className="glass animate-pop-in relative w-full max-w-lg overflow-hidden rounded-2xl border border-border/80 shadow-lift">
        <div className="flex items-center gap-3 border-b border-border/70 px-4">
          <Icon name="search" className="h-5 w-5 shrink-0 text-faint" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onInputKey}
            placeholder="Jump to a view…"
            aria-label="Search views"
            className="w-full bg-transparent py-3.5 text-base text-text outline-none placeholder:text-faint"
          />
          <kbd className="rounded-md border border-border bg-card px-1.5 py-0.5 font-mono text-[10px] text-faint">
            esc
          </kbd>
        </div>
        <ul className="max-h-[50vh] overflow-y-auto p-2" role="listbox" aria-label="Commands">
          {results.map((c, i) => (
            <li key={c.id}>
              <button
                type="button"
                role="option"
                aria-selected={i === index}
                onMouseEnter={() => setIndex(i)}
                onClick={() => choose(c)}
                className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm transition-colors ${
                  i === index ? 'bg-accent/12 font-medium text-accent' : 'text-muted'
                }`}
              >
                <Icon name={c.icon} className="h-5 w-5 shrink-0" />
                <span className="flex-1">{c.label}</span>
                <span className="text-xs text-faint">{c.hint}</span>
              </button>
            </li>
          ))}
          {results.length === 0 && (
            <li className="px-3 py-6 text-center text-sm text-faint">
              No matching view.
            </li>
          )}
        </ul>
      </div>
    </div>
  )
}
