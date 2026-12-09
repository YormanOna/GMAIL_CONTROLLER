const authExpiredListeners = new Set()

export class ApiClientError extends Error {
  constructor({ status, code, message, details = {}, retryAfter = null }) {
    super(message || 'Error de comunicacion con el servidor local.')
    this.name = 'ApiClientError'
    this.status = status
    this.code = code || 'UNKNOWN_ERROR'
    this.details = details || {}
    this.retryAfter = retryAfter
  }
}

export function subscribeAuthExpired(listener) {
  authExpiredListeners.add(listener)
  return () => authExpiredListeners.delete(listener)
}

export function notifyAuthExpired(error) {
  for (const listener of authExpiredListeners) {
    listener(error)
  }
}

function parseRetryAfter(headers, details) {
  if (details && details.retry_after !== undefined && details.retry_after !== null) {
    const val = Number.parseInt(String(details.retry_after), 10)
    if (Number.isFinite(val) && val > 0) return val
  }
  if (headers && typeof headers.get === 'function') {
    const headerVal = headers.get('retry-after')
    if (headerVal) {
      const parsed = Number.parseInt(headerVal, 10)
      if (Number.isFinite(parsed) && parsed > 0) return parsed
    }
  }
  return null
}

export function parseApiErrorResponse(status, payload, headers) {
  const errObj = payload && typeof payload === 'object' ? payload.error : null
  const code = errObj?.code || `HTTP_${status}`
  const details = errObj?.details && typeof errObj.details === 'object' ? errObj.details : {}
  const message =
    errObj?.message ||
    (status >= 500
      ? 'El servidor local no pudo completar la solicitud.'
      : 'La solicitud no pudo procesarse.')

  return new ApiClientError({
    status,
    code,
    message,
    details,
    retryAfter: parseRetryAfter(headers, details),
  })
}

export function isRetryableHttpError(error) {
  if (!error) return false
  if (error instanceof ApiClientError) {
    if (error.status >= 400 && error.status < 500) {
      return false
    }
    return error.status >= 500 || error.status === 0
  }
  return true
}
