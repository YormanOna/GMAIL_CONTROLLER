import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { WorkspaceSetupPage } from '../pages/WorkspaceSetupPage'
import { server } from './setup'

function renderSetup(initialEntry = '/setup') {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/setup" element={<WorkspaceSetupPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function setupBaseHandlers({ jobHandler }) {
  server.use(
    http.get('/api/gmail/labels', () =>
      HttpResponse.json({
        account_email: 'usuario@ejemplo.test',
        cached: false,
        labels: [
          {
            id: 'Label_Pich',
            name: 'PICHINCHA TRANSACCIONES',
            type: 'user',
            messages_total: 1470,
            messages_unread: 2,
            threads_total: 1200,
            mapped_bank_code: 'pichincha',
            label_mapping_id: 1,
            backfill_completed: false,
            last_synced_at_utc: '2026-12-08T22:00:00Z',
          },
        ],
      }),
    ),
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
          {
            code: 'otro_banco',
            name: 'Otro Banco',
            country: 'EC',
            default_currency: 'USD',
            supported_notification_types: [],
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
    http.get('/api/sync/jobs/:jobId', ({ params }) =>
      HttpResponse.json({
        job_id: params.jobId,
        account_id: 1,
        label_mapping_id: 1,
        label_id: 'Label_Pich',
        bank_code: 'otro_banco',
        mode: 'auto',
        batch_size: 50,
        status: 'COMPLETED',
        stage: 'COMPLETED',
        batch_number: 1,
        discovered_ids: 10,
        skipped_already_processed: 0,
        skipped_conflicts: 0,
        fetched_and_processed: 10,
        new_transactions: 8,
        non_transactional: 2,
        errors_count: 0,
        backfill_completed: false,
        cancel_requested: false,
        error_code: null,
        error_message: null,
        started_at_utc: '2026-12-08T00:00:00Z',
        finished_at_utc: '2026-12-08T00:00:02Z',
        updated_at_utc: '2026-12-08T00:00:02Z',
      }),
    ),
    http.post('/api/sync/jobs', jobHandler),
  )
}

describe('WorkspaceSetupPage (dialogo de reasignacion y JOB_ALREADY_RUNNING)', () => {
  it('abre ConfirmDialog ante BANK_REASSIGNMENT_BLOCKED y reenvia allow_bank_reassignment=true solo al confirmar', async () => {
    const user = userEvent.setup()
    const postedPayloads = []

    setupBaseHandlers({
      jobHandler: async ({ request }) => {
        const body = await request.json()
        postedPayloads.push(body)
        if (!body.allow_bank_reassignment) {
          return HttpResponse.json(
            {
              error: {
                code: 'BANK_REASSIGNMENT_BLOCKED',
                message: 'La etiqueta ya esta asociada a pichincha.',
                details: {},
              },
            },
            { status: 409 },
          )
        }
        return HttpResponse.json(
          {
            job_id: 'job_reassigned_1',
            account_id: 1,
            label_mapping_id: 1,
            label_id: body.label_id,
            bank_code: body.bank_code,
            mode: body.mode,
            batch_size: 50,
            status: 'COMPLETED',
            stage: 'COMPLETED',
            batch_number: 1,
            discovered_ids: 10,
            skipped_already_processed: 0,
            skipped_conflicts: 0,
            fetched_and_processed: 10,
            new_transactions: 8,
            non_transactional: 2,
            errors_count: 0,
            backfill_completed: false,
            cancel_requested: false,
            error_code: null,
            error_message: null,
            started_at_utc: '2026-12-08T00:00:00Z',
            finished_at_utc: '2026-12-08T00:00:02Z',
            updated_at_utc: '2026-12-08T00:00:02Z',
          },
          { status: 202 },
        )
      },
    })

    renderSetup()

    // Esperar carga de etiqueta y bancos
    expect(
      await screen.findByRole('radio', { name: /PICHINCHA TRANSACCIONES/i }),
    ).toBeInTheDocument()
    const select = await screen.findByLabelText(/Banco asociado a la etiqueta/i)
    await user.selectOptions(select, 'otro_banco')

    const startBtn = screen.getByRole('button', { name: /Procesar bloque de 50 mensajes/i })
    await user.click(startBtn)

    // Dialogo de confirmacion aparece con role="dialog"
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toBeInTheDocument()
    expect(postedPayloads).toHaveLength(1)
    expect(postedPayloads[0].allow_bank_reassignment).toBe(false)

    // Confirmar reasignacion -> reenvia con allow_bank_reassignment: true y abre progreso
    await user.click(screen.getByRole('button', { name: /Confirmar reasignacion/i }))
    await waitFor(() => expect(postedPayloads).toHaveLength(2))
    expect(postedPayloads[1].allow_bank_reassignment).toBe(true)
    expect(await screen.findByText(/job_reassigned_1/)).toBeInTheDocument()
  })

  it('reengancha al job activo sin mostrar error cuando POST devuelve JOB_ALREADY_RUNNING', async () => {
    const user = userEvent.setup()
    let postReturned409 = false

    setupBaseHandlers({
      jobHandler: () => {
        postReturned409 = true
        return HttpResponse.json(
          { error: { code: 'JOB_ALREADY_RUNNING', message: 'Ya existe un job activo', details: {} } },
          { status: 409 },
        )
      },
    })

    server.use(
      http.get('/api/sync/jobs', () =>
        HttpResponse.json({
          account_email: 'usuario@ejemplo.test',
          items: postReturned409
            ? [
                {
                  job_id: 'job_existing_active',
                  account_id: 1,
                  label_mapping_id: 1,
                  label_id: 'Label_Pich',
                  bank_code: 'pichincha',
                  mode: 'auto',
                  batch_size: 50,
                  status: 'RUNNING',
                  stage: 'FETCHING_RAW',
                  batch_number: 1,
                  discovered_ids: 50,
                  skipped_already_processed: 0,
                  skipped_conflicts: 0,
                  fetched_and_processed: 0,
                  new_transactions: 0,
                  non_transactional: 0,
                  errors_count: 0,
                  backfill_completed: false,
                  cancel_requested: false,
                  error_code: null,
                  error_message: null,
                  started_at_utc: '2026-12-08T00:00:00Z',
                  finished_at_utc: null,
                  updated_at_utc: '2026-12-08T00:00:01Z',
                },
              ]
            : [],
          total: postReturned409 ? 1 : 0,
          limit: 15,
          offset: 0,
          has_more: false,
        }),
      ),
    )

    renderSetup()
    expect(
      await screen.findByRole('radio', { name: /PICHINCHA TRANSACCIONES/i }),
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /Procesar bloque de 50 mensajes/i }))
    expect(postReturned409).toBe(true)
    expect(await screen.findByText(/job_existing_active/)).toBeInTheDocument()
    expect(screen.queryByText(/Ya existe un job activo/i)).not.toBeInTheDocument()
  })
})
