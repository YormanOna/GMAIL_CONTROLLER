import { CheckCircle2, MailWarning } from 'lucide-react'
import { Badge } from './Badge'

export function AccountBadge({ email, connected, needsReauth = false }) {
  if (connected && email) {
    return (
      <Badge tone="success" className="max-w-full truncate py-1">
        <CheckCircle2 size={16} aria-hidden="true" />
        <span className="truncate">{email}</span>
      </Badge>
    )
  }
  return (
    <Badge tone={needsReauth ? 'warning' : 'neutral'} className="py-1">
      <MailWarning size={16} aria-hidden="true" />
      <span>{needsReauth ? 'Reconectar Gmail' : 'Sin sesion Gmail'}</span>
    </Badge>
  )
}
