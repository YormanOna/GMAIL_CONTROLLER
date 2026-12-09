import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { checkNewEmails } from '../api/endpoints'
import { LABELS_QUERY_KEY } from './useLabels'
import { MAPPINGS_QUERY_KEY } from './useMappings'
import {
  SKIPPED_EMAILS_QUERY_KEY,
  SUMMARY_QUERY_KEY,
  TRANSACTIONS_QUERY_KEY,
} from './useTransactions'

const DEFAULT_POLL_MS = 60_000

/**
 * Polling incremental seguro (sin WebSockets) mediante POST /api/sync/check-new.
 *
 * Garantias:
 * - Nunca solapa solicitudes (inFlightRef + temporizador recursivo tras respuesta).
 * - Pausa automaticamente si la pestana esta oculta o si existe un SyncJob activo.
 * - Respeta Retry-After ante limitacion temporal de Gmail.
 */
export function useCheckNew({
  enabled = true,
  hasMappings = false,
  hasActiveJob = false,
  labelId = null,
  intervalMs = DEFAULT_POLL_MS,
  onNewTransactions = null,
} = {}) {
  const queryClient = useQueryClient()
  const [autoRefreshEnabled, setAutoRefreshEnabled] = useState(true)
  const [isChecking, setIsChecking] = useState(false)
  const [lastResult, setLastResult] = useState(null)
  const [lastError, setLastError] = useState(null)

  const inFlightRef = useRef(false)
  const mountedRef = useRef(true)
  const nextDelayRef = useRef(intervalMs)
  const onNewTxRef = useRef(onNewTransactions)

  useEffect(() => {
    onNewTxRef.current = onNewTransactions
  }, [onNewTransactions])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const runCheck = useCallback(
    async ({ manual = false } = {}) => {
      if (inFlightRef.current) return null
      if (!hasMappings) return null
      if (!manual && hasActiveJob) return null

      inFlightRef.current = true
      setIsChecking(true)
      if (manual) {
        setLastError(null)
      }

      try {
        const payload = labelId ? { label_id: labelId } : {}
        const result = await checkNewEmails(payload)
        if (!mountedRef.current) return result

        setLastResult(result)
        setLastError(null)

        const retrySkipped = (result?.skipped_labels || []).find(
          (item) => typeof item.retry_after === 'number' && item.retry_after > 0,
        )
        nextDelayRef.current = retrySkipped
          ? Math.max(intervalMs, retrySkipped.retry_after * 1000)
          : intervalMs

        if (result?.has_updates) {
          queryClient.invalidateQueries({ queryKey: TRANSACTIONS_QUERY_KEY })
          queryClient.invalidateQueries({ queryKey: SUMMARY_QUERY_KEY })
          queryClient.invalidateQueries({ queryKey: SKIPPED_EMAILS_QUERY_KEY })
          queryClient.invalidateQueries({ queryKey: LABELS_QUERY_KEY })
          queryClient.invalidateQueries({ queryKey: MAPPINGS_QUERY_KEY })
          if (result.new_transactions > 0 && onNewTxRef.current) {
            onNewTxRef.current(result)
          }
        }
        return result
      } catch (err) {
        if (!mountedRef.current) return null
        setLastError(err)
        const retrySec = err?.retryAfter
        nextDelayRef.current = retrySec ? Math.max(intervalMs, retrySec * 1000) : intervalMs
        return null
      } finally {
        inFlightRef.current = false
        if (mountedRef.current) {
          setIsChecking(false)
        }
      }
    },
    [hasMappings, hasActiveJob, labelId, intervalMs, queryClient],
  )

  useEffect(() => {
    if (!enabled || !autoRefreshEnabled || !hasMappings || hasActiveJob) {
      return undefined
    }

    let timerId = null
    let cancelled = false

    const scheduleNext = (delay) => {
      if (cancelled) return
      timerId = window.setTimeout(async () => {
        if (cancelled) return
        if (typeof document === 'undefined' || document.visibilityState === 'visible') {
          await runCheck({ manual: false })
        }
        scheduleNext(nextDelayRef.current)
      }, delay)
    }

    scheduleNext(nextDelayRef.current)

    const handleVisibilityChange = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        if (timerId !== null) {
          window.clearTimeout(timerId)
        }
        scheduleNext(1500)
      }
    }

    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }

    return () => {
      cancelled = true
      if (timerId !== null) {
        window.clearTimeout(timerId)
      }
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', handleVisibilityChange)
      }
    }
  }, [enabled, autoRefreshEnabled, hasMappings, hasActiveJob, runCheck])

  return {
    autoRefreshEnabled,
    setAutoRefreshEnabled,
    isChecking,
    lastResult,
    lastError,
    runCheck,
  }
}
