import { keepPreviousData, useQuery } from '@tanstack/react-query'
import {
  fetchSkippedEmails,
  fetchSummary,
  fetchTransactionDetail,
  fetchTransactions,
} from '../api/endpoints'

export const TRANSACTIONS_QUERY_KEY = ['transactions']
export const SUMMARY_QUERY_KEY = ['summary']
export const SKIPPED_EMAILS_QUERY_KEY = ['skipped-emails']

export function useTransactions(filters, enabled = true) {
  return useQuery({
    queryKey: [...TRANSACTIONS_QUERY_KEY, filters],
    queryFn: ({ signal }) => fetchTransactions({ ...filters, signal }),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 1000 * 30,
  })
}

export function useTransactionDetail(transactionId, enabled = true) {
  return useQuery({
    queryKey: ['transaction', String(transactionId || '')],
    queryFn: ({ signal }) => fetchTransactionDetail(transactionId, signal),
    enabled: Boolean(transactionId) && enabled,
    staleTime: 1000 * 60,
  })
}

export function useFinancialSummary(filters = {}, enabled = true) {
  return useQuery({
    queryKey: [...SUMMARY_QUERY_KEY, filters],
    queryFn: ({ signal }) => fetchSummary({ ...filters, signal }),
    enabled,
    staleTime: 1000 * 30,
  })
}

export function useSkippedEmails(filters = {}, enabled = true) {
  return useQuery({
    queryKey: [...SKIPPED_EMAILS_QUERY_KEY, filters],
    queryFn: ({ signal }) => fetchSkippedEmails({ ...filters, signal }),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 1000 * 30,
  })
}
