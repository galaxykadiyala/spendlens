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

/** Chart chrome colours per theme (axis, grid, legend, tooltip surface). */
export function chartColors(theme) {
  return theme === 'dark'
    ? {
        axis: '#93a2b8',
        legend: '#aeb9ca',
        grid: 'rgba(147, 162, 184, 0.16)',
        cursor: 'rgba(158, 144, 255, 0.1)',
        accent: '#9e90ff',
        accent2: '#40c7de',
        spent: '#f5a524',
        saved: '#2fbf8f',
        donutStroke: '#1b202c',
      }
    : {
        axis: '#5f7087',
        legend: '#48586e',
        grid: 'rgba(95, 112, 135, 0.16)',
        cursor: 'rgba(99, 82, 232, 0.08)',
        accent: '#6352e8',
        accent2: '#0d94b0',
        spent: '#d97706',
        saved: '#087a5a',
        donutStroke: '#ffffff',
      }
}
