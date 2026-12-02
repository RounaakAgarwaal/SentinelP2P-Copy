import type { AIChatResponse } from '@/types/api'

export type AIChatResponseCategory = 'payment_decision_refusal' | 'unsupported_question' | 'other'

export function aiChatResponseCategory(status: AIChatResponse['status']): AIChatResponseCategory {
  if (status === 'payment_decision_refused') return 'payment_decision_refusal'
  if (status === 'unsupported_question') return 'unsupported_question'
  return 'other'
}
