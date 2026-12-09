import { useEffect, useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { cancelSyncJob, fetchSyncJob, fetchSyncJobs, startSyncJob } from '../api/endpoints'
import { LABELS_QUERY_KEY } from './useLabels'
import { MAPPINGS_QUERY_KEY } from './useMappings'

const TERMINAL_STATUSES = new Set(['COMPLETED', 'CANCELLED', 'FAILED'])

export const SYNC_JOBS_QUERY_KEY = ['sync-jobs']

export function useSyncJob(jobId) {
  const queryClient = useQueryClient()
  const invalidatedRef = useRef('')

  const query = useQuery({
    queryKey: ['sync-job', jobId],
    queryFn: ({ signal }) => fetchSyncJob(jobId, signal),
    enabled: Boolean(jobId),
    refetchInterval: (q) => {
      const status = q.state.data?.status
      if (!status || !TERMINAL_STATUSES.has(status)) {
        return 1200
      }
      return false
    },
    refetchIntervalInBackground: false,
  })

  useEffect(() => {
    const status = query.data?.status
    if (!jobId || !status || !TERMINAL_STATUSES.has(status)) {
      return
    }
    const marker = `${jobId}:${status}`
    if (invalidatedRef.current === marker) {
      return
    }
    invalidatedRef.current = marker
    queryClient.invalidateQueries({ queryKey: LABELS_QUERY_KEY })
    queryClient.invalidateQueries({ queryKey: MAPPINGS_QUERY_KEY })
    queryClient.invalidateQueries({ queryKey: ['summary'] })
    queryClient.invalidateQueries({ queryKey: ['transactions'] })
    queryClient.invalidateQueries({ queryKey: ['skipped-emails'] })
    queryClient.invalidateQueries({ queryKey: SYNC_JOBS_QUERY_KEY })
  }, [jobId, query.data?.status, queryClient])

  return query
}

export function useActiveSyncJobs({ enabled = true } = {}) {
  return useQuery({
    queryKey: SYNC_JOBS_QUERY_KEY,
    queryFn: ({ signal }) => fetchSyncJobs({ limit: 15, offset: 0, signal }),
    enabled,
    staleTime: 10_000,
    retry: (failureCount, error) => {
      if (error?.status === 404) return false
      return failureCount < 1
    },
  })
}

export function useStartSyncJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload) => startSyncJob(payload),
    onSuccess: (createdJob) => {
      queryClient.setQueryData(['sync-job', createdJob.job_id], createdJob)
      queryClient.invalidateQueries({ queryKey: SYNC_JOBS_QUERY_KEY })
      queryClient.invalidateQueries({ queryKey: MAPPINGS_QUERY_KEY })
    },
  })
}

export function useCancelSyncJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (jobId) => cancelSyncJob(jobId),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['sync-job', res.job_id] })
    },
  })
}
