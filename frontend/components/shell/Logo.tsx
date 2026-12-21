/** Marque « Retail Intelligence » : trois barres montantes et un point d'insight. Aucune charte de marque tierce. */
export function LogoMark({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 30 30" aria-hidden>
      <rect x=".5" y=".5" width="29" height="29" rx="7.5" fill="#0F1C3A" stroke="#2A4580" />
      <rect x="8" y="15" width="3.2" height="8" rx="1.2" fill="#4C8DFF" />
      <rect x="13.4" y="11" width="3.2" height="12" rx="1.2" fill="#7FAEFF" />
      <rect x="18.8" y="7" width="3.2" height="16" rx="1.2" fill="#CFE0FF" />
      <circle cx="24.2" cy="6.2" r="1.8" fill="#2DD4E8" />
    </svg>
  );
}
