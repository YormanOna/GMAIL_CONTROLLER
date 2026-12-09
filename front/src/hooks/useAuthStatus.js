import { useQuery } from '@tanstack/react-query'
import { fetchAuthStatus } from '../api/endpoints'

export const AUTH_STATUS_QUERY_KEY = ['auth', 'status']

export function useAuthStatus() {
  return useQuery({
    queryKey: AUTH_STATUS_QUERY_KEY,
    queryFn: ({ signal }) => fetchAuthStatus(signal),
    staleTime: 15_000,
    refetchInterval: (query) => {
      const flowState = query.state.data?.oauth_flow_state
      return flowState === 'PENDING' ? 1500 : false
    },
    refetchIntervalInBackground: false,
  })
}
