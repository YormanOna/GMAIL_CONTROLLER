import { useMemo, useState } from 'react'
import { CheckCircle2, CreditCard, Landmark, RefreshCw, ShieldCheck } from 'lucide-react'
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  PageHeader,
  Skeleton,
  Toast,
} from '../components'
import { useBanks } from '../hooks/useBanks'
import {
  useBankProfiles,
  useCreateOwnAccount,
  useCreateOwnCard,
  useOwnAccounts,
  useOwnCards,
  useReconcile,
  useSetBankComplete,
} from '../hooks/useOwnAccounts'
import { ACCOUNT_TYPE_LABELS, CARD_TYPE_LABELS } from '../lib/transactions'

export function AccountsPage() {
  const { data: banksData, isLoading: banksLoading, error: banksError, refetch: refetchBanks } =
    useBanks()
  const banks = useMemo(() => banksData?.banks || [], [banksData])

  const [manualBankCode, setManualBankCode] = useState('')
  const selectedBankCode = manualBankCode || banks[0]?.code || ''

  const { data: accountsData, isLoading: accountsLoading } = useOwnAccounts(selectedBankCode || null)
  const { data: cardsData, isLoading: cardsLoading } = useOwnCards(selectedBankCode || null)
  const { data: profilesData } = useBankProfiles()

  const createAccountMutation = useCreateOwnAccount()
  const createCardMutation = useCreateOwnCard()
  const setBankCompleteMutation = useSetBankComplete()
  const reconcileMutation = useReconcile()

  const [accountType, setAccountType] = useState('SAVINGS')
  const [accountMasked, setAccountMasked] = useState('')
  const [accountAlias, setAccountAlias] = useState('')
  const [accountError, setAccountError] = useState('')

  const [cardType, setCardType] = useState('DEBIT_CARD')
  const [cardMasked, setCardMasked] = useState('')
  const [cardAlias, setCardAlias] = useState('')
  const [linkedAccountId, setLinkedAccountId] = useState('')
  const [cardError, setCardError] = useState('')

  const [reconcileReport, setReconcileReport] = useState(null)
  const [toastMsg, setToastMsg] = useState('')

  const accounts = accountsData || []
  const cards = cardsData || []
  const selectedBank = banks.find((b) => b.code === selectedBankCode) || null
  const currentProfile = (profilesData || []).find((p) => p.bank_code === selectedBankCode)
  const isBankComplete = Boolean(currentProfile?.own_accounts_complete)

  const handleAddAccount = async (e) => {
    e.preventDefault()
    setAccountError('')
    if (!selectedBankCode || accountMasked.trim().length < 4) {
      setAccountError('Ingresa al menos los 4 ultimos digitos (ej. ******5241).')
      return
    }
    try {
      await createAccountMutation.mutateAsync({
        bank_code: selectedBankCode,
        account_type: accountType,
        account_number_masked: accountMasked.trim(),
        alias: accountAlias.trim() || null,
        currency: selectedBank?.default_currency || 'USD',
      })
      setAccountMasked('')
      setAccountAlias('')
      setToastMsg('Cuenta propia guardada.')
    } catch (err) {
      setAccountError(err?.message || 'No se pudo registrar la cuenta propia.')
    }
  }

  const handleAddCard = async (e) => {
    e.preventDefault()
    setCardError('')
    if (!selectedBankCode || cardMasked.trim().length < 4) {
      setCardError('Ingresa al menos los 4 ultimos digitos de la tarjeta (ej. ****1234).')
      return
    }
    try {
      await createCardMutation.mutateAsync({
        bank_code: selectedBankCode,
        card_type: cardType,
        card_number_masked: cardMasked.trim(),
        alias: cardAlias.trim() || null,
        linked_own_account_id: linkedAccountId ? Number(linkedAccountId) : null,
      })
      setCardMasked('')
      setCardAlias('')
      setLinkedAccountId('')
      setToastMsg('Tarjeta propia guardada.')
    } catch (err) {
      setCardError(err?.message || 'No se pudo registrar la tarjeta propia.')
    }
  }

  const handleToggleComplete = async () => {
    if (!selectedBankCode) return
    const updated = await setBankCompleteMutation.mutateAsync({
      bankCode: selectedBankCode,
      complete: !isBankComplete,
    })
    setToastMsg(
      updated.own_accounts_complete
        ? `Cuentas de ${selectedBankCode} marcadas como completas.`
        : `Cuentas de ${selectedBankCode} marcadas como incompletas.`,
    )
  }

  const handleReconcile = async () => {
    const report = await reconcileMutation.mutateAsync({
      bank_code: selectedBankCode || null,
    })
    setReconcileReport(report)
    setToastMsg(`Conciliacion completada: ${report.updated_rows} movimientos actualizados.`)
  }

  if (banksLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-72" />
        <Skeleton className="h-40 w-full" />
      </div>
    )
  }

  if (banksError) {
    return (
      <ErrorState
        title="No se pudieron cargar los bancos"
        message={banksError.message}
        onRetry={() => refetchBanks()}
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Cuentas propias y conciliacion"
        subtitle="Registra tus cuentas y tarjetas enmascaradas por banco para distinguir traspasos internos de salidas reales."
      />

      {toastMsg ? (
        <Toast message={toastMsg} tone="success" onDismiss={() => setToastMsg('')} />
      ) : null}

      <Card className="space-y-4">
        <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div className="w-full max-w-xs">
            <label
              htmlFor="accounts-bank-select"
              className="mb-1.5 block text-sm font-medium text-[var(--color-text)]"
            >
              Banco registrado (BankRegistry)
            </label>
            <select
              id="accounts-bank-select"
              value={selectedBankCode}
              onChange={(e) => {
                setManualBankCode(e.target.value)
                setLinkedAccountId('')
                setReconcileReport(null)
              }}
              className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2.5 text-sm text-[var(--color-text)]"
            >
              {banks.map((b) => (
                <option key={b.code} value={b.code}>
                  {b.name} ({b.country} · {b.default_currency})
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <Button
              variant="secondary"
              loading={setBankCompleteMutation.isPending}
              onClick={handleToggleComplete}
            >
              <ShieldCheck size={16} aria-hidden="true" />
              {isBankComplete
                ? 'Registro completo activado (Desmarcar)'
                : 'Marcar mis cuentas de este banco como completas'}
            </Button>

            <Button loading={reconcileMutation.isPending} onClick={handleReconcile}>
              <RefreshCw size={16} aria-hidden="true" />
              Conciliar movimientos ahora
            </Button>
          </div>
        </div>

        <p className="text-xs text-[var(--color-text-muted)]">
          Regla estricta: si un destinatario no coincide con tus cuentas propias, permanecera como{' '}
          <strong>Sin confirmar (UNKNOWN)</strong> salvo que confirmes que ya registraste todas tus cuentas de{' '}
          <strong>{selectedBank?.name || selectedBankCode}</strong> o exista contraparte externa explicita.
        </p>

        {reconcileReport ? (
          <div
            role="status"
            className="grid grid-cols-2 gap-2 rounded-[var(--radius-md)] border border-[var(--color-inflow)]/30 bg-[var(--color-inflow-soft)] p-3 text-xs sm:grid-cols-4 lg:grid-cols-7"
          >
            <div>
              <span className="text-[var(--color-text-muted)]">Evaluados:</span>{' '}
              <strong className="tabular-nums">{reconcileReport.total_evaluated}</strong>
            </div>
            <div>
              <span className="text-[var(--color-text-muted)]">Internos propios:</span>{' '}
              <strong className="tabular-nums">{reconcileReport.internal_own}</strong>
            </div>
            <div>
              <span className="text-[var(--color-text-muted)]">Salidas externas:</span>{' '}
              <strong className="tabular-nums">{reconcileReport.external_outflow}</strong>
            </div>
            <div>
              <span className="text-[var(--color-text-muted)]">Ingresos externos:</span>{' '}
              <strong className="tabular-nums">{reconcileReport.external_inflow}</strong>
            </div>
            <div>
              <span className="text-[var(--color-text-muted)]">Sin confirmar:</span>{' '}
              <strong className="tabular-nums">{reconcileReport.unknown}</strong>
            </div>
            <div>
              <span className="text-[var(--color-text-muted)]">Ambiguos (last4):</span>{' '}
              <strong className="tabular-nums">{reconcileReport.ambiguous_matches}</strong>
            </div>
            <div>
              <span className="text-[var(--color-text-muted)]">Actualizados:</span>{' '}
              <strong className="tabular-nums">{reconcileReport.updated_rows}</strong>
            </div>
          </div>
        ) : null}
      </Card>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Cuentas propias */}
        <Card className="space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Landmark size={18} className="text-[var(--color-accent)]" aria-hidden="true" />
              <h2 className="text-base font-semibold text-[var(--color-text)]">
                Cuentas propias ({accounts.length})
              </h2>
            </div>
            {isBankComplete ? (
              <Badge tone="success">
                <CheckCircle2 size={13} aria-hidden="true" />
                Registro completo
              </Badge>
            ) : (
              <Badge tone="warning">Registro parcial</Badge>
            )}
          </div>

          <form onSubmit={handleAddAccount} className="space-y-3 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3.5">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="own-acc-type"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
                >
                  Tipo de cuenta
                </label>
                <select
                  id="own-acc-type"
                  value={accountType}
                  onChange={(e) => setAccountType(e.target.value)}
                  className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
                >
                  {Object.entries(ACCOUNT_TYPE_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label
                  htmlFor="own-acc-masked"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
                >
                  Numero enmascarado / ultimos 4
                </label>
                <input
                  id="own-acc-masked"
                  type="text"
                  value={accountMasked}
                  onChange={(e) => setAccountMasked(e.target.value)}
                  placeholder="Ej. ******5241"
                  className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
                />
              </div>
            </div>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                aria-label="Alias de cuenta"
                type="text"
                value={accountAlias}
                onChange={(e) => setAccountAlias(e.target.value)}
                placeholder="Alias opcional (ej. Ahorros principal)"
                className="flex-1 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
              />
              <Button type="submit" loading={createAccountMutation.isPending}>
                Agregar cuenta
              </Button>
            </div>
            {accountError ? (
              <p role="alert" className="text-xs text-[var(--color-outflow)]">
                {accountError}
              </p>
            ) : null}
          </form>

          {accountsLoading ? (
            <Skeleton className="h-20 w-full" />
          ) : accounts.length === 0 ? (
            <EmptyState
              icon={Landmark}
              title="Sin cuentas registradas para este banco"
              description="Agrega el numero enmascarado o ultimos 4 digitos de tus cuentas propias."
            />
          ) : (
            <ul className="divide-y divide-[var(--color-border)]">
              {accounts.map((acc) => (
                <li key={acc.id} className="flex items-center justify-between gap-2 py-2.5 text-sm">
                  <div>
                    <p className="font-medium text-[var(--color-text)]">
                      {acc.alias || ACCOUNT_TYPE_LABELS[acc.account_type] || acc.account_type}
                    </p>
                    <p className="font-mono text-xs text-[var(--color-text-muted)]">
                      {acc.account_number_masked} (last4: {acc.last4}) · {acc.currency}
                    </p>
                  </div>
                  <Badge tone="neutral">
                    {ACCOUNT_TYPE_LABELS[acc.account_type] || acc.account_type}
                  </Badge>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {/* Tarjetas propias */}
        <Card className="space-y-4">
          <div className="flex items-center gap-2">
            <CreditCard size={18} className="text-[var(--color-accent)]" aria-hidden="true" />
            <h2 className="text-base font-semibold text-[var(--color-text)]">
              Tarjetas propias ({cards.length})
            </h2>
          </div>

          <form onSubmit={handleAddCard} className="space-y-3 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3.5">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="own-card-type"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
                >
                  Tipo de tarjeta
                </label>
                <select
                  id="own-card-type"
                  value={cardType}
                  onChange={(e) => setCardType(e.target.value)}
                  className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
                >
                  {Object.entries(CARD_TYPE_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label
                  htmlFor="own-card-masked"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
                >
                  Tarjeta enmascarada / ultimos 4
                </label>
                <input
                  id="own-card-masked"
                  type="text"
                  value={cardMasked}
                  onChange={(e) => setCardMasked(e.target.value)}
                  placeholder="Ej. ****4488"
                  className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                aria-label="Alias de tarjeta"
                type="text"
                value={cardAlias}
                onChange={(e) => setCardAlias(e.target.value)}
                placeholder="Alias opcional (ej. Debito diaria)"
                className="rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
              />
              <select
                aria-label="Cuenta vinculada"
                value={linkedAccountId}
                onChange={(e) => setLinkedAccountId(e.target.value)}
                className="rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
              >
                <option value="">Sin cuenta vinculada</option>
                {accounts.map((acc) => (
                  <option key={acc.id} value={String(acc.id)}>
                    {acc.alias || acc.account_number_masked} ({acc.last4})
                  </option>
                ))}
              </select>
            </div>
            <Button type="submit" loading={createCardMutation.isPending}>
              Agregar tarjeta
            </Button>
            {cardError ? (
              <p role="alert" className="text-xs text-[var(--color-outflow)]">
                {cardError}
              </p>
            ) : null}
          </form>

          {cardsLoading ? (
            <Skeleton className="h-20 w-full" />
          ) : cards.length === 0 ? (
            <EmptyState
              icon={CreditCard}
              title="Sin tarjetas registradas para este banco"
              description="Registra tus tarjetas de debito o credito y vinculalas opcionalmente a una cuenta propia."
            />
          ) : (
            <ul className="divide-y divide-[var(--color-border)]">
              {cards.map((card) => (
                <li key={card.id} className="flex items-center justify-between gap-2 py-2.5 text-sm">
                  <div>
                    <p className="font-medium text-[var(--color-text)]">
                      {card.alias || CARD_TYPE_LABELS[card.card_type] || card.card_type}
                    </p>
                    <p className="font-mono text-xs text-[var(--color-text-muted)]">
                      {card.card_number_masked} (last4: {card.last4})
                      {card.linked_own_account_id
                        ? ` · Cuenta #${card.linked_own_account_id}`
                        : ''}
                    </p>
                  </div>
                  <Badge tone="neutral">{CARD_TYPE_LABELS[card.card_type] || card.card_type}</Badge>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}
