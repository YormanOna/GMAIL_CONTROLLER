import { Check, CircleDot } from 'lucide-react'

const REAL_STAGES = [
  { key: 'CONNECTING', label: 'Conectando Gmail' },
  { key: 'DISCOVERING', label: 'Detectando mensajes' },
  { key: 'FETCHING_RAW', label: 'Descargando lote' },
  { key: 'CLEANING_PARSING', label: 'Limpiando y validando' },
  { key: 'SAVING', label: 'Guardando en SQLite' },
]

export function Stepper({ currentStage, status }) {
  const activeIdx = REAL_STAGES.findIndex((s) => s.key === currentStage)
  const isFinishedSuccess = status === 'COMPLETED'
  const currentMeta = REAL_STAGES.find((s) => s.key === currentStage)

  return (
    <div>
      <div className="sr-only" aria-live="polite">
        {currentMeta ? `Etapa actual: ${currentMeta.label}` : `Estado: ${status}`}
      </div>
      <ol className="grid grid-cols-1 gap-2 sm:grid-cols-5">
        {REAL_STAGES.map((step, idx) => {
          const isDone = isFinishedSuccess || (activeIdx > -1 && idx < activeIdx)
          const isCurrent = !isFinishedSuccess && status === 'RUNNING' && idx === activeIdx

          return (
            <li
              key={step.key}
              className={`flex items-center gap-2 rounded-[var(--radius-md)] border px-3 py-2 text-xs font-medium ${
                isCurrent
                  ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)] text-[var(--color-accent)]'
                  : isDone
                    ? 'border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text)]'
                    : 'border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-text-muted)]'
              }`}
            >
              {isDone ? (
                <Check size={16} className="shrink-0 text-[var(--color-inflow)]" aria-hidden="true" />
              ) : (
                <CircleDot
                  size={16}
                  className={`shrink-0 ${isCurrent ? 'animate-pulse' : 'opacity-50'}`}
                  aria-hidden="true"
                />
              )}
              <span className="truncate">{step.label}</span>
            </li>
          )
        })}
      </ol>
    </div>
  )
}
