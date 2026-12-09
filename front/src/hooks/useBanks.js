import { useQuery } from '@tanstack/react-query'
import { fetchBanks } from '../api/endpoints'

export const BANKS_QUERY_KEY = ['banks']

export function useBanks() {
  return useQuery({
    queryKey: BANKS_QUERY_KEY,
    queryFn: ({ signal }) => fetchBanks(signal),
    staleTime: 5 * 60_000,
  })
}
