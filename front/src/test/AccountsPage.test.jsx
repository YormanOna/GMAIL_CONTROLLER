import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { AccountsPage } from '../pages/AccountsPage'
import { server } from './setup'

function renderAccounts() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/accounts']}>
        <Routes>
          <Route path="/accounts" element={<AccountsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('AccountsPage (cuentas propias, tarjetas, completitud y conciliacion)', () => {
  it('carga bancos dinamicos, crea cuenta, marca completitud y ejecuta conciliacion', async () => {
    const user = userEvent.setup()
    const accountsStore = []
    let completeState = false

    server.use(
      http.get('/api/banks', () =>
        HttpResponse.json({
          banks: [
            {
              code: 'pichincha',
              name: 'Banco Pichincha',
              country: 'EC',
              default_currency: 'USD',
              supported_notification_types: ['TRANSFERENCIA_ENVIADA'],
            },
          ],
        }),
      ),
      http.get('/api/own-accounts', () => HttpResponse.json(accountsStore)),
      http.get('/api/own-cards', () => HttpResponse.json([])),
      http.get('/api/own-accounts/profiles', () =>
        HttpResponse.json([
          {
            bank_code: 'pichincha',
            own_accounts_complete: completeState,
            updated_at_utc: '2026-12-08T00:00:00Z',
          },
        ]),
      ),
      http.post('/api/own-accounts', async ({ request }) => {
        const body = await request.json()
        const created = {
          id: accountsStore.length + 1,
          bank_code: body.bank_code,
          account_type: body.account_type,
          account_number_masked: body.account_number_masked,
          last4: body.account_number_masked.slice(-4),
          alias: body.alias,
          currency: body.currency,
          is_active: true,
          created_at_utc: '2026-12-08T00:00:00Z',
          updated_at_utc: '2026-12-08T00:00:00Z',
        }
        accountsStore.push(created)
        return HttpResponse.json(created, { status: 201 })
      }),
      http.post('/api/own-accounts/pichincha/complete', async ({ request }) => {
        const body = await request.json()
        completeState = Boolean(body.complete)
        return HttpResponse.json({
          bank_code: 'pichincha',
          own_accounts_complete: completeState,
          updated_at_utc: '2026-12-08T00:01:00Z',
        })
      }),
      http.post('/api/reconcile', () =>
        HttpResponse.json({
          total_evaluated: 43,
          internal_own: 36,
          external_outflow: 7,
          external_inflow: 0,
          unknown: 0,
          ambiguous_matches: 0,
          updated_rows: 43,
        }),
      ),
    )

    renderAccounts()

    expect(await screen.findByRole('option', { name: /Banco Pichincha/i })).toBeInTheDocument()

    await user.type(screen.getByLabelText(/Numero enmascarado/i), '******5241')
    await user.type(screen.getByLabelText(/Alias de cuenta/i), 'Ahorros principal')
    await user.click(screen.getByRole('button', { name: /Agregar cuenta/i }))

    expect(await screen.findByText('Ahorros principal')).toBeInTheDocument()

    await user.click(
      screen.getByRole('button', { name: /Marcar mis cuentas de este banco como completas/i }),
    )
    await waitFor(() => expect(completeState).toBe(true))
    expect(await screen.findByText('Registro completo')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /Conciliar movimientos ahora/i }))
    expect(await screen.findByText(/Internos propios:/i)).toBeInTheDocument()
    expect(screen.getByText('36')).toBeInTheDocument()
  })
})
