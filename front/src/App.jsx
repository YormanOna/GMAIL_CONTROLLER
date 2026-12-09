import { useEffect, useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router-dom'
import { AppLayout } from './components'
import { useAuthStatus } from './hooks/useAuthStatus'
import { useMappings } from './hooks/useMappings'
import { isRetryableHttpError, subscribeAuthExpired } from './lib/errors'
import { AppRouter } from './routes/AppRouter'

function createAppQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (failureCount, error) => isRetryableHttpError(error) && failureCount < 2,
        refetchOnWindowFocus: false,
      },
      mutations: {
        retry: false,
      },
    },
  })
}

function FinTrackShell() {
  const [tokenExpired, setTokenExpired] = useState(false)
  const { data: authStatus } = useAuthStatus()
  const { data: mappingsData } = useMappings({ enabled: Boolean(authStatus?.connected) })

  useEffect(() => {
    return subscribeAuthExpired(() => {
      setTokenExpired(true)
    })
  }, [])

  const hasMappings = Boolean(mappingsData?.mappings?.length)

  return (
    <AppLayout
      authStatus={authStatus}
      hasMappings={hasMappings}
      tokenExpired={tokenExpired || Boolean(authStatus?.needs_reauth)}
      onClearTokenExpired={() => setTokenExpired(false)}
    >
      <AppRouter onClearTokenExpired={() => setTokenExpired(false)} />
    </AppLayout>
  )
}

export function App() {
  const [queryClient] = useState(() => createAppQueryClient())

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <FinTrackShell />
      </BrowserRouter>
    </QueryClientProvider>
  )
}

export default App
