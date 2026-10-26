import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { join, normalize } from 'node:path'
import { artifactPath, PACKAGE_ROOT, sourceRoot } from './harness/paths.mjs'

const source = sourceRoot()
const productFiles = new Set([
  join(source, 'extensions/dsh/decision-hub/src/perpetual-preparation.ts'),
  join(source, 'extensions/dsh/decision-hub/src/perpetual-synthesis-protocol.ts'),
  join(source, 'packages/contracts_ts/src/index.ts'),
].map(normalize))
const imports = new Map<string, {path: string; sha256: string}>()

export default {
  root: PACKAGE_ROOT,
  cacheDir: artifactPath('vite-cache'),
  resolve: { alias: {
    '@main/preparation': join(source, 'extensions/dsh/decision-hub/src/perpetual-preparation.ts'),
    '@main/protocol': join(source, 'extensions/dsh/decision-hub/src/perpetual-synthesis-protocol.ts'),
    '@decision-hub/contracts-ts': join(source, 'packages/contracts_ts/src/index.ts'),
    'vitest': join(source, 'extensions/dsh/decision-hub/node_modules/vitest/dist/index.js'),
  } },
  plugins: [{
    name: 'record-real-product-test-imports',
    enforce: 'pre' as const,
    load(id: string) {
      const path = normalize(id.split('?')[0]!)
      if (productFiles.has(path)) {
        imports.set(path, {path, sha256: createHash('sha256').update(readFileSync(path)).digest('hex')})
        writeFileSync(artifactPath('native/imports-source.json'), JSON.stringify({sourceRoot: source,
          imports: [...imports.values()]}, null, 2))
      }
      return null
    },
  }],
  test: { environment: 'node', include: ['tests/*.spec.ts'], pool: 'threads',
    poolOptions: { threads: { singleThread: true } } },
}
