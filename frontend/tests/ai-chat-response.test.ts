import test from 'node:test'
import assert from 'node:assert/strict'

import { aiChatResponseCategory } from '../src/utils/ai-chat-response.ts'

test('payment decision refusal is classified for the human review notice', () => {
  assert.equal(aiChatResponseCategory('payment_decision_refused'), 'payment_decision_refusal')
})

test('unsupported data questions retain the unsupported records classification', () => {
  assert.equal(aiChatResponseCategory('unsupported_question'), 'unsupported_question')
})
