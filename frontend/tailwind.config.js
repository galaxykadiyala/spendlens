/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#090e1a',
        card: '#101827',
        surface: '#16202f',
        border: '#24334d',
        accent: '#fbbf24',
        green: '#34d399',
        red: '#f87171',
        text: '#f1f5f9',
        // Light enough for AA contrast on the card background (the old
        // #64748b sat around 3.5:1 and was hard to read at small sizes).
        muted: '#a3b3c9',
        faint: '#7e90ab',
      },
      fontFamily: {
        mono: ['"DM Mono"', 'ui-monospace', 'monospace'],
        sora: ['"Sora"', 'ui-sans-serif', 'system-ui', 'sans-serif'],
      },
      boxShadow: {
        card: '0 1px 2px rgba(0,0,0,0.45), 0 10px 28px -18px rgba(0,0,0,0.85)',
        lift: '0 2px 4px rgba(0,0,0,0.4), 0 16px 36px -16px rgba(0,0,0,0.9)',
      },
      keyframes: {
        'fade-up': {
          from: { opacity: '0', transform: 'translateY(6px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
      },
      animation: {
        'fade-up': 'fade-up 0.35s ease-out both',
      },
    },
  },
  plugins: [],
}
