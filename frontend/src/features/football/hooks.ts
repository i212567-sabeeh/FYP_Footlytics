import { useMutation, useQueryClient } from '@tanstack/react-query'
import { hasAnyRole } from '../auth/types'
import { useAuth } from '../../hooks/useAuth'

export function useCapabilities() {
  const { user } = useAuth()
  return { admin: hasAnyRole(user, ['admin']), roster: hasAnyRole(user, ['admin', 'coach']),
    match: hasAnyRole(user, ['admin', 'coach', 'analyst']),
    analytics: hasAnyRole(user, ['admin', 'coach', 'analyst', 'club_management']) }
}
export function useSave<T>(mutationFn: (value: T) => Promise<unknown>, onSuccess?: () => void) {
  const client = useQueryClient()
  return useMutation({ mutationFn, onSuccess: async () => {
    // Saved names and links appear across football records, lists and pickers, so
    // all of those refresh. Media, jobs, pipeline and analytics also sit under
    // 'football' (mediaKey) but a record save never changes them: skip them, so the
    // form closes without waiting for every processing check to reload.
    await client.invalidateQueries({ predicate: ({ queryKey }) => queryKey[0] === 'football' && queryKey[1] !== 'media' })
    onSuccess?.()
  } })
}
