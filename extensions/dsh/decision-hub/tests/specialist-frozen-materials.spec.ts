import { describe, expect, it } from 'vitest';
import { createHash } from 'node:crypto';
import { readSpecialistFrozenMaterials, specialistRoles } from '../src/host/specialist-frozen-materials.js';
const canonical = (value: unknown): string => JSON.stringify(value, (_key, item) => item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b))) : item);
const hash = (value: unknown) => createHash('sha256').update(canonical(value)).digest('hex');
const identity = { runId: 'run-specialists', requestHash: 'a'.repeat(64) };
const cutoff = '2026-11-01T23:00:00Z';
const required = ['instrument_contract', 'execution_profile', 'comparison_method', 'cost_assumptions', 'cost_policy', 'close_window', 'candidate_target', 'anchor_rule', 'allowed_domain_policy', 'invalidation_policy', 'settings_revision', 'account_snapshot', 'position_context', 'utility_policy', 'policies'];
function row(role: string, optional = false) {
    const parent = { ref: 'frozen-' + role, hash: 'b'.repeat(64) };
    const body = optional ? { schema_version: 'perpetual-optional-research-original.v1', parent_ref: parent,
        child_path: '/' + role, [role]: { as_of: cutoff, unknown: null, future_event_time: '2026-12-01T00:00:00Z' } } : { role };
    return { source_kind: 'server_material', role, source_ref: { ref: 'review-original:server_material:' + role, hash: hash(body) },
        original_ref: optional ? parent : null, body_json: canonical(body) };
}
function fixture() {
    return { schema_version: 'decision-review-originals.v1', run_id: identity.runId,
        request_hash: identity.requestHash, as_of: cutoff, originals: [...required.map(value => row(value)), ...specialistRoles.map(value => row(value, true))] };
}
describe('original specialist catalog, prepared NOT_RUN', () => {
    it('retains the exact two original rows and allows future event dates', () => {
        const catalog = fixture(), value = readSpecialistFrozenMaterials(catalog, identity, cutoff);
        expect(value.map(item => item.role)).toEqual(['macro_liquidity_context', 'positioning_conditional']);
        for (const item of value)
            expect(item).toEqual(catalog.originals.find(original => original.role === item.role));
    });
    it.each(['run_id', 'request_hash'] as const)('rejects catalog identity mismatch %s', key => {
        const catalog = fixture();
        catalog[key] = 'other';
        expect(() => readSpecialistFrozenMaterials(catalog, identity, cutoff)).toThrow();
    });
    it('rejects duplicate source and duplicate role', () => {
        const catalog = fixture();
        catalog.originals.push(catalog.originals.at(-1)!);
        expect(() => readSpecialistFrozenMaterials(catalog, identity, cutoff)).toThrow();
    });
    it('rejects edited body and noncanonical bytes', () => {
        const catalog = fixture();
        catalog.originals.at(-1)!.body_json += ' ';
        expect(() => readSpecialistFrozenMaterials(catalog, identity, cutoff)).toThrow();
    });
    it('rejects a rehashed wrong wrapper path', () => {
        const catalog = fixture(), item = catalog.originals.at(-1)!, body = JSON.parse(item.body_json);
        body.child_path = '/other';
        item.body_json = canonical(body);
        item.source_ref.hash = hash(body);
        expect(() => readSpecialistFrozenMaterials(catalog, identity, cutoff)).toThrow();
    });
    it('rejects a changed wrapper parent even with valid body hash', () => {
        const catalog = fixture(), item = catalog.originals.at(-1)!, body = JSON.parse(item.body_json);
        body.parent_ref.hash = 'c'.repeat(64);
        item.body_json = canonical(body);
        item.source_ref.hash = hash(body);
        expect(() => readSpecialistFrozenMaterials(catalog, identity, cutoff)).toThrow();
    });
    it('rejects missing mandatory original and catalog beyond original 640000 limit', () => {
        const catalog = fixture();
        catalog.originals.shift();
        expect(() => readSpecialistFrozenMaterials(catalog, identity, cutoff)).toThrow();
        const large = fixture(), item = large.originals[0]!;
        item.body_json = canonical({ content: 'x'.repeat(640000) });
        item.source_ref.hash = hash(JSON.parse(item.body_json));
        expect(() => readSpecialistFrozenMaterials(large, identity, cutoff)).toThrow();
    });
});
