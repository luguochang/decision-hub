import { existsSync, mkdirSync, realpathSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, isAbsolute, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const PACKAGE_ROOT = fileURLToPath(new URL('../', import.meta.url))

export function sourceRoot() {
  let root = resolve(process.env.DECISION_HUB_TEST_SOURCE_ROOT || process.cwd())
  if (!process.env.DECISION_HUB_TEST_SOURCE_ROOT) {
    while (!existsSync(join(root, 'pyproject.toml')) && dirname(root) !== root) root = dirname(root)
  }
  const required = [
    'pyproject.toml',
    'extensions/dsh/decision-hub/src/perpetual-preparation.ts',
    'extensions/dsh/decision-hub/src/perpetual-synthesis-protocol.ts',
    'packages/contracts_ts/src/index.ts',
    'packages/kernel/decision_hub_kernel/persistence/db.py',
  ]
  const missing = required.filter(path => !existsSync(join(root, path)))
  if (missing.length) throw new Error(`Complete source checkout required; set DECISION_HUB_TEST_SOURCE_ROOT. Missing from ${root}: ${missing.join(', ')}`)
  return realpathSync(root)
}

export function outputRoot() {
  const source = sourceRoot()
  const base = resolve(process.env.DECISION_HUB_TEST_OUTPUT_ROOT || join(tmpdir(), 'decision-hub-packaged-tests'))
  const inside = relative(source, base)
  if (!inside || (!inside.startsWith('..') && !isAbsolute(inside))) throw new Error('Test outputs must be outside the source checkout')
  const output = join(base, 'historical_review_material')
  mkdirSync(join(output, 'native'), { recursive: true })
  return output
}

export function artifactPath(name) {
  const file = join(outputRoot(), name)
  mkdirSync(dirname(file), { recursive: true })
  return file
}
