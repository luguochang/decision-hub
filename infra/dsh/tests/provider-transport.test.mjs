import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { resolve } from 'node:path'
import { bootstrapProviderTransport, createProviderFetch, providerRoute, safeTransportCause,
  validateProxy, windowsStaticProxy } from '../provider-transport.mjs'

const route = providerRoute({ api: 'openai-responses', baseURL: 'https://model.test/v1' })

test('raw DSH profile uses canonical baseURL and refuses the derived Model DTO alias', () => {
  const profile = { displayName: 'fixture', apiKeyEnv: 'FIXTURE_API_KEY', api: 'openai-responses',
    baseURL: 'https://model.test/v1', reasoning: 'high', retryPolicy: {}, models: [] }
  assert.deepEqual(providerRoute(profile), route)
  assert.throws(() => providerRoute({ api: profile.api }), /profile_invalid/)
  assert.throws(() => providerRoute({ api: profile.api, baseUrl: profile.baseURL }), /profile_invalid/)
  assert.throws(() => providerRoute({ ...profile, baseUrl: 'https://other.test/v1' }), /profile_invalid/)
})

test('only exact provider origin and Responses pathname receives proxy; caller signal survives', async () => {
  const calls = [], records = [], dispatcher = {}, signal = new AbortController().signal
  const wrapped = createProviderFetch(route, async (...args) => { calls.push(args); return new Response('{}') },
    dispatcher, value => records.push(value), 'windows_static')
  await wrapped('https://model.test/v1/responses', { signal, method: 'POST', body: 'private prompt' })
  assert.equal(calls[0][1].dispatcher, dispatcher)
  assert.equal(calls[0][1].signal, signal)
  assert.equal(calls[0][1].redirect, 'error')
  for (const url of ['https://other.test/v1/responses', 'http://127.0.0.1:8047/v1/responses',
    'https://model.test/v1/models', 'https://model.test:8443/v1/responses']) {
    const init = { method: 'GET' }
    await wrapped(url, init)
    assert.equal(calls.at(-1)[1], init)
  }
  assert.equal(records.length, 1)
  assert.equal(records[0].proxy_source, 'windows_static')
  assert.ok(!JSON.stringify(records).includes('private prompt'))
})

test('provider redirects fail and never become another origin request', async () => {
  const calls = [], logs = []
  const wrapped = createProviderFetch(route, async (...args) => { calls.push(args); return new Response(null,
    { status: 302, headers: { location: 'https://other.test/?token=private' } }) }, {}, x => logs.push(x))
  await assert.rejects(() => wrapped('https://model.test/v1/responses'), { code: 'DSH_PROVIDER_REDIRECT_REFUSED' })
  assert.equal(calls.length, 1)
  assert.equal(calls[0][1].redirect, 'error')
  assert.ok(!JSON.stringify(logs).includes('private'))
})

test('original nested failure is preserved to SDK but diagnostics copy only allowed cause codes', async () => {
  const error = new TypeError('fetch https://model.test?key=private', { cause:
    Object.assign(new Error('token=private'), { code: 'UND_ERR_CONNECT_TIMEOUT', cause:
      Object.assign(new Error('prompt=private'), { code: 'SECRET_PRIVATE' }) }) })
  const logs = []
  const wrapped = createProviderFetch(route, async () => { throw error }, {}, x => logs.push(x))
  await assert.rejects(() => wrapped('https://model.test/v1/responses'), e => e === error)
  assert.equal(logs[0].cause[1].code, 'UND_ERR_CONNECT_TIMEOUT')
  assert.equal(logs[0].cause[2].code, null)
  assert.ok(!JSON.stringify(logs).includes('private'))
  assert.equal(safeTransportCause('private').length, 0)
})

test('direct policy adds no dispatcher; diagnostic writer failure never erases result', async () => {
  let init
  const wrapped = createProviderFetch(route, async (_input, options) => { init = options; return new Response('{}') },
    null, () => { throw new Error('fixture storage failure') })
  assert.equal((await wrapped('https://model.test/v1/responses')).status, 200)
  assert.equal(init.dispatcher, undefined)
  assert.equal(init.redirect, 'error')
})

test('fixed profile refuses HTTP, loopback, credentials, query and unsupported provider API', () => {
  for (const baseURL of ['http://model.test/v1', 'https://127.0.0.1/v1',
    'https://user:secret@model.test/v1', 'https://model.test/v1?key=private']) {
    assert.throws(() => providerRoute({ api: 'openai-responses', baseURL }), /profile_invalid/)
  }
  assert.throws(() => providerRoute({ api: 'anthropic-messages', baseURL: 'https://model.test' }), /profile_invalid/)
  assert.throws(() => validateProxy('http://user:secret@127.0.0.1:7892'), /proxy_invalid/)
})

test('Windows static HTTPS rules, bypass and HTTP-only configurations are honored', () => {
  assert.equal(windowsStaticProxy('http=127.0.0.1:7891;https=127.0.0.1:7892', '', 'model.test'), 'http://127.0.0.1:7892/')
  assert.equal(windowsStaticProxy('http=127.0.0.1:7891', '', 'model.test'), null)
  assert.equal(windowsStaticProxy('127.0.0.1:7892', '*.test;<local>', 'model.test'), null)
  assert.equal(windowsStaticProxy('127.0.0.1:7892', '<local>', 'intranet'), null)
  assert.equal(windowsStaticProxy('127.0.0.1:7892', '<local>', 'model.example'), 'http://127.0.0.1:7892/')
})

test('actual installed pinned dependency bootstrap writes policy without any fetch/connectivity claim', () => {
  const directory = mkdtempSync(resolve(tmpdir(), 'dsh-transport36-'))
  const originalFetch = globalThis.fetch
  let calls = 0
  globalThis.fetch = async () => { calls++; return new Response('{}') }
  try {
    writeFileSync(resolve(directory, 'settings.yaml'), 'llm-pi-ai:\n  providers:\n    codexai:\n      api: openai-responses\n      baseURL: https://model.test/v1\n')
    const diagnostic = resolve(directory, 'diagnostic.jsonl')
    const upstream = process.env.DSH_TEST_UPSTREAM_ROOT
      ?? resolve(import.meta.dirname, '../../../.cache/dsh-upstream/source')
    const result = bootstrapProviderTransport({ DSH_HOME: directory,
      DECISION_HUB_MODEL_TRANSPORT_UPSTREAM_ROOT: upstream,
      DECISION_HUB_MODEL_HTTP_PROXY: 'http://127.0.0.1:7892',
      DECISION_HUB_MODEL_OS_PROXY_ENABLE: '1', DECISION_HUB_MODEL_OS_PROXY_SERVER: 'invalid:bad',
      DECISION_HUB_MODEL_TRANSPORT_DIAGNOSTICS: diagnostic })
    assert.equal(result.proxy_source, 'model_env') // Explicit config does not evaluate invalid OS fallback.
    assert.equal(calls, 0)
    const policy = JSON.parse(readFileSync(diagnostic, 'utf8'))
    assert.equal(policy.connectivity, 'not_tested')
    assert.equal(policy.sdk_default_timeout_ms, 600000)
    assert.equal(policy.dependency.version, '7.28.0')
    assert.equal(policy.dependency.verification_scope, 'lock_declaration_and_loaded_entry_not_full_package_tarball')
    assert.match(policy.dependency.actual_entry_sha256, /^[a-f0-9]{64}$/)
  } finally { globalThis.fetch = originalFetch; rmSync(directory, { recursive: true, force: true }) }
})
