import { readFileSync, writeFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { preparePerpetualSynthesis } from '@main/preparation'
import { buildPerpetualReviewerPrompt } from '@main/protocol'
import { artifactPath, PACKAGE_ROOT } from '../harness/paths.mjs'

it('preserves one complete typed body through the unchanged Host selector within its existing prompt cap', () => {
  // Structural/capacity fixture only; this deliberately grants no temporal,
  // research, financial or live-Run qualification to the synthetic packet.
  const root = PACKAGE_ROOT
  const catalog = JSON.parse(readFileSync(artifactPath('projected-catalog.json'), 'utf8'))
  const row = catalog.originals.find((item: any) => JSON.parse(item.body_json).historical_originals_v1)
  const fixture = JSON.parse(readFileSync(root + 'fixtures/perpetual-preparation.json', 'utf8'))
  fixture.options.review_originals.originals.push(row)
  fixture.draft.assumptions[0].evidence_refs.push(row.original_ref)
  const prepared = preparePerpetualSynthesis(fixture.draft, fixture.options)
  const prompt = buildPerpetualReviewerPrompt(prepared.review_request, '', fixture.options.requested_at,
    fixture.options.review_originals, prepared.assumptions)
  const lines = prompt.split('\n')
  const selected = JSON.parse(lines[lines.indexOf('BEGIN_AUTHENTICATED_REVIEW_ORIGINALS_JSON') + 1]!)
  const copies = selected.originals.filter((item: any) => JSON.parse(item.body_json).historical_originals_v1)
  expect(copies).toHaveLength(1)
  expect(copies[0].body_json).toBe(row.body_json)
  const material = JSON.parse(copies[0].body_json).historical_originals_v1
  expect(material.raw_body_utf8).toBe(readFileSync(root + 'fixtures/raw90.json', 'utf8'))
  expect(material.source_window.row_count).toBe(90)
  expect(material.selected_rows).toHaveLength(60)
  const findings = JSON.parse(lines[lines.indexOf('FINDINGS_FIXED_FIELDS_JSON') + 1]!)
  expect(Object.values(findings.report_assessment).map((check: any) => check.status))
    .toEqual(['incomplete', 'incomplete', 'incomplete', 'incomplete'])
  const catalogBytes = Buffer.byteLength(JSON.stringify(selected), 'utf8')
  const promptBytes = Buffer.byteLength(prompt, 'utf8')
  expect(catalogBytes).toBeLessThan(640_000)
  expect(promptBytes).toBeLessThan(800_000)
  writeFileSync(artifactPath('native/capacity.json'), JSON.stringify({catalogBytes, promptBytes,
    materialCopies: copies.length, rawBytes: Buffer.byteLength(material.raw_body_utf8, 'utf8')}, null, 2))
})

it('preserves the recorded event reviewer prompt when the fresh guard preserves the catalog', () => {
  const root = PACKAGE_ROOT
  const fixture = JSON.parse(readFileSync(root + 'fixtures/native-event-fixture.json', 'utf8'))
  const before = JSON.parse(readFileSync(artifactPath('peer-event-old-catalog.json'), 'utf8'))
  const after = JSON.parse(readFileSync(artifactPath('peer-event-new-catalog.json'), 'utf8'))
  const oldOptions = {...fixture.options, review_originals: before}
  const newOptions = {...fixture.options, review_originals: after}
  const oldPrepared = preparePerpetualSynthesis(fixture.draft, oldOptions)
  const newPrepared = preparePerpetualSynthesis(fixture.draft, newOptions)
  const baseline = buildPerpetualReviewerPrompt(oldPrepared.review_request, '', oldOptions.requested_at,
    oldOptions.review_originals, oldPrepared.assumptions)
  const prompt = buildPerpetualReviewerPrompt(newPrepared.review_request, '', newOptions.requested_at,
    newOptions.review_originals, newPrepared.assumptions)
  expect(after).toEqual(before)
  expect(prompt).toBe(baseline)
  expect(Buffer.byteLength(prompt, 'utf8')).toBeLessThan(800_000)
  writeFileSync(artifactPath('native/event-equality.json'), JSON.stringify({equal: true,
    bytes: Buffer.byteLength(prompt, 'utf8'), catalogBytes: Buffer.byteLength(JSON.stringify(after), 'utf8')}, null, 2))
})
