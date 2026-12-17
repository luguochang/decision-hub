import { expect, it } from 'vitest'
import { projectInspection } from '../src/host/session-result.js'
import type { Correlation } from '../src/host/session-correlation.js'
import type { SessionEventLike } from '../src/host/dsh-public.js'

const correlation: Correlation = {
  runId: 'isolated-catalog-run', requestHash: 'a'.repeat(64), sessionId: 'isolated-dsh', requestId: 'isolated-req', generation: 1,
  modelStepTimeoutMs: 600000, modelStepTimeoutSource: 'submission', modelStepTimeoutTriggered: false,
  state: 'running', lastSeq: 0, errorCode: null, acceptedAt: null, terminalAt: null,
}
const now = Date.now()
function project(message: string) {
  const events: SessionEventLike[] = [
    { seq: 0, time: now, type: 'user/message', data: { source: { kind: 'user', rpcId: 'isolated-req' } } },
    { seq: 1, time: now + 1, type: 'turn/start', data: { turn: 1 } },
    { seq: 2, time: now + 2, type: 'turn/end', data: { turn: 1, reason: { kind: 'error', error: { code: 'UNKNOWN', message } } } },
  ]
  return projectInspection(correlation, { meta: { id: 'isolated-dsh', createdAt: now }, events }, { commandLifecycle: true })
}

it('retains exact safe catalog status in authenticated terminal completion with original trace identity', () => {
  const value = project('research_catalog_http_409')
  expect(value.status.state).toBe('failed')
  expect(value.status.error_code).toBe('dsh_turn_error')
  expect(value.completion).toMatchObject({
    run_id: correlation.runId, dsh_session_id: correlation.sessionId, generation: 1, last_seq: 2,
    terminal_status: 'failed', result_ref: null, result_hash: null,
    error: { code: 'dsh_turn_error', message: 'Research capability catalog rejected (HTTP 409)', retryable: false },
  })
  expect(value.result).toBeNull()
})

it('does not copy free text, URL, headers or marker suffix into terminal business receipt', () => {
  for (const text of ['research_catalog_http_409 token=fixture-secret',
    'research_catalog_http_409\nAuthorization: fixture-secret',
    'https://example.test/?token=fixture-secret', 'research_catalog_http_200']) {
    const value = project(text)
    expect(value.completion?.error?.message).toBe('DSH turn failed (UNKNOWN)')
    expect(JSON.stringify(value.completion)).not.toContain('fixture-secret')
  }
})
