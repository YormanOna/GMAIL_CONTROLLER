import { useQuery } from '@tanstack/react-query'
import { fetchMappings } from '../api/endpoints'

export const MAPPINGS_QUERY_KEY = ['mappings']

export function useMappings({ enabled = true } = {}) {
  return useQuery({
    queryKey: MAPPINGS_QUERY_KEY,
    queryFn: ({ signal }) => fetchMappings(signal),
    enabled,
    staleTime: 30_000,
    retry: (failureCount, error) => {
      // Si aun no hay cuenta registrada (404 NOT_FOUND antes de sincronizar), no reintentar
      if (error?.status === 404) return false
      return failureCount < 1
    },
  })
}
