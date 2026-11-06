import { strict as assert } from 'node:assert'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { spawnSync } from 'node:child_process'
import { test } from 'node:test'
import { validateProxy } from '../provider-transport.mjs'

const upstream = process.env.DSH_TEST_UPSTREAM_ROOT
  ?? resolve(import.meta.dirname, '../../../.cache/dsh-upstream/source')
const modulePath = resolve(import.meta.dirname, '../provider-transport.mjs')
const temporaryRoot = resolve(import.meta.dirname, '../../../evidence/tmp')
mkdirSync(temporaryRoot, { recursive: true })

function policy(environment = {}, mode = 'success') {
  const child = spawnSync(process.execPath,
    [resolve(import.meta.dirname, 'provider-transport-policy-fixture.mjs'), modulePath, temporaryRoot,
      JSON.stringify({ DECISION_HUB_MODEL_TRANSPORT_UPSTREAM_ROOT: upstream, ...environment }), mode],
    { encoding: 'utf8', timeout: 10_000, env: { ...process.env, NODE_OPTIONS: '',
      NODE_USE_ENV_PROXY: '0', DECISION_HUB_MODEL_TRANSPORT_ENABLE: '0' } })
  assert.equal(child.status, 0, child.stderr)
  assert.equal(child.stderr, '')
  return JSON.parse(child.stdout)
}

test('explicit model direct suppresses public and invalid Windows proxy without changing other fetches', () => {
  const output = policy({ DECISION_HUB_MODEL_HTTP_PROXY: 'direct',
    DECISION_HUB_PUBLIC_HTTP_PROXY: 'http://127.0.0.1:7891',
    DECISION_HUB_MODEL_OS_PROXY_ENABLE: '1', DECISION_HUB_MODEL_OS_PROXY_SERVER: 'invalid:bad' })
  assert.equal(output.error, undefined)
  assert.equal(output.result.proxy_source, 'model_env')
  assert.equal(output.records[0].proxy_configured, false)
  assert.equal(output.records[0].dependency, null)
  assert.equal(output.records[0].tls_verification, true)
  assert.equal(output.records[0].redirect, 'error')
  assert.equal(output.calls.length, 4)
  assert.deepEqual(output.calls[0], { url: 'https://model.test/v1/responses', dispatcher: null,
    redirect: 'error', signalRetained: true, initRetained: false })
  for (const call of output.calls.slice(1)) {
    assert.equal(call.initRetained, true)
    assert.equal(call.dispatcher, null)
    assert.equal(call.redirect, null)
  }
  assert.deepEqual(output.records.slice(1).map(record => record.stage), ['request_started', 'headers_received'])
})

test('explicit model direct suppresses Windows proxy when public proxy is absent', () => {
  const output = policy({ DECISION_HUB_MODEL_HTTP_PROXY: 'direct',
    DECISION_HUB_MODEL_OS_PROXY_ENABLE: '1', DECISION_HUB_MODEL_OS_PROXY_SERVER: '127.0.0.1:7892' })
  assert.equal(output.error, undefined)
  assert.equal(output.records[0].proxy_configured, false)
  assert.equal(output.calls[0].dispatcher, null)
})

test('model and public URL precedence, unset and empty fallback, and Windows bypass are retained', () => {
  const cases = [
    [{ DECISION_HUB_MODEL_HTTP_PROXY: 'http://127.0.0.1:7892',
      DECISION_HUB_PUBLIC_HTTP_PROXY: 'direct' }, 'model_env', true],
    [{ DECISION_HUB_PUBLIC_HTTP_PROXY: 'http://127.0.0.1:7891',
      DECISION_HUB_MODEL_OS_PROXY_ENABLE: '1', DECISION_HUB_MODEL_OS_PROXY_SERVER: 'invalid:bad' }, 'public_env', true],
    [{ DECISION_HUB_MODEL_HTTP_PROXY: '', DECISION_HUB_MODEL_OS_PROXY_ENABLE: '1',
      DECISION_HUB_MODEL_OS_PROXY_SERVER: '127.0.0.1:7892' }, 'windows_static', true],
    [{ DECISION_HUB_MODEL_OS_PROXY_ENABLE: '1', DECISION_HUB_MODEL_OS_PROXY_SERVER: '127.0.0.1:7892',
      DECISION_HUB_MODEL_OS_PROXY_BYPASS: '*.test' }, 'direct', false],
    [{}, 'direct', false],
  ]
  for (const [environment, source, configured] of cases) {
    const output = policy(environment)
    assert.equal(output.error, undefined)
    assert.equal(output.result.proxy_source, source)
    assert.equal(output.records[0].proxy_configured, configured)
    assert.equal(output.calls[0].dispatcher, configured ? 'ProxyAgent' : null)
  }
})

test('direct sentinel is model-only and exact; malformed proxy URL validation still fails closed', () => {
  for (const environment of [
    { DECISION_HUB_PUBLIC_HTTP_PROXY: 'direct' },
    ...['DIRECT', ' direct', 'direct ', 'http://user:secret@127.0.0.1:7892',
      'http://127.0.0.1:7892/path', 'http://127.0.0.1:7892/?query=1',
      'http://127.0.0.1:7892/#fragment', 'socks5://127.0.0.1:7892'].map(value =>
      ({ DECISION_HUB_MODEL_HTTP_PROXY: value })),
  ]) {
    const output = policy(environment)
    assert.ok(output.error)
    assert.equal(output.calls.length, 0)
  }
  assert.throws(() => validateProxy('direct'))
})

test('explicit direct propagates the first failure without fallback or another call', () => {
  const output = policy({ DECISION_HUB_MODEL_HTTP_PROXY: 'direct',
    DECISION_HUB_PUBLIC_HTTP_PROXY: 'http://127.0.0.1:7891' }, 'failure')
  assert.equal(output.error, undefined)
  assert.deepEqual(output.requestError, { sameError: true, code: null })
  assert.equal(output.calls.length, 1)
  assert.equal(output.calls[0].dispatcher, null)
  assert.deepEqual(output.records.slice(1).map(record => record.stage), ['request_started', 'request_failed'])
  assert.equal(output.records[2].cause[1].code, 'ECONNRESET')
})

test('explicit direct refuses redirect without following it', () => {
  const output = policy({ DECISION_HUB_MODEL_HTTP_PROXY: 'direct' }, 'redirect')
  assert.equal(output.error, undefined)
  assert.deepEqual(output.requestError, { sameError: false, code: 'DSH_PROVIDER_REDIRECT_REFUSED' })
  assert.equal(output.calls.length, 1)
  assert.equal(output.calls[0].redirect, 'error')
})
