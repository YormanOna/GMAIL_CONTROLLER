const DECIMAL_STR_RE = /^-?\d+(?:\.\d+)?$/

/**
 * Formatea un importe financiero recibido como cadena decimal exacta sin usar parseFloat.
 * Usa Intl.NumberFormat con cadenas numericas (soporte ES2020 en navegadores modernos).
 */
export function formatMoney(amountStr, currency = 'USD', locale = 'es-EC') {
  if (amountStr === null || amountStr === undefined || amountStr === '') {
    return '—'
  }
  const normalized = String(amountStr).trim()
  if (!DECIMAL_STR_RE.test(normalized)) {
    return normalized
  }

  try {
    return new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: currency || 'USD',
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(normalized)
  } catch {
    return `${normalized} ${currency || 'USD'}`
  }
}
