#!/usr/bin/env node
/*
 * Theme-applies regression check (companion to check-theme-contrast.mjs).
 *
 * The contrast script proves the token VALUES are readable; this script
 * proves the tokens actually APPLY in each theme and cannot silently
 * regress to the failure mode where light backgrounds render with
 * dark-theme foregrounds (white headings/amounts on white cards):
 *
 *  1. index.html sets data-theme before first paint (saved choice, else OS).
 *  2. index.css defines light tokens under an explicit
 *     :root[data-theme='light'] selector (not only as a bare :root
 *     default) and dark tokens under :root[data-theme='dark'], with the
 *     dark block after the light block.
 *  3. Simulating the cascade for data-theme='light' resolves --c-text to
 *     a dark colour and --c-bg/--c-card/--c-input to light colours (and
 *     the inverse for dark) -- i.e. foreground/background can never be
 *     same-side in either theme.
 *  4. Every Tailwind colour in tailwind.config.js is a CSS-variable token
 *     (no hard-coded hex), so utilities re-theme with the variables. A
 *     hard-coded colour here is exactly how stale utilities produced
 *     white-on-white text.
 *  5. If frontend/dist exists, the built CSS carries the explicit light
 *     selector and token-based utilities, and contains none of the old
 *     hard-coded dark-theme colours.
 *
 *   node scripts/check-theme-applies.mjs
 */
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const read = (rel) => readFileSync(join(root, rel), 'utf8')

let failures = 0
const check = (ok, label) => {
  console.log(`  ${ok ? 'ok  ' : 'FAIL'} ${label}`)
  if (!ok) failures += 1
}

// 1. Pre-paint theme attribute.
const html = read('index.html')
check(
  /document\.documentElement\.dataset\.theme\s*=/.test(html) &&
    html.includes('spendlens-theme'),
  'index.html sets data-theme before first paint from the saved choice'
)

// 2/3. Explicit selectors + cascade simulation.
const css = read('src/index.css')
const lightAt = css.search(/:root\[data-theme='light'\]\s*\{/)
const darkAt = css.search(/:root\[data-theme='dark'\]\s*\{/)
check(lightAt !== -1, "index.css has an explicit :root[data-theme='light'] block")
check(darkAt !== -1, "index.css has a :root[data-theme='dark'] block")
check(lightAt !== -1 && darkAt > lightAt, 'dark block follows light block')

function tokensIn(block) {
  const tokens = {}
  for (const m of block.matchAll(/--c-([\w-]+):\s*(\d+)\s+(\d+)\s+(\d+)\s*;/g)) {
    tokens[m[1]] = [Number(m[2]), Number(m[3]), Number(m[4])]
  }
  return tokens
}
const lightBlock = css.match(/:root(?:\[data-theme='light'\])?\s*\{([^}]*)\}/)?.[1] || ''
const darkBlock = css.match(/:root\[data-theme='dark'\]\s*\{([^}]*)\}/)?.[1] || ''
// Cascade: light theme sees only the light block; dark sees light then dark.
const resolved = {
  light: tokensIn(lightBlock),
  dark: { ...tokensIn(lightBlock), ...tokensIn(darkBlock) },
}
const luminance = ([r, g, b]) => (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
for (const [theme, tokens] of Object.entries(resolved)) {
  const text = luminance(tokens.text)
  const bg = luminance(tokens.bg)
  const card = luminance(tokens.card)
  const input = luminance(tokens.input)
  if (theme === 'light') {
    check(text < 0.25 && bg > 0.85 && card > 0.9 && input > 0.9,
      `light cascade: dark text (${text.toFixed(2)}) on light bg/card/input (${bg.toFixed(2)}/${card.toFixed(2)}/${input.toFixed(2)})`)
  } else {
    check(text > 0.8 && bg < 0.2 && card < 0.25 && input < 0.2,
      `dark cascade: light text (${text.toFixed(2)}) on dark bg/card/input (${bg.toFixed(2)}/${card.toFixed(2)}/${input.toFixed(2)})`)
  }
}

// 4. Tailwind colours must all be variable tokens.
const config = read('tailwind.config.js')
const colorsBlock = config.match(/colors:\s*\{([^}]*)\}/)?.[1] || ''
const entries = [...colorsBlock.matchAll(/^\s*'?([\w-]+)'?:\s*(.+?),\s*$/gm)]
check(entries.length >= 10, `tailwind config defines ${entries.length} colours`)
for (const [, name, value] of entries) {
  check(
    /^token\('[\w-]+'\)$/.test(value.trim()),
    `tailwind colour "${name}" is a CSS-variable token (${value.trim()})`
  )
}
check(
  !/#[0-9a-fA-F]{3,8}\b/.test(colorsBlock),
  'no hard-coded hex colours in tailwind config'
)

// 5. Built output, when present, must carry the same guarantees.
const distAssets = join(root, 'dist', 'assets')
if (existsSync(distAssets)) {
  const cssFiles = readdirSync(distAssets).filter((f) => f.endsWith('.css'))
  const built = cssFiles.map((f) => readFileSync(join(distAssets, f), 'utf8')).join('\n')
  check(built.includes("[data-theme=light]"), 'built CSS contains the explicit light selector')
  check(
    /\.text-text\{[^}]*var\(--c-text\)/.test(built),
    'built .text-text utility resolves through var(--c-text)'
  )
  check(
    /\.bg-card\{[^}]*var\(--c-card\)/.test(built),
    'built .bg-card utility resolves through var(--c-card)'
  )
  for (const stale of ['#f1f5f9', '#101827', '#090e1a', '#fbbf24']) {
    check(!built.toLowerCase().includes(stale), `built CSS has no stale hard-coded colour ${stale}`)
  }
} else {
  console.log('  skip built-output checks (frontend/dist not present)')
}

// 6. Stale-utility immunity. A dev server started before a pull hot-reloads
// index.css (new token values) but keeps generating Tailwind utilities from
// the config it loaded at startup -- pairing light backgrounds with old
// hard-coded white text/orange accent. Token checks above cannot see that:
// they read source files, not the running server. The defence is plain-CSS
// overrides in index.css itself (which DOES hot-reload) with [data-theme]
// specificity, so critical colour utilities resolve through tokens even if
// the generated utility underneath is stale.
const critical = [
  ['text-text', 'color', '--c-text'],
  ['text-muted', 'color', '--c-muted'],
  ['text-faint', 'color', '--c-faint'],
  ['text-accent', 'color', '--c-accent'],
  ['bg-card', 'background-color', '--c-card'],
  ['bg-input', 'background-color', '--c-input'],
  ['bg-surface', 'background-color', '--c-surface'],
  ['bg-accent', 'background-color', '--c-accent'],
  ['border-border', 'border-color', '--c-border'],
]
const utilitiesAt = css.indexOf('@tailwind utilities')
for (const [cls, prop, tokenName] of critical) {
  const re = new RegExp(
    `\\[data-theme\\]\\s+\\.${cls}\\s*\\{[^}]*${prop}:\\s*rgb\\(var\\(${tokenName}\\)\\)`
  )
  const m = css.match(re)
  check(Boolean(m) && css.indexOf(m[0]) > utilitiesAt,
    `index.css override [data-theme] .${cls} { ${prop}: rgb(var(${tokenName})) } after @tailwind utilities`)
}
check(/\[data-theme\]\s+select\s*\{[^}]*color:\s*rgb\(var\(--c-text\)\)/.test(css),
  'index.css override themes select text through --c-text')
check(!/--c-accent:\s*(24[0-9]|25[0-5])\s+(1[0-9]{2})\s+\d+/.test(css),
  'accent token is not burnt orange in either theme')

if (failures) {
  console.error(`\n${failures} theme-applies check(s) failed`)
  process.exit(1)
}
console.log('\nTheme applies correctly in both modes.')
