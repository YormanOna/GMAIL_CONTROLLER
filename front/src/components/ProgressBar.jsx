export function ProgressBar({
  value = 0,
  max = 100,
  indeterminate = false,
  label = 'Progreso',
}) {
  const safeMax = max > 0 ? max : 100
  const percent = indeterminate
    ? undefined
    : Math.min(100, Math.max(0, Math.round((value / safeMax) * 100)))

  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between text-xs text-[var(--color-text-muted)]">
        <span>{label}</span>
        {!indeterminate ? (
          <span className="font-medium tabular-nums">
            {value} / {safeMax} ({percent}%)
          </span>
        ) : (
          <span>Calculando lote...</span>
        )}
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        {...(indeterminate ? {} : { 'aria-valuenow': percent })}
        className="h-2.5 w-full overflow-hidden rounded-full bg-[var(--color-surface-muted)]"
      >
        {indeterminate ? (
          <div className="h-full w-2/5 animate-pulse rounded-full bg-[var(--color-accent)]" />
        ) : (
          <div
            className="h-full rounded-full bg-[var(--color-accent)] transition-all duration-300"
            style={{ width: `${percent}%` }}
          />
        )}
      </div>
    </div>
  )
}
