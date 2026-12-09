import { useQuery } from '@tanstack/react-query'
import { fetchLabels } from '../api/endpoints'

export const LABELS_QUERY_KEY = ['labels']

export function useLabels({ enabled = true } = {}) {
  return useQuery({
    queryKey: LABELS_QUERY_KEY,
    queryFn: ({ signal }) => fetchLabels({ refresh: false, signal }),
    enabled,
    staleTime: 60_000,
  })
}
