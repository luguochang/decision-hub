import { isDeepStrictEqual } from 'node:util'

/** Native SDK metadata only: model text containing these fields is never provenance. */
const SNAPSHOT_PREFIX = 'Current runtime context. This snapshot supersedes earlier runtime-context snapshots.\n\n'
const SECTION_NAMES = new Set(['sandbox:policy', 'approval:policy', 'subagent:delegation'])
function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
}
function exactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key))
}
function exactText(content: unknown, expected: string): boolean {
  if (!Array.isArray(content) || content.length !== 1) return false
  const block = record(content[0])
  return block !== null && exactKeys(block, ['type', 'text']) && block.type === 'text' && block.text === expected
}
function officialSnapshot(data: Record<string, unknown>): boolean {
  if (!exactKeys(data, ['content', 'source', 'role', 'id']) || data.role !== 'user'
    || typeof data.id !== 'string' || !data.id.trim()) return false
  const source = record(data.source)
  if (!source || !exactKeys(source, ['kind', 'plugin', 'form', 'sections']) || source.kind !== 'plugin'
    || source.plugin !== '@deepseek-ai/dsh-system-prompt' || source.form !== 'snapshot'
    || !Array.isArray(source.sections) || source.sections.length === 0) return false
  const names = new Set<string>(), texts: string[] = []
  for (const value of source.sections) {
    const section = record(value)
    if (!section || !exactKeys(section, ['name', 'text']) || typeof section.name !== 'string'
      || !SECTION_NAMES.has(section.name) || names.has(section.name) || typeof section.text !== 'string' || section.text.length === 0) return false
    names.add(section.name)
    texts.push(section.text)
  }
  const body = texts.join('\n\n')
  return body.length > 0 && exactText(data.content, SNAPSHOT_PREFIX + body)
}

/** Unique exact product prompt, optionally followed by one official runtime snapshot.
 * Callers retain and hash the complete native transcript, including the snapshot.
 */
export function hasExactReviewerPrompt(events: readonly unknown[], expectedPrompt: string): boolean {
  let productIndex = -1, snapshotIndex = -1
  const assistantIndex = events.findIndex(event => record(event)?.type === 'assistant/message')
  for (const [index, event] of events.entries()) {
    const row = record(event)
    if (row?.type !== 'user/message') continue
    const data = record(row.data)
    if (!data) return false
    const source = record(data.source)
    if (source?.kind === 'plugin') {
      if (snapshotIndex !== -1 || !officialSnapshot(data)) return false
      snapshotIndex = index
      continue
    }
    const message = record(data.message) ?? data
    if (message.source !== undefined && data.source !== undefined && !isDeepStrictEqual(message.source, data.source)) return false
    const productSource = message.source ?? data.source
    if (productIndex !== -1 || (productSource !== undefined && record(productSource)?.kind !== 'user')) return false
    if (!exactText(message.content, expectedPrompt)) return false
    productIndex = index
  }
  return productIndex !== -1 && (snapshotIndex === -1
    || (snapshotIndex > productIndex && assistantIndex > snapshotIndex))
}
