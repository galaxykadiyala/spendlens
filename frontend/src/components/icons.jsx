/* Inline SVG icon set (stroke style, currentColor) — no emoji, no deps. */

const PATHS = {
  overview: 'M4 13h6V4H4v9Zm0 7h6v-5H4v5Zm10 0h6v-9h-6v9Zm0-16v5h6V4h-6Z',
  monthly: 'M5 20V10m7 10V4m7 16v-7',
  categories: 'M12 3a9 9 0 1 0 9 9h-9V3Zm2-1a9 9 0 0 1 8 8h-8V2Z',
  cards: 'M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 3h18',
  merchants: 'M4 7l1.5-3h13L20 7M4 7v13h16V7M4 7h16M9 20v-6h6v6',
  transactions: 'M7 4v13m0 0-3-3m3 3 3-3M17 20V7m0 0 3 3m-3-3-3 3',
  statements: 'M7 3h7l4 4v14H7V3Zm7 0v4h4M10 12h5m-5 4h5',
  emi: 'M4 18c4-1 5-9 8-9s4 6 8 5M4 21h16',
  budgets: 'M12 12h.01M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 4a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z',
  rewards: 'M12 3l2.7 5.6 6.1.8-4.5 4.2 1.1 6-5.4-3-5.4 3 1.1-6L3.2 9.4l6.1-.8L12 3Z',
  insights: 'M9 18h6m-5 3h4M12 3a6 6 0 0 1 4 10.5c-.6.5-1 1.2-1 2.5h-6c0-1.3-.4-2-1-2.5A6 6 0 0 1 12 3Z',
  review: 'M5 12l4 4L19 6',
  rules: 'M5 6h9m4 0h1M5 12h3m4 0h7M5 18h11m4 0h0M16 4v4M10 10v4M18 16v4',
  search: 'M11 5a6 6 0 1 0 0 12 6 6 0 0 0 0-12Zm4.5 10.5L20 20',
  sun: 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10Zm0-14v2m0 14v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5M6.5 17.5L5 19',
  moon: 'M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5Z',
  menu: 'M4 7h16M4 12h16M4 17h16',
  close: 'M6 6l12 12M18 6L6 18',
  collapse: 'm14 6-6 6 6 6',
  expand: 'm10 6 6 6-6 6',
  inbox: 'M4 13l2.5-8h11L20 13v6H4v-6Zm0 0h5l1.5 2h3L15 13h5',
  alert: 'M12 4 2.5 20h19L12 4Zm0 6v4m0 3v.5',
  copy: 'M9 9h11v11H9V9Zm-4 8H4V4h11v1',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  external: 'M14 4h6v6m0-6L10 14M20 14v6H4V4h6',
  wallet: 'M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7Zm13 5h.01M4 7l3-3h11',
  spark: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Zm7 11 .9 2.6L22.5 17.5l-2.6.9L19 21l-.9-2.6-2.6-.9 2.6-.9L19 14Z',
  arrowUp: 'M12 19V5m0 0-6 6m6-6 6 6',
  arrowDown: 'M12 5v14m0 0 6-6m-6 6-6-6',
  calendar: 'M5 5h14a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Zm-1 5h16M8 3v4m8-4v4',
  layers: 'M12 3l9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5',
  lens: 'M11 5a6 6 0 1 0 0 12 6 6 0 0 0 0-12Zm4.5 10.5L20 20M8.5 11h5',
}

export default function Icon({ name, className = 'h-5 w-5' }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <path d={PATHS[name] || PATHS.overview} />
    </svg>
  )
}
