import { ApiClientError, notifyAuthExpired, parseApiErrorResponse } from '../lib/errors'

/**
 * Cliente HTTP ligero hacia el mismo origen (/api/*).
 * El proxy de Vite (en dev) o el servidor local gestionan la autenticacion local,
 * por lo que nunca se embebe X-Local-Token en el bundle del navegador.
 */
export async function apiRequest(path, { method = 'GET', body, signal } = {}) {
  const headers = {
    Accept: 'application/json',
  }

  const init = {
    method,
    headers,
    signal,
  }

  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }

  let response
  try {
    response = await fetch(path, init)
  } catch (networkError) {
    if (networkError?.name === 'AbortError') {
      throw networkError
    }
    throw new ApiClientError({
      status: 0,
      code: 'NETWORK_ERROR',
      message: 'No se pudo conectar con la API local en 127.0.0.1:8000.',
    })
  }

  let payload = null
  const contentType = response.headers.get('content-type') || ''
  if (contentType.includes('application/json')) {
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
  }

  if (!response.ok) {
    const apiError = parseApiErrorResponse(response.status, payload, response.headers)
    if (apiError.code === 'TOKEN_EXPIRED') {
      notifyAuthExpired(apiError)
    }
    throw apiError
  }

  return payload
}
