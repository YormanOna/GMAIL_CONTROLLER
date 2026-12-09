export const DIRECTION_META = {
  OUTFLOW: { label: 'Salida', tone: 'outflow', sign: '-' },
  INFLOW: { label: 'Ingreso', tone: 'inflow', sign: '+' },
  TRANSFER: { label: 'Transferencia', tone: 'accent', sign: '' },
}

export const RELATIONSHIP_META = {
  INTERNAL_OWN: { label: 'Entre cuentas propias', tone: 'accent' },
  EXTERNAL_OUTFLOW: { label: 'Salida externa', tone: 'outflow' },
  EXTERNAL_INFLOW: { label: 'Ingreso externo', tone: 'inflow' },
  UNKNOWN: { label: 'Sin confirmar', tone: 'warning' },
}

export const TRANSACTION_TYPE_LABELS = {
  TRANSFER: 'Transferencia',
  DEBIT_CARD_PURCHASE: 'Consumo con tarjeta de debito',
  CREDIT_CARD_PURCHASE: 'Consumo con tarjeta de credito',
  ATM_WITHDRAWAL: 'Retiro en cajero',
  SERVICE_PAYMENT: 'Pago de servicio',
  CARD_PAYMENT: 'Pago de tarjeta',
  DEPOSIT: 'Deposito',
  UNKNOWN: 'Sin clasificar',
}

export const ACCOUNT_TYPE_LABELS = {
  CHECKING: 'Corriente',
  SAVINGS: 'Ahorros',
  CREDIT_LINE: 'Linea de credito',
  OTHER: 'Otra',
}

export const CARD_TYPE_LABELS = {
  DEBIT_CARD: 'Tarjeta de debito',
  CREDIT_CARD: 'Tarjeta de credito',
}

export const TRANSACTION_TYPE_TONES = {
  TRANSFER: 'accent',
  DEBIT_CARD_PURCHASE: 'purple',
  CREDIT_CARD_PURCHASE: 'indigo',
  ATM_WITHDRAWAL: 'warning',
  SERVICE_PAYMENT: 'teal',
  CARD_PAYMENT: 'danger',
  DEPOSIT: 'success',
  UNKNOWN: 'neutral',
}

export function getTransactionTypeLabel(type) {
  if (!type) return 'Sin tipo'
  return TRANSACTION_TYPE_LABELS[type] || String(type).replaceAll('_', ' ')
}

export function getTransactionTypeTone(type) {
  if (!type) return 'neutral'
  return TRANSACTION_TYPE_TONES[type] || 'neutral'
}

export function getDirectionMeta(direction) {
  return DIRECTION_META[direction] || { label: direction || 'Otro', tone: 'neutral', sign: '' }
}

export function getRelationshipMeta(relationship) {
  return (
    RELATIONSHIP_META[relationship] || {
      label: relationship || 'Sin confirmar',
      tone: 'neutral',
    }
  )
}

export function getTransactionCounterpartyLabel(item) {
  if (!item) return 'Movimiento bancario'
  return (
    item.merchant ||
    item.service_provider ||
    item.beneficiary ||
    item.atm_location ||
    item.description ||
    item.destination_account_masked ||
    getTransactionTypeLabel(item.transaction_type)
  )
}

export function formatIsoDateTime(isoStr) {
  if (!isoStr) return '—'
  const d = new Date(isoStr)
  if (Number.isNaN(d.getTime())) return String(isoStr)
  return d.toLocaleString('es-EC', {
    dateStyle: 'short',
    timeStyle: 'short',
  })
}

export function formatTransactionDate(dateStr, timeStr = null) {
  if (!dateStr) return 'Sin fecha'
  return timeStr ? `${dateStr} · ${timeStr}` : String(dateStr)
}
