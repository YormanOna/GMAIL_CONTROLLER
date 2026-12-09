import { CheckCircle2, Info, X, AlertTriangle } from 'lucide-react'

const ICONS = {
  success: CheckCircle2,
  warning: AlertTriangle,
  info: Info,
}

export function Toast({ message, tone = 'info', onDismiss = null }) {
  if (!message) return null
  const Icon = ICONS[tone] || Info
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-3 text-sm text-[var(--color-text)] shadow-[var(--shadow-card)]"
    >
      <div className="flex items-center gap-2.5">
        <Icon size={16} className="shrink-0 text-[var(--color-accent)]" aria-hidden="true" />
        <span>{message}</span>
      </div>
      {onDismiss ? (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Cerrar aviso"
          className="rounded p-1 text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)]"
        >
          <X size={16} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  )
}
