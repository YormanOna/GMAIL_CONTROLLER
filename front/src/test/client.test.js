import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { apiRequest } from '../api/client'
import { ApiClientError, isRetryableHttpError, subscribeAuthExpired } from '../lib/errors'
import { formatMoney } from '../lib/money'
import { server } from './setup'

describe('Cliente API, errores y helper monetario', () => {
  it('parsea error unificado y Retry-After sin inyectar X-Local-Token desde el navegador', async () => {
    let seenHeaders = null
    server.use(
      http.post('http://localhost:3000/api/sync/jobs', ({ request }) => {
        seenHeaders = request.headers
        return HttpResponse.json(
          {
            error: {
              code: 'GMAIL_RATE_LIMITED',
              message: 'Limite de tasa activo',
              details: { retry_after: 42 },
            },
          },
          { status: 429, headers: { 'Retry-After': '42' } },
        )
      }),
    )

    let caught = null
    try {
      await apiRequest('http://localhost:3000/api/sync/jobs', {
        method: 'POST',
        body: { label_id: 'L1', bank_code: 'pichincha' },
      })
    } catch (err) {
      caught = err
    }

    expect(caught).toBeInstanceOf(ApiClientError)
    expect(caught.code).toBe('GMAIL_RATE_LIMITED')
    expect(caught.status).toBe(429)
    expect(caught.retryAfter).toBe(42)
    expect(seenHeaders.get('x-local-token')).toBeNull()
  })

  it('notifica globalmente cuando recibe TOKEN_EXPIRED', async () => {
    const listener = vi.fn()
    const unsubscribe = subscribeAuthExpired(listener)

    server.use(
      http.get('http://localhost:3000/api/gmail/labels', () => {
        return HttpResponse.json(
          { error: { code: 'TOKEN_EXPIRED', message: 'Token expirado', details: {} } },
          { status: 401 },
        )
      }),
    )

    await expect(apiRequest('http://localhost:3000/api/gmail/labels')).rejects.toThrow('Token expirado')
    expect(listener).toHaveBeenCalledTimes(1)
    unsubscribe()
  })

  it('no reintenta errores 4xx y si reintenta 5xx o fallos de red', () => {
    for (const status of [400, 401, 403, 404, 409, 422]) {
      expect(isRetryableHttpError(new ApiClientError({ status, code: 'ERR', message: 'x' }))).toBe(false)
    }
    expect(isRetryableHttpError(new ApiClientError({ status: 503, code: 'GMAIL_UNAVAILABLE', message: 'x' }))).toBe(true)
    expect(isRetryableHttpError(new ApiClientError({ status: 0, code: 'NETWORK_ERROR', message: 'x' }))).toBe(true)
  })

  it('formatea importes decimales exactos desde string sin parseFloat', () => {
    const res1 = formatMoney('531.84', 'USD', 'en-US')
    const res2 = formatMoney('12345678901234.56', 'USD', 'en-US')
    expect(res1).toBe('$531.84')
    expect(res2).toBe('$12,345,678,901,234.56')
    expect(formatMoney(null, 'USD')).toBe('—')
  })
})
