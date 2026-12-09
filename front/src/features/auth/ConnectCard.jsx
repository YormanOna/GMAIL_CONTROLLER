import { ArrowRight, ListChecks, RefreshCw, ShieldAlert } from 'lucide-react'
import { AccountBadge, Button, Card, ErrorState, Skeleton } from '../../components'

export function ConnectCard({
  authStatus,
  isLoading,
  error,
  onRetry,
  onContinue,
  onStartOAuth,
  bannerNotice = null,
}) {
  return (
    <div className="flex min-h-[75vh] items-center justify-center px-2">
      <Card className="w-full max-w-lg p-6 sm:p-8 shadow-[var(--shadow-card)]">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--color-accent)] text-white">
            <ListChecks size={20} aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-xl font-semibold text-[var(--color-text)]">FinTrack</h1>
            <p className="text-sm text-[var(--color-text-muted)]">
              Gestion local de notificaciones bancarias en Gmail
            </p>
          </div>
        </div>

        {bannerNotice ? (
          <div
            role="status"
            aria-live="polite"
            className={`mt-5 rounded-[var(--radius-md)] border px-4 py-3 text-sm ${
              bannerNotice.tone === 'error'
                ? 'border-[var(--color-outflow)]/40 bg-[var(--color-outflow-soft)] text-[var(--color-outflow)]'
                : bannerNotice.tone === 'success'
                  ? 'border-[var(--color-inflow)]/40 bg-[var(--color-inflow-soft)] text-[var(--color-inflow)]'
                  : 'border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text)]'
            }`}
          >
            {bannerNotice.message}
          </div>
        ) : null}

        <div className="mt-6">
          {isLoading ? (
            <div className="space-y-3" aria-label="Verificando sesion Gmail">
              <Skeleton className="h-7 w-48" />
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : error ? (
            <ErrorState
              title="No se pudo verificar la conexion local"
              message={error.message}
              onRetry={onRetry}
            />
          ) : (
            <div className="space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-3">
                <span className="text-sm font-medium text-[var(--color-text-muted)]">
                  Estado de Gmail
                </span>
                <AccountBadge
                  email={authStatus?.account_email}
                  connected={Boolean(authStatus?.connected)}
                  needsReauth={Boolean(authStatus?.needs_reauth)}
                />
              </div>

              {!authStatus?.has_credentials_file ? (
                <div className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--color-warning)]/40 bg-[var(--color-warning-soft)] p-3 text-sm text-[var(--color-text)]">
                  <ShieldAlert size={16} className="mt-0.5 shrink-0 text-[var(--color-warning)]" aria-hidden="true" />
                  <span>{authStatus?.detail || 'Falta credentials.json en app/credentials/.'}</span>
                </div>
              ) : null}

              {authStatus?.connected ? (
                <div className="space-y-3">
                  <p className="text-sm text-[var(--color-text-muted)]">
                    Acceso de solo lectura activo. Puedes ir al panel central para seleccionar una
                    etiqueta y procesar bloques de 50 mensajes.
                  </p>
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <Button className="flex-1" onClick={onContinue}>
                      Continuar al panel
                      <ArrowRight size={16} aria-hidden="true" />
                    </Button>
                    <Button variant="secondary" onClick={onStartOAuth}>
                      <RefreshCw size={16} aria-hidden="true" />
                      Cambiar cuenta
                    </Button>
                  </div>
                </div>
              ) : (
                <div className="space-y-3">
                  <div className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--color-warning)]/30 bg-[var(--color-warning-soft)] p-3 text-sm text-[var(--color-text)]">
                    <ShieldAlert size={16} className="mt-0.5 shrink-0 text-[var(--color-warning)]" aria-hidden="true" />
                    <span>
                      {authStatus?.oauth_flow_state === 'PENDING'
                        ? 'Esperando que completes la autorizacion en el navegador...'
                        : authStatus?.detail || 'Tu sesion de Gmail requiere autorizacion.'}
                    </span>
                  </div>
                  <Button
                    className="w-full"
                    disabled={!authStatus?.has_credentials_file}
                    loading={authStatus?.oauth_flow_state === 'PENDING'}
                    onClick={onStartOAuth}
                  >
                    Reconectar Gmail
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      </Card>
    </div>
  )
}
