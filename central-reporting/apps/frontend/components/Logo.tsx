export function Logo({ size = 30 }: { size?: number }) {
  return (
    <span className="inline-flex items-center gap-2.5 whitespace-nowrap select-none" role="img" aria-label="Insights Workspace">
      <svg width={size} height={size} viewBox="0 0 64 58" fill="none" aria-hidden>
        {/* Editable reporting canvas: data marks, trend, and a pencil. */}
        <path d="M7 44V11C7 7.1 10.1 4 14 4H49C52.9 4 56 7.1 56 11V39C56 42.9 52.9 46 49 46H43" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
        <path d="M16 16H29V29H16V16Z" stroke="#d52b1e" strokeWidth="3.5" />
        <circle cx="40" cy="29" r="6.5" stroke="#d52b1e" strokeWidth="3.5" />
        <path d="M14 37C20 37 21 31 25 28C29 25 31 25 34 21C37 17 39 14 44 14" stroke="#d52b1e" strokeWidth="3.5" strokeLinecap="round" />
        <circle cx="14" cy="37" r="2.4" fill="#d52b1e" />
        <circle cx="25" cy="28" r="2.4" fill="#d52b1e" />
        <circle cx="44" cy="14" r="2.4" fill="#d52b1e" />
        <g fill="currentColor" opacity="0.22">
          <circle cx="36" cy="16" r="1.15" /><circle cx="47" cy="22" r="1.15" />
          <circle cx="17" cy="33" r="1.15" /><circle cx="34" cy="36" r="1.15" />
        </g>
        <path d="M35.5 38.5L43 51.2C44.5 53.8 48 54.7 50.6 53.1L52 52.3C54.6 50.7 55.1 47.3 53 45.2L42.5 35.5L35.5 38.5Z" fill="var(--surface)" stroke="currentColor" strokeWidth="3.5" strokeLinejoin="round" />
        <path d="M46.2 49.1L51.2 45.5" stroke="#d52b1e" strokeWidth="2.5" strokeLinecap="round" />
      </svg>
      <span className="font-sans text-[21px] leading-none tracking-[-0.045em] text-[var(--bone)]">
        <strong className="font-extrabold">Insights</strong>
        <span className="hidden md:inline font-normal"> Workspace</span>
      </span>
    </span>
  );
}
