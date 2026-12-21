import { useEffect, useState } from 'react'

const KEY = 'spendlens-theme'

export function currentTheme() {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'
}

/** Flip the theme with a smooth cross-fade, and remember the choice. */
export function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark'
  const root = document.documentElement
  const apply = () => {
    root.classList.add('theme-animating')
    root.dataset.theme = next
    try {
      localStorage.setItem(KEY, next)
    } catch {
      /* private mode: theme just will not persist */
    }
    window.setTimeout(() => root.classList.remove('theme-animating'), 400)
  }
  if (document.startViewTransition) {
    document.startViewTransition(apply)
  } else {
    apply()
  }
  return next
}

/** Re-render when the theme flips (for SVG chart colours, which cannot
 *  use CSS variables in presentation attributes). */
export function useTheme() {
  const [theme, setTheme] = useState(currentTheme)
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(currentTheme()))
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    })
    return () => observer.disconnect()
  }, [])
  return theme
}

/** Read a `--c-*` design token as an rgb()/rgba() string. Chart chrome
 *  colours come from the same CSS variables as the rest of the UI, so
 *  there is exactly one palette definition (src/index.css). */
function tokenColor(name, alpha) {
  try {
    const raw = getComputedStyle(document.documentElement)
      .getPropertyValue(`--c-${name}`)
      .trim()
    if (raw) {
      const [r, g, b] = raw.split(/\s+/)
      return alpha == null ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${alpha})`
    }
  } catch {
    /* non-DOM environment: fall through to the neutral default */
  }
  return alpha == null ? 'rgb(120, 130, 150)' : `rgba(120, 130, 150, ${alpha})`
}

/** Chart chrome colours for the active theme, derived from tokens. */
export function chartColors() {
  return {
    axis: tokenColor('faint'),
    legend: tokenColor('muted'),
    grid: tokenColor('faint', 0.16),
    cursor: tokenColor('accent', 0.09),
    accent: tokenColor('accent'),
    accent2: tokenColor('accent-2'),
    spent: tokenColor('accent-strong'),
    saved: tokenColor('green'),
    onSpent: tokenColor('on-accent'),
    onSaved: tokenColor('on-green'),
    donutStroke: tokenColor('card'),
  }
}
