import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { resolve, sep } from 'node:path'
import { pathToFileURL } from 'node:url'

const [modulePath, temporaryRoot, serializedEnv, mode = 'success'] = process.argv.slice(2)
const directory = mkdtempSync(resolve(temporaryRoot, 'policy-'))
const diagnostic = resolve(directory, 'diagnostic.jsonl')
const calls = []
const signal = new AbortController().signal
const unmatchedInit = { method: 'GET' }
const transportError = Object.assign(new TypeError('fixture transport failure'), {
  cause: Object.assign(new Error('fixture reset'), { code: 'ECONNRESET' }),
})
globalThis.fetch = async (input, init) => {
  calls.push({ url: String(input), dispatcher: init?.dispatcher?.constructor.name ?? null,
    redirect: init?.redirect ?? null, signalRetained: init?.signal === signal,
    initRetained: init === unmatchedInit })
  if (mode === 'failure') throw transportError
  return new Response('{}', { status: mode === 'redirect' ? 302 : 200 })
}
try {
  writeFileSync(resolve(directory, 'settings.yaml'),
    'llm-pi-ai:\n  providers:\n    codexai:\n      api: openai-responses\n      baseURL: https://model.test/v1\n')
  const { bootstrapProviderTransport } = await import(pathToFileURL(modulePath).href)
  const result = bootstrapProviderTransport({ ...JSON.parse(serializedEnv), DSH_HOME: directory,
    DECISION_HUB_MODEL_TRANSPORT_DIAGNOSTICS: diagnostic })
  let requestError = null
  try { await globalThis.fetch('https://model.test/v1/responses', { method: 'POST', signal }) }
  catch (error) { requestError = { sameError: error === transportError, code: error.code ?? null } }
  if (mode === 'success') {
    for (const url of ['https://other.test/v1/responses', 'https://model.test/v1/models',
      'http://127.0.0.1:8047/v1/responses']) await globalThis.fetch(url, unmatchedInit)
  }
  const records = readFileSync(diagnostic, 'utf8').trim().split(/\r?\n/).map(JSON.parse)
  process.stdout.write(JSON.stringify({ result, requestError, calls, records }))
} catch (error) {
  process.stdout.write(JSON.stringify({ error: { name: error.name, message: error.message }, calls }))
} finally {
  if (!directory.startsWith(resolve(temporaryRoot) + sep)) throw new Error('fixture_cleanup_outside_root')
  rmSync(directory, { recursive: true, force: true })
}
