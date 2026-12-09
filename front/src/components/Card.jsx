export function Card({ children, className = '', padding = true }) {
  return (
    <div
      className={`rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] shadow-[var(--shadow-soft)] ${
        padding ? 'p-5' : ''
      } ${className}`}
    >
      {children}
    </div>
  )
}
