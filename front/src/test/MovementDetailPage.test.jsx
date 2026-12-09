import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { MovementDetailPage } from '../pages/MovementDetailPage'
import { server } from './setup'

function renderDetail(id = '42') {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/movements/${id}`]}>
        <Routes>
          <Route path="/movements/:id" element={<MovementDetailPage />} />
          <Route path="/accounts" element={<div>Cuentas propias mock</div>} />
          <Route path="/movements" element={<div>Movimientos mock</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('MovementDetailPage', () => {
  it('muestra desglose financiero, fechas diferenciadas y contenido limpio sin HTML crudo', async () => {
    server.use(
      http.get('/api/transactions/42', () =>
        HttpResponse.json({
          id: 42,
          account_id: 1,
          email_id: 'msg_srv_42',
          item_index: 0,
          bank_code: 'pichincha',
          bank_name: 'Banco Pichincha',
          notification_type: 'PAGO_SERVICIOS',
          transaction_type: 'SERVICE_PAYMENT',
          direction: 'OUTFLOW',
          amount: '15.35',
          currency: 'USD',
          currency_source: 'EXTRACTED',
          source_account_masked: '******5241',
          destination_account_masked: null,
          destination_bank: null,
          card_number_masked: null,
          merchant: null,
          atm_location: null,
          service_provider: 'ETAPA EP',
          service_reference: '0012345',
          base_amount: '15.00',
          fee_amount: '0.35',
          beneficiary: null,
          description: null,
          reference: null,
          transaction_date: '2026-12-08',
          transaction_time: '10:15:00',
          email_date_iso: '2026-12-08T15:16:00Z',
          source_own_account_id: 1,
          destination_own_account_id: null,
          own_card_id: null,
          account_relationship: 'UNKNOWN',
          is_internal_transfer: false,
          email_subject: 'NOTIFICACION BANCO PICHINCHA',
          email_sender: 'banco@pichincha.com',
          email_snippet: 'Pago de servicio realizado',
          mapping_label_id: 'Label_Pich',
          mapping_label_name: 'PICHINCHA TRANSACCIONES',
          email_parse_status: 'PARSED',
          parser_version: '1.0.0',
          sanitized_clean_content: 'Empresa: ETAPA EP\nContrapartida: 0012345\nValor total: $15.35',
        }),
      ),
    )

    renderDetail('42')

    expect(await screen.findByRole('heading', { name: 'ETAPA EP' })).toBeInTheDocument()
    expect(screen.getByText('0012345')).toBeInTheDocument()
    expect(screen.getByText(/^\$15[.,]35$/)).toBeInTheDocument()
    expect(screen.getByText(/15[.,]00/)).toBeInTheDocument()
    expect(screen.getByText(/0[.,]35/)).toBeInTheDocument()
    expect(screen.getByText('2026-12-08 · 10:15:00')).toBeInTheDocument()
    expect(screen.getByText(/Fecha del correo \(distinta de fecha real\)/i)).toBeInTheDocument()
    expect(screen.getByText(/Relacion de cuenta sin confirmar/i)).toBeInTheDocument()
    expect(screen.getByText(/Valor total: \$15\.35/)).toBeInTheDocument()
  })

  it('muestra estado de error controlado cuando el movimiento no existe (404)', async () => {
    server.use(
      http.get('/api/transactions/999', () =>
        HttpResponse.json(
          { error: { code: 'NOT_FOUND', message: 'No existe el movimiento id=999.', details: {} } },
          { status: 404 },
        ),
      ),
    )

    renderDetail('999')
    expect(await screen.findByText(/No existe el movimiento id=999/i)).toBeInTheDocument()
  })
})
