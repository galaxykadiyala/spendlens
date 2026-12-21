#!/usr/bin/env node
/*
 * Theme token contrast check.
 *
 * Parses the --c-* design tokens from src/index.css (light :root and
 * dark [data-theme='dark']) and verifies WCAG AA contrast (>= 4.5:1)
 * for every foreground/background pair the UI actually uses: headings,
 * body/muted/faint text, amounts, links, inputs, buttons, kbd, badges.
 * Exits non-zero if any pair fails, so it can gate CI.
 *
 *   node scripts/check-theme-contrast.mjs
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'index.css'), 'utf8')

function tokensFor(selectorPattern) {
  const block = css.match(selectorPattern)?.[1] || ''
  const tokens = {}
  for (const m of block.matchAll(/--c-([\w-]+):\s*(\d+)\s+(\d+)\s+(\d+)\s*;/g)) {
    tokens[m[1]] = [Number(m[2]), Number(m[3]), Number(m[4])]
  }
  return tokens
}

const themes = {
  light: tokensFor(/:root(?:,\s*:root\[data-theme='light'\])?\s*\{([^}]*)\}/),
  dark: tokensFor(/:root\[data-theme='dark'\]\s*\{([^}]*)\}/),
}

function luminance([r, g, b]) {
  const f = (v) => {
    const c = v / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
}

function ratio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

// [foreground, background, what it renders]
const PAIRS = [
  ['text', 'bg', 'headings / amounts on page'],
  ['text', 'card', 'headings / amounts on cards'],
  ['text', 'surface', 'text on surface chips'],
  ['text', 'input', 'input text'],
  ['muted', 'bg', 'secondary text on page'],
  ['muted', 'card', 'secondary text on cards'],
  ['muted', 'surface', 'kbd / button text'],
  ['faint', 'bg', 'labels on page'],
  ['faint', 'card', 'labels / placeholders on cards'],
  ['faint', 'input', 'input placeholders'],
  ['accent', 'bg', 'links / active nav on page'],
  ['accent', 'card', 'links / KPI accents on cards'],
  ['accent-2', 'card', 'secondary accent on cards'],
  ['on-accent', 'accent-strong', 'primary button / logo text'],
  ['on-accent', 'gradient-end', 'gradient button end'],
  ['green', 'card', 'positive amounts'],
  ['on-green', 'green', 'income bar saved label'],
  ['red', 'card', 'negative amounts / alerts'],
  ['on-red', 'red', 'review badge text'],
  ['amber', 'card', 'warnings'],
]

let failures = 0
for (const [theme, tokens] of Object.entries(themes)) {
  console.log(`\n${theme} theme`)
  for (const [fg, bg, what] of PAIRS) {
    if (!tokens[fg] || !tokens[bg]) {
      console.log(`  MISSING token ${!tokens[fg] ? fg : bg} (${what})`)
      failures += 1
      continue
    }
    const r = ratio(tokens[fg], tokens[bg])
    const ok = r >= 4.5
    if (!ok) failures += 1
    console.log(`  ${ok ? 'ok  ' : 'FAIL'} ${fg} on ${bg}: ${r.toFixed(2)}:1 — ${what}`)
  }
}

if (failures) {
  console.error(`\n${failures} contrast pair(s) below WCAG AA 4.5:1`)
  process.exit(1)
}
console.log('\nAll token pairs pass WCAG AA (>= 4.5:1).')
