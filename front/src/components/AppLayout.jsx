import {
  AlertTriangle,
  ArrowLeftRight,
  Landmark,
  Layers,
  ListChecks,
  PlugZap,
} from 'lucide-react'
import { NavLink, useNavigate } from 'react-router-dom'
import { AccountBadge } from './AccountBadge'
import { Button } from './Button'

export function AppLayout({
  children,
  authStatus,
  hasMappings = false,
  tokenExpired = false,
  onClearTokenExpired = null,
}) {
  const navigate = useNavigate()

  const navItems = [
    { to: '/', label: 'Conexion', icon: PlugZap, disabled: false },
    { to: '/setup', label: 'Etiquetas y Lotes', icon: Layers, disabled: false },
    {
      to: '/movements',
      label: 'Movimientos',
      icon: ArrowLeftRight,
      disabled: !hasMappings,
    },
    {
      to: '/accounts',
      label: 'Cuentas propias',
      icon: Landmark,
      disabled: !hasMappings,
    },
  ]

  return (
    <div className="min-h-screen bg-[var(--color-bg)] text-[var(--color-text)] pb-20 md:flex md:pb-0">
      {/* Barra lateral en escritorio */}
      <aside className="hidden md:flex md:w-64 md:shrink-0 md:flex-col md:border-r md:border-[var(--color-border)] md:bg-[var(--color-surface)]">
        <div className="flex h-16 items-center gap-2.5 border-b border-[var(--color-border)] px-5">
          <div className="flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-accent)] text-white">
            <ListChecks size={16} aria-hidden="true" />
          </div>
          <div>
            <span className="text-base font-semibold tracking-tight">FinTrack</span>
            <span className="block text-[11px] text-[var(--color-text-muted)]">
              Panel financiero local
            </span>
          </div>
        </div>

        <nav aria-label="Navegacion principal" className="flex-1 space-y-1 p-3">
          {navItems.map((item) => {
            const Icon = item.icon
            if (item.disabled) {
              return (
                <span
                  key={item.to}
                  aria-disabled="true"
                  title="Asocia al menos una etiqueta bancaria primero"
                  className="flex cursor-not-allowed items-center gap-3 rounded-[var(--radius-md)] px-3 py-2.5 text-sm font-medium text-[var(--color-text-muted)] opacity-50"
                >
                  <Icon size={16} aria-hidden="true" />
                  <span>{item.label}</span>
                </span>
              )
            }
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                className={({ isActive }) =>
                  `flex items-center gap-3 rounded-[var(--radius-md)] px-3 py-2.5 text-sm font-medium transition-colors ${
                    isActive
                      ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent)]'
                      : 'text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)] hover:text-[var(--color-text)]'
                  }`
                }
              >
                <Icon size={16} aria-hidden="true" />
                <span>{item.label}</span>
              </NavLink>
            )
          })}
        </nav>

        <div className="border-t border-[var(--color-border)] p-4">
          <AccountBadge
            email={authStatus?.account_email}
            connected={Boolean(authStatus?.connected) && !tokenExpired}
            needsReauth={Boolean(authStatus?.needs_reauth) || tokenExpired}
          />
        </div>
      </aside>

      {/* Contenido principal */}
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-3 md:hidden">
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-accent)] text-white">
              <ListChecks size={16} aria-hidden="true" />
            </div>
            <span className="font-semibold">FinTrack</span>
          </div>
          <AccountBadge
            email={authStatus?.account_email}
            connected={Boolean(authStatus?.connected) && !tokenExpired}
            needsReauth={Boolean(authStatus?.needs_reauth) || tokenExpired}
          />
        </div>

        {tokenExpired ? (
          <div
            role="alert"
            className="border-b border-[var(--color-warning)]/30 bg-[var(--color-warning-soft)] px-4 py-3"
          >
            <div className="mx-auto flex max-w-6xl flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-2 text-sm text-[var(--color-text)]">
                <AlertTriangle size={16} className="shrink-0 text-[var(--color-warning)]" aria-hidden="true" />
                <span>
                  La sesion de Google expiro o fue revocada. Reconecta tu cuenta Gmail para continuar.
                </span>
              </div>
              <Button
                variant="secondary"
                onClick={() => {
                  onClearTokenExpired?.()
                  navigate('/')
                }}
              >
                Reconectar Gmail
              </Button>
            </div>
          </div>
        ) : null}

        <main className="mx-auto w-full max-w-6xl flex-1 p-4 sm:p-6">{children}</main>
      </div>

      {/* Barra inferior en movil */}
      <nav
        aria-label="Navegacion movil"
        className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-4 border-t border-[var(--color-border)] bg-[var(--color-surface)] md:hidden"
      >
        {navItems.map((item) => {
          const Icon = item.icon
          if (item.disabled) {
            return (
              <span
                key={item.to}
                aria-disabled="true"
                className="flex flex-col items-center justify-center gap-1 py-2.5 text-[11px] text-[var(--color-text-muted)] opacity-45"
              >
                <Icon size={16} aria-hidden="true" />
                <span className="truncate">{item.label}</span>
              </span>
            )
          }
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              className={({ isActive }) =>
                `flex flex-col items-center justify-center gap-1 py-2.5 text-[11px] font-medium ${
                  isActive ? 'text-[var(--color-accent)]' : 'text-[var(--color-text-muted)]'
                }`
              }
            >
              <Icon size={16} aria-hidden="true" />
              <span className="truncate">{item.label}</span>
            </NavLink>
          )
        })}
      </nav>
    </div>
  )
}
