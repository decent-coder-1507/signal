/** SIGNAL's mark: a source dot sending out two signal arcs on a dark tile. Same colours in light and dark mode, so the
 * brand is always recognisable. public/icon.svg and the PNG icons are drawn from the same geometry. */
export function Logo({ size = 22, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 140 140" className={`shrink-0 ${className}`} aria-hidden>
      <rect width="140" height="140" rx="34" fill="#0b0d10" />
      <circle cx="44" cy="96" r="12" fill="#c6f432" />
      <path d="M44 62 A34 34 0 0 1 78 96" fill="none" stroke="#c6f432" strokeWidth="11" strokeLinecap="round" />
      <path
        d="M44 34 A62 62 0 0 1 106 96"
        fill="none"
        stroke="#c6f432"
        strokeWidth="11"
        strokeLinecap="round"
        opacity="0.55"
      />
    </svg>
  );
}
