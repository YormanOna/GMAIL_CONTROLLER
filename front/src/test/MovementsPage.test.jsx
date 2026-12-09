import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { MovementsPage } from '../pages/MovementsPage'
import { server } from './setup'

function makeTx(id, overrides = {}) {
  return {
    id,
    account_id: 1,
    email_id: `email_${id}`,
    item_index: 0,
    bank_code: 'pichincha',
    bank_name: 'Banco Pichincha',
    notification_type: 'TRANSFERENCIA_ENVIADA',
    transaction_type: 'TRANSFER',
    direction: 'OUTFLOW',
    amount: '25.50',
    currency: 'USD',
    currency_source: 'BANK_CONFIG',
    source_account_masked: '******5241',
    destination_account_masked: '******9988',
    destination_bank: null,
    card_number_masked: null,
    merchant: null,
    atm_location: null,
    service_provider: null,
    service_reference: null,
    base_amount: null,
    fee_amount: null,
    beneficiary: 'Comercio Demo',
    description: 'Compra local',
    reference: `REF-${id}`,
    transaction_date: '2026-12-08',
    transaction_time: null,
    email_date_iso: '2026-12-08T15:00:00Z',
    source_own_account_id: 1,
    destination_own_account_id: null,
    own_card_id: null,
    account_relationship: 'EXTERNAL_OUTFLOW',
    is_internal_transfer: false,
    ...overrides,
  }
}

function renderMovements() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/movements']}>
        <Routes>
          <Route path="/movements" element={<MovementsPage />} />
          <Route path="/movements/:id" element={<div>Detalle ruta mock</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('MovementsPage (resumen, filtros, paginacion, omitidos y check-new)', () => {
  it('renderiza totales Decimal del servidor, pagina 25->50, resetea offset al filtrar y ejecuta check-new', async () => {
    const user = userEvent.setup()
    const capturedQueries = []
    const backfillPayloads = []
    let skippedFetched = false

    const page1Items = Array.from({ length: 25 }, (_, i) =>
      makeTx(i + 1, { beneficiary: `Beneficiario ${i + 1}`, amount: '10.00' }),
    )
    const page2Items = [makeTx(26, { beneficiary: 'Beneficiario Pagina 2', amount: '42.75' })]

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
      http.get('/api/mappings', () =>
        HttpResponse.json({
          account_email: 'usuario@ejemplo.test',
          mappings: [
            {
              id: 1,
              account_id: 1,
              label_id: 'Label_Pich',
              label_name: 'PICHINCHA TRANSACCIONES',
              bank_code: 'pichincha',
              is_active: true,
              created_at_utc: '2026-12-08T00:00:00Z',
              updated_at_utc: '2026-12-08T00:00:00Z',
              checkpoint: null,
            },
          ],
        }),
      ),
      http.get('/api/sync/jobs', () =>
        HttpResponse.json({
          account_email: 'usuario@ejemplo.test',
          items: [],
          total: 0,
          limit: 15,
          offset: 0,
          has_more: false,
        }),
      ),
      http.get('/api/summary', () =>
        HttpResponse.json({
          account_email: 'usuario@ejemplo.test',
          total_transactions: 26,
          totals_by_currency_direction: { USD: { OUTFLOW: '292.75' } },
          totals_excluding_internal: { USD: { OUTFLOW: '150.25', INFLOW: '20.00' } },
          totals_by_relationship: {
            INTERNAL_OWN: { USD: { OUTFLOW: '142.50' } },
          },
          counts_by_transaction_type: { TRANSFER: 26 },
          email_status_counts: { PARSED: 26 },
        }),
      ),
      http.get('/api/transactions', ({ request }) => {
        const url = new URL(request.url)
        const limit = Number(url.searchParams.get('limit') || '25')
        const offset = Number(url.searchParams.get('offset') || '0')
        const typeFilter = url.searchParams.get('transaction_type') || ''
        capturedQueries.push({ limit, offset, typeFilter })

        if (typeFilter === 'SERVICE_PAYMENT') {
          return HttpResponse.json({
            account_email: 'usuario@ejemplo.test',
            items: [
              makeTx(99, {
                transaction_type: 'SERVICE_PAYMENT',
                service_provider: 'CNEL EP',
                beneficiary: null,
                amount: '18.40',
              }),
            ],
            total: 1,
            limit,
            offset,
            has_more: false,
          })
        }

        if (limit >= 50) {
          return HttpResponse.json({
            account_email: 'usuario@ejemplo.test',
            items: [...page1Items, ...page2Items],
            total: 26,
            limit,
            offset: 0,
            has_more: false,
          })
        }

        if (offset >= 25) {
          return HttpResponse.json({
            account_email: 'usuario@ejemplo.test',
            items: page2Items,
            total: 26,
            limit,
            offset,
            has_more: false,
          })
        }

        return HttpResponse.json({
          account_email: 'usuario@ejemplo.test',
          items: page1Items,
          total: 26,
          limit,
          offset: 0,
          has_more: true,
        })
      }),
      http.post('/api/sync/jobs', async ({ request }) => {
        const body = await request.json()
        backfillPayloads.push(body)
        return HttpResponse.json(
          {
            job_id: 'job_mov_backfill_1',
            account_id: 1,
            label_mapping_id: 1,
            label_id: body.label_id,
            bank_code: body.bank_code,
            mode: body.mode,
            batch_size: 50,
            status: 'RUNNING',
            stage: 'PARSING',
            batch_number: 1,
            discovered_ids: 50,
            skipped_already_processed: 0,
            skipped_conflicts: 0,
            fetched_and_processed: 25,
            new_transactions: 18,
            non_transactional: 7,
            errors_count: 0,
            backfill_completed: false,
            cancel_requested: false,
            error_code: null,
            error_message: null,
            started_at_utc: '2026-12-08T00:00:00Z',
            finished_at_utc: null,
            updated_at_utc: '2026-12-08T00:00:01Z',
          },
          { status: 202 },
        )
      }),
      http.get('/api/sync/jobs/:jobId', ({ params }) =>
        HttpResponse.json({
          job_id: params.jobId,
          account_id: 1,
          label_mapping_id: 1,
          label_id: 'Label_Pich',
          bank_code: 'pichincha',
          mode: 'backfill',
          batch_size: 50,
          status: 'COMPLETED',
          stage: 'COMPLETED',
          batch_number: 1,
          discovered_ids: 50,
          skipped_already_processed: 0,
          skipped_conflicts: 0,
          fetched_and_processed: 50,
          new_transactions: 40,
          non_transactional: 10,
          errors_count: 0,
          backfill_completed: false,
          cancel_requested: false,
          error_code: null,
          error_message: null,
          started_at_utc: '2026-12-08T00:00:00Z',
          finished_at_utc: '2026-12-08T00:00:03Z',
          updated_at_utc: '2026-12-08T00:00:03Z',
        }),
      ),
      http.get('/api/emails/skipped', () => {
        skippedFetched = true
        return HttpResponse.json({
          account_email: 'usuario@ejemplo.test',
          items: [
            {
              email_id: 'otp_1',
              label_id: 'Label_Pich',
              label_name: 'PICHINCHA TRANSACCIONES',
              bank_code: 'pichincha',
              validation_status: 'VALID',
              notification_type: 'CLAVE_TEMPORAL',
              is_transactional: false,
              cleaning_status: 'SKIPPED',
              parse_status: 'SKIPPED',
              parse_errors: [],
              parser_version: '1.0.0',
              sender: 'banco@pichincha.com',
              subject: 'Codigo de seguridad',
              email_date_iso: '2026-12-08T14:00:00Z',
              snippet: '[CONTENIDO DE SEGURIDAD OMITIDO]',
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
          has_more: false,
        })
      }),
      http.post('/api/sync/check-new', () =>
        HttpResponse.json({
          checked_at_utc: '2026-12-08T23:30:00Z',
          in_progress: false,
          has_updates: false,
          new_transactions: 0,
          skipped: 0,
          skipped_labels: [],
          label_reports: [],
        }),
      ),
    )

    renderMovements()

    // Resumen compacto con conteo total y tipos sin las tarjetas financieras eliminadas
    expect(await screen.findByText('Movimientos registrados')).toBeInTheDocument()
    expect(screen.getAllByText('26').length).toBeGreaterThan(0)
    expect(screen.queryByText(/Salidas no internas/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Ingresos no internos/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Internas propias/i)).not.toBeInTheDocument()

    // Pagina 1 cargada (25 items): muestra columna Tipo con etiquetas y no la columna Relacion
    expect(await screen.findAllByText('Beneficiario 1')).not.toHaveLength(0)
    const table = screen.getByRole('table')
    expect(within(table).getByRole('columnheader', { name: /^Banco$/i })).toBeInTheDocument()
    expect(within(table).getByRole('columnheader', { name: /^Tipo$/i })).toBeInTheDocument()
    expect(within(table).queryByRole('columnheader', { name: /Relacion/i })).not.toBeInTheDocument()
    expect(within(table).queryByText('Salida externa')).not.toBeInTheDocument()
    expect(within(table).getAllByText('Transferencia').length).toBeGreaterThan(0)

    // Siguiente pasa a offset=25
    await user.click(screen.getByRole('button', { name: /Siguiente/i }))
    expect(await screen.findAllByText('Beneficiario Pagina 2')).not.toHaveLength(0)

    // Cambiar filas por pagina a 50 resetea offset=0 y carga los 26 items juntos
    await user.selectOptions(screen.getByLabelText(/Por pagina/i), '50')
    await waitFor(() =>
      expect(capturedQueries).toContainEqual({ limit: 50, offset: 0, typeFilter: '' }),
    )
    expect(await screen.findAllByText('Beneficiario 1')).not.toHaveLength(0)

    // Al cambiar un filtro de tipo desde pagina 2, offset vuelve a 0
    await user.selectOptions(screen.getByLabelText(/Tipo de movimiento/i), 'SERVICE_PAYMENT')
    expect(await screen.findAllByText('CNEL EP')).not.toHaveLength(0)
    const filteredCall = capturedQueries.find((q) => q.typeFilter === 'SERVICE_PAYMENT')
    expect(filteredCall).toEqual({ limit: 50, offset: 0, typeFilter: 'SERVICE_PAYMENT' })

    // Verifica que Auto-verificar y Buscar nuevos ya no se muestran en la UI
    expect(screen.queryByLabelText(/Auto-verificar/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Buscar nuevos/i })).not.toBeInTheDocument()

    // Procesar 50 mensajes mas desde /movements muestra barra de progreso compacta e integrada
    await user.click(screen.getByRole('button', { name: /Procesar 50 mensajes mas/i }))
    await waitFor(() => expect(backfillPayloads).toHaveLength(1))
    expect(backfillPayloads[0].mode).toBe('backfill')
    expect(await screen.findByRole('progressbar')).toBeInTheDocument()
    expect(await screen.findByText(/Lote completado/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Procesar 50 mensajes mas/i })).toBeInTheDocument()

    // Pestana de correos omitidos muestra el snippet redactado
    await user.click(screen.getByRole('tab', { name: /Correos omitidos/i }))
    expect(await screen.findByText('[CONTENIDO DE SEGURIDAD OMITIDO]')).toBeInTheDocument()
    expect(skippedFetched).toBe(true)
  })
})
