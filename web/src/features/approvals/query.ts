import { api, type ApprovalState } from '@/lib/api'

export const approvalsQuery = (state: ApprovalState) => ({
  queryKey: ['approvals', state],
  queryFn: () => api.approvals(state),
})
