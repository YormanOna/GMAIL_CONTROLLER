import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ConnectCard } from '../features/auth/ConnectCard'
import { useAuthStatus } from '../hooks/useAuthStatus'

function getInitialAuthBanner(authParam) {
  if (authParam === 'ok') {
    return { tone: 'success', message: 'Cuenta Gmail autorizada correctamente.' }
  }
  if (authParam === 'error') {
    return {
      tone: 'error',
      message: 'La autorizacion con Google fue cancelada o no pudo completarse.',
    }
  }
  if (authParam === 'polling') {
    return {
      tone: 'info',
      message: 'Completa la autorizacion en la ventana del navegador abierta por Google.',
    }
  }
  return null
}

export function ConnectPage({ onClearTokenExpired = null }) {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const authParam = searchParams.get('auth')
  const [bannerNotice] = useState(() => getInitialAuthBanner(authParam))

  const { data: authStatus, isLoading, error, refetch } = useAuthStatus()

  useEffect(() => {
    if (!authParam) return
    if (authParam === 'ok') {
      onClearTokenExpired?.()
      refetch()
    } else if (authParam === 'polling') {
      refetch()
    }
    const next = new URLSearchParams(searchParams)
    next.delete('auth')
    setSearchParams(next, { replace: true })
  }, [authParam, searchParams, setSearchParams, onClearTokenExpired, refetch])

  const handleStartOAuth = () => {
    onClearTokenExpired?.()
    window.location.assign('/api/auth/start?redirect=true')
  }

  return (
    <ConnectCard
      authStatus={authStatus}
      isLoading={isLoading}
      error={error}
      onRetry={() => refetch()}
      onContinue={() => navigate('/setup')}
      onStartOAuth={handleStartOAuth}
      bannerNotice={bannerNotice}
    />
  )
}
