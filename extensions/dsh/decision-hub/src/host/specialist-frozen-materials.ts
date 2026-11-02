import { createHash } from 'node:crypto';
import { decisionReviewOriginalsV1Schema, type DecisionReviewOriginalsV1 } from '@decision-hub/contracts-ts';
import { nativeCensusCanonical } from './native-conversation-census.js';
import { PERPETUAL_REVIEW_SERVER_ROLES } from '../perpetual-synthesis-protocol.js';
import { HubClientError } from './hub-client.js';
import { parseCanonicalOptionalOriginal, optionalOriginalTextHash } from './python-canonical-optional-original.js';
export const specialistRoles = ['macro_liquidity_context', 'positioning_conditional'] as const;
export type SpecialistMaterialRole = typeof specialistRoles[number];
export type SpecialistOriginal = DecisionReviewOriginalsV1['originals'][number] & {
    readonly role: SpecialistMaterialRole;
};
export type SpecialistIdentity = {
    readonly runId: string;
    readonly requestHash: string;
};
export const specialistHash = (value: unknown) => createHash('sha256').update(nativeCensusCanonical(value)).digest('hex');
export const specialistTextHash = (value: string) => createHash('sha256').update(value, 'utf8').digest('hex');
export function specialistInvalid(): never { throw new HubClientError('research_provider_native_context_invalid', false); }
/** UTF-8 bytes of only the new serialized material attachments, including envelopes. */
export function assertSpecialistMaterialBudget(materials: unknown): void {
    if (Buffer.byteLength(nativeCensusCanonical(materials), 'utf8') > 256000)
        return specialistInvalid();
}
const knownServerRoles = [...PERPETUAL_REVIEW_SERVER_ROLES, ...specialistRoles, 'event_agenda', 'input_binding',
    'direction_base_rate', 'event_scenario_source_rules', 'event_scenario_plan', 'event_scenario_method'];
function record(value: unknown): Record<string, unknown> {
    if (value === null || typeof value !== 'object' || Array.isArray(value))
        return specialistInvalid();
    return value as Record<string, unknown>;
}
function stamp(value: string): number {
    if (!/(?:Z|[+-]\d{2}:\d{2})$/.test(value) || !Number.isFinite(Date.parse(value)))
        return specialistInvalid();
    return Date.parse(value);
}
function verifyOptional(row: DecisionReviewOriginalsV1['originals'][number], body: Record<string, unknown>): SpecialistOriginal {
    const role = row.role as SpecialistMaterialRole;
    if (nativeCensusCanonical(Object.keys(body).sort()) !== nativeCensusCanonical(['schema_version', 'parent_ref', 'child_path', role].sort())
        || body.schema_version !== 'perpetual-optional-research-original.v1' || body.child_path !== '/' + role
        || row.original_ref === null || nativeCensusCanonical(body.parent_ref) !== nativeCensusCanonical(row.original_ref)
        || row.source_ref.ref !== 'review-original:server_material:' + role)
        return specialistInvalid();
    return row as SpecialistOriginal;
}
/** Read the existing frozen originals; this performs no acquisition or permission change. */
export function readSpecialistFrozenMaterials(raw: unknown, identity: SpecialistIdentity, cutoffAt: string): readonly SpecialistOriginal[] {
    const catalog = decisionReviewOriginalsV1Schema.parse(raw);
    stamp(catalog.as_of);
    stamp(cutoffAt);
    if (catalog.run_id !== identity.runId || catalog.request_hash !== identity.requestHash
        || Buffer.byteLength(nativeCensusCanonical(catalog), 'utf8') > 640000)
        return specialistInvalid();
    const refs = new Set<string>(), server = new Set<string>(), selected: SpecialistOriginal[] = [];
    for (const row of catalog.originals) {
        const key = nativeCensusCanonical(row.source_ref);
        const optional = row.source_kind === 'server_material' && specialistRoles.some(role => role === row.role);
        const body: unknown = optional ? parseCanonicalOptionalOriginal(row.body_json) : JSON.parse(row.body_json);
        const valid = optional ? row.source_ref.hash === optionalOriginalTextHash(row.body_json)
            : row.body_json === nativeCensusCanonical(body) && row.source_ref.hash === specialistHash(body);
        if (refs.has(key) || !valid)
            return specialistInvalid();
        refs.add(key);
        if (row.source_kind !== 'server_material')
            continue;
        if (server.has(row.role) || !knownServerRoles.includes(row.role))
            return specialistInvalid();
        server.add(row.role);
        if (specialistRoles.some(role => role === row.role))
            selected.push(verifyOptional(row, record(body)));
    }
    if (PERPETUAL_REVIEW_SERVER_ROLES.some(role => !server.has(role)) || selected.length !== 2
        || Buffer.byteLength(nativeCensusCanonical(selected), 'utf8') > 256000)
        return specialistInvalid();
    return selected.sort((a, b) => a.role.localeCompare(b.role));
}
export function readSpecialistTargetOriginals(raw: unknown, identity: SpecialistIdentity, cutoffAt: string): readonly DecisionReviewOriginalsV1['originals'][number][] {
    readSpecialistFrozenMaterials(raw, identity, cutoffAt);
    const catalog = decisionReviewOriginalsV1Schema.parse(raw);
    const targets = catalog.originals.filter(row => row.source_kind === 'server_material'
        && (row.role === 'candidate_target' || row.role === 'anchor_rule'));
    if (targets.length !== 2)
        return specialistInvalid();
    return targets;
}
