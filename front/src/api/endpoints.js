import { apiRequest } from './client'

export function fetchAuthStatus(signal) {
  return apiRequest('/api/auth/status', { signal })
}

export function fetchLabels({ refresh = false, signal } = {}) {
  const qs = refresh ? '?refresh=true' : ''
  return apiRequest(`/api/gmail/labels${qs}`, { signal })
}

export function fetchBanks(signal) {
  return apiRequest('/api/banks', { signal })
}

export function fetchMappings(signal) {
  return apiRequest('/api/mappings', { signal })
}

export function upsertMapping(payload, signal) {
  return apiRequest('/api/mappings', {
    method: 'POST',
    body: payload,
    signal,
  })
}

export function startSyncJob(payload, signal) {
  return apiRequest('/api/sync/jobs', {
    method: 'POST',
    body: payload,
    signal,
  })
}

export function fetchSyncJobs({ limit = 20, offset = 0, signal } = {}) {
  return apiRequest(`/api/sync/jobs?limit=${limit}&offset=${offset}`, { signal })
}

export function fetchSyncJob(jobId, signal) {
  return apiRequest(`/api/sync/jobs/${encodeURIComponent(jobId)}`, { signal })
}

export function cancelSyncJob(jobId, signal) {
  return apiRequest(`/api/sync/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
    signal,
  })
}

export function checkNewEmails(payload = {}, signal) {
  return apiRequest('/api/sync/check-new', {
    method: 'POST',
    body: payload,
    signal,
  })
}

function buildQueryString(params = {}) {
  const qs = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && String(value).trim() !== '') {
      qs.set(key, String(value).trim())
    }
  })
  const encoded = qs.toString()
  return encoded ? `?${encoded}` : ''
}

export function fetchTransactions({
  limit = 25,
  offset = 0,
  bank_code,
  label_id,
  transaction_type,
  account_relationship,
  date_from,
  date_to,
  search,
  signal,
} = {}) {
  const qs = buildQueryString({
    limit,
    offset,
    bank_code,
    label_id,
    transaction_type,
    account_relationship,
    date_from,
    date_to,
    search,
  })
  return apiRequest(`/api/transactions${qs}`, { signal })
}

export function fetchTransactionDetail(transactionId, signal) {
  return apiRequest(`/api/transactions/${encodeURIComponent(String(transactionId))}`, { signal })
}

export function fetchSummary({ bank_code, label_id, signal } = {}) {
  const qs = buildQueryString({ bank_code, label_id })
  return apiRequest(`/api/summary${qs}`, { signal })
}

export function fetchSkippedEmails({ label_id, limit = 25, offset = 0, signal } = {}) {
  const qs = buildQueryString({ label_id, limit, offset })
  return apiRequest(`/api/emails/skipped${qs}`, { signal })
}

export function fetchOwnAccounts({ bank_code, signal } = {}) {
  const qs = buildQueryString({ bank_code })
  return apiRequest(`/api/own-accounts${qs}`, { signal })
}

export function createOwnAccount(payload, signal) {
  return apiRequest('/api/own-accounts', {
    method: 'POST',
    body: payload,
    signal,
  })
}

export function fetchOwnCards({ bank_code, signal } = {}) {
  const qs = buildQueryString({ bank_code })
  return apiRequest(`/api/own-cards${qs}`, { signal })
}

export function createOwnCard(payload, signal) {
  return apiRequest('/api/own-cards', {
    method: 'POST',
    body: payload,
    signal,
  })
}

export function fetchBankProfiles(signal) {
  return apiRequest('/api/own-accounts/profiles', { signal })
}

export function setBankOwnAccountsComplete(bankCode, complete, signal) {
  return apiRequest(`/api/own-accounts/${encodeURIComponent(bankCode)}/complete`, {
    method: 'POST',
    body: { complete: Boolean(complete) },
    signal,
  })
}

export function reconcileOwnAccounts(payload = {}, signal) {
  return apiRequest('/api/reconcile', {
    method: 'POST',
    body: payload,
    signal,
  })
}
