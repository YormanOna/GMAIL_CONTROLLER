import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { SyncProgressPanel } from '../features/sync/SyncProgressPanel'
import { server } from './setup'

function renderWithProviders(ui) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}

function makeJob(overrides = {}) {
  return {
    job_id: 'job_test_1',
    account_id: 1,
    label_mapping_id: 1,
    label_id: 'Label_Pich',
    bank_code: 'pichincha',
    mode: 'auto',
    batch_size: 50,
    status: 'RUNNING',
    stage: 'DISCOVERING',
    batch_number: 1,
    discovered_ids: 0,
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
    updated_at_utc: '2026-12-08T00:00:00Z',
    ...overrides,
  }
}

describe('SyncProgressPanel (polling, progreso honesto y cancelacion)', () => {
  it('muestra barra indeterminada al descubrir, determinada al procesar y detiene polling al completar', async () => {
    let calls = 0
    const snapshots = [
      makeJob({ status: 'RUNNING', stage: 'DISCOVERING', discovered_ids: 0 }),
      makeJob({
        status: 'RUNNING',
        stage: 'CLEANING_PARSING',
        discovered_ids: 50,
        skipped_already_processed: 10,
        fetched_and_processed: 20,
        new_transactions: 18,
      }),
      makeJob({
        status: 'COMPLETED',
        stage: 'COMPLETED',
        discovered_ids: 50,
        skipped_already_processed: 10,
        fetched_and_processed: 40,
        new_transactions: 35,
        non_transactional: 5,
      }),
    ]

    server.use(
      http.get('/api/sync/jobs/job_test_1', () => {
        const idx = Math.min(calls, snapshots.length - 1)
        calls += 1
        return HttpResponse.json(snapshots[idx])
      }),
    )

    renderWithProviders(<SyncProgressPanel jobId="job_test_1" />)

    // 1) Indeterminado mientras descubre (sin aria-valuenow)
    const bar1 = await screen.findByRole('progressbar')
    expect(bar1).not.toHaveAttribute('aria-valuenow')

    // 2) Determinado durante CLEANING_PARSING (20 / 40 = 50%)
    await waitFor(
      () => {
        expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50')
      },
      { timeout: 3000 },
    )

    // 3) Al pasar a COMPLETED, muestra enlace Ver movimientos y detiene refetchInterval
    expect(await screen.findByRole('link', { name: /Ver movimientos/i }, { timeout: 3000 })).toBeInTheDocument()
    const countAtComplete = calls
    await new Promise((resolve) => setTimeout(resolve, 1500))
    expect(calls).toBe(countAtComplete)
  })

  it('permite cancelar mediante dialogo accesible y muestra estado CANCELLED', async () => {
    const user = userEvent.setup()
    let cancelled = false

    server.use(
      http.get('/api/sync/jobs/job_cancel', () => {
        return HttpResponse.json(
          makeJob({
            job_id: 'job_cancel',
            status: cancelled ? 'CANCELLED' : 'RUNNING',
            stage: cancelled ? 'CANCELLED' : 'FETCHING_RAW',
            discovered_ids: 50,
            cancel_requested: cancelled,
          }),
        )
      }),
      http.post('/api/sync/jobs/job_cancel/cancel', () => {
        cancelled = true
        return HttpResponse.json({
          job_id: 'job_cancel',
          cancel_requested: true,
          status: 'RUNNING',
        })
      }),
    )

    renderWithProviders(<SyncProgressPanel jobId="job_cancel" />)

    const cancelBtn = await screen.findByRole('button', { name: /Cancelar/i })
    await user.click(cancelBtn)

    const dialog = await screen.findByRole('dialog')
    expect(dialog).toBeInTheDocument()

    const confirmBtn = screen.getByRole('button', { name: /Si, cancelar/i })
    await user.click(confirmBtn)

    expect(await screen.findByText('Cancelado')).toBeInTheDocument()
  })
})
