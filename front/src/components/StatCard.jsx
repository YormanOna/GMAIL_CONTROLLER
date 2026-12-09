import { Card } from './Card'

export function StatCard({ label, value, hint = null, icon = null }) {
  const IconComp = icon
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-medium text-[var(--color-text-muted)]">{label}</span>
        {IconComp ? (
          <IconComp size={16} className="shrink-0 text-[var(--color-text-muted)]" aria-hidden="true" />
        ) : null}
      </div>
      <div className="mt-2 text-xl font-semibold tabular-nums text-[var(--color-text)]">
        {value}
      </div>
      {hint ? <p className="mt-1 text-xs text-[var(--color-text-muted)]">{hint}</p> : null}
    </Card>
  )
}
