import { AlertCircle, RefreshCw } from 'lucide-react'
import { Button } from './Button'
import { Card } from './Card'

export function ErrorState({
  title = 'No se pudo cargar la informacion',
  message,
  onRetry = null,
}) {
  return (
    <Card className="border-[var(--color-outflow)]/30">
      <div className="flex items-start gap-3">
        <AlertCircle size={20} className="mt-0.5 shrink-0 text-[var(--color-outflow)]" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold text-[var(--color-text)]">{title}</h3>
          {message ? (
            <p className="mt-1 text-sm text-[var(--color-text-muted)]">{message}</p>
          ) : null}
          {onRetry ? (
            <div className="mt-3">
              <Button variant="secondary" onClick={onRetry}>
                <RefreshCw size={16} aria-hidden="true" />
                Reintentar
              </Button>
            </div>
          ) : null}
        </div>
      </div>
    </Card>
  )
}
