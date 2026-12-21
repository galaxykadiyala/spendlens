/** @type {import('tailwindcss').Config} */
// Colors are CSS-variable design tokens (see src/index.css) so every
// utility class re-themes instantly when [data-theme] flips.
const token = (name) => `rgb(var(--c-${name}) / <alpha-value>)`

export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        bg: token('bg'),
        card: token('card'),
        surface: token('surface'),
        'surface-2': token('surface-2'),
        input: token('input'),
        border: token('border'),
        accent: token('accent'),
        'accent-2': token('accent-2'),
        'accent-strong': token('accent-strong'),
        'on-accent': token('on-accent'),
        'on-red': token('on-red'),
        amber: token('amber'),
        scrim: token('scrim'),
        green: token('green'),
        red: token('red'),
        text: token('text'),
        muted: token('muted'),
        faint: token('faint'),
      },
      fontFamily: {
        // Humanist system stack - no webfont fetch, works fully offline.
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', 'sans-serif'],
        sora: ['Inter', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', 'sans-serif'],
        mono: ['ui-monospace', '"SF Mono"', 'SFMono-Regular', 'Menlo', 'Consolas', 'monospace'],
      },
      boxShadow: {
        card: 'var(--shadow-card)',
        lift: 'var(--shadow-lift)',
        glow: '0 8px 32px -8px rgb(var(--c-accent) / 0.45)',
      },
      keyframes: {
        'fade-up': {
          from: { opacity: '0', transform: 'translateY(8px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        shimmer: {
          from: { backgroundPosition: '200% 0' },
          to: { backgroundPosition: '-200% 0' },
        },
        'pop-in': {
          from: { opacity: '0', transform: 'translateY(10px) scale(0.98)' },
          to: { opacity: '1', transform: 'translateY(0) scale(1)' },
        },
      },
      animation: {
        'fade-up': 'fade-up 0.4s cubic-bezier(0.22, 1, 0.36, 1) both',
        shimmer: 'shimmer 1.6s linear infinite',
        'pop-in': 'pop-in 0.22s cubic-bezier(0.22, 1, 0.36, 1) both',
      },
    },
  },
  plugins: [],
}
