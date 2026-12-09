import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  createOwnAccount,
  createOwnCard,
  fetchBankProfiles,
  fetchOwnAccounts,
  fetchOwnCards,
  reconcileOwnAccounts,
  setBankOwnAccountsComplete,
} from '../api/endpoints'
import { SUMMARY_QUERY_KEY, TRANSACTIONS_QUERY_KEY } from './useTransactions'

export const OWN_ACCOUNTS_QUERY_KEY = ['own-accounts']
export const OWN_CARDS_QUERY_KEY = ['own-cards']
export const BANK_PROFILES_QUERY_KEY = ['bank-profiles']

export function useOwnAccounts(bankCode = null) {
  return useQuery({
    queryKey: [...OWN_ACCOUNTS_QUERY_KEY, bankCode || 'ALL'],
    queryFn: ({ signal }) => fetchOwnAccounts({ bank_code: bankCode || undefined, signal }),
    staleTime: 1000 * 60,
  })
}

export function useOwnCards(bankCode = null) {
  return useQuery({
    queryKey: [...OWN_CARDS_QUERY_KEY, bankCode || 'ALL'],
    queryFn: ({ signal }) => fetchOwnCards({ bank_code: bankCode || undefined, signal }),
    staleTime: 1000 * 60,
  })
}

export function useBankProfiles() {
  return useQuery({
    queryKey: BANK_PROFILES_QUERY_KEY,
    queryFn: ({ signal }) => fetchBankProfiles(signal),
    staleTime: 1000 * 60,
  })
}

export function useCreateOwnAccount() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload) => createOwnAccount(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: OWN_ACCOUNTS_QUERY_KEY })
    },
  })
}

export function useCreateOwnCard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload) => createOwnCard(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: OWN_CARDS_QUERY_KEY })
    },
  })
}

export function useSetBankComplete() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ bankCode, complete }) => setBankOwnAccountsComplete(bankCode, complete),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANK_PROFILES_QUERY_KEY })
    },
  })
}

export function useReconcile() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload = {}) => reconcileOwnAccounts(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: TRANSACTIONS_QUERY_KEY })
      queryClient.invalidateQueries({ queryKey: SUMMARY_QUERY_KEY })
      queryClient.invalidateQueries({ queryKey: ['transaction'] })
    },
  })
}
