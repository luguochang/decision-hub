// Controlled existing preparation fixture only; no real R4 catalog or draft payload.
import {readFileSync} from 'node:fs'
import {expect,it} from 'vitest'
import {PERPETUAL_REVIEW_SERVER_ROLES,bodyHash,canonicalJson,validatePerpetualReviewOriginals} from '../src/perpetual-synthesis-protocol.js'
import {preparePerpetualSynthesis} from '../src/perpetual-preparation.js'
const roles=['positioning_conditional','macro_liquidity_context'] as const
const required=['instrument_contract','execution_profile','comparison_method','cost_assumptions','cost_policy','close_window','candidate_target','anchor_rule','allowed_domain_policy','invalidation_policy','settings_revision','account_snapshot','position_context','utility_policy','policies']
function fixture(){const {draft,options}=JSON.parse(readFileSync(new URL('./fixtures/perpetual-preparation.json',import.meta.url),'utf8'));return{candidate:preparePerpetualSynthesis(draft,options).candidate,catalog:options.review_originals}}
function optional(role:string,tag='controlled'){
 const original_ref={ref:'controlled-fixture:optional:'+role,hash:'a'.repeat(64)}
 const body={schema_version:'perpetual-optional-research-original.v1',parent_ref:original_ref,child_path:'/'+role,[role]:{fixture:tag,status:'unavailable',canonical_decimal_text:'0.000170',finite_number:0.4374,zero:0,tail:null,qualified:false}}
 return{source_kind:'server_material' as const,role,original_ref,source_ref:{ref:'controlled-fixture:server_material:'+role+':'+tag,hash:bodyHash(body)},body_json:canonicalJson(body)}
}
it('historical catalog without either new optional role remains valid',()=>{const f=fixture();expect(validatePerpetualReviewOriginals(f.candidate,f.catalog)).toEqual(f.catalog)})
it.each(roles)('accepts the exact %s role alone with all original guards',role=>{const f=fixture();f.catalog.originals.push(optional(role));expect(validatePerpetualReviewOriginals(f.candidate,f.catalog)).toEqual(f.catalog)})
it('accepts both exact optional roles without rewriting decimal transport or bodies',()=>{const f=fixture();for(const role of roles)f.catalog.originals.push(optional(role));const before=JSON.stringify(f.catalog);expect(validatePerpetualReviewOriginals(f.candidate,f.catalog)).toEqual(f.catalog);expect(JSON.stringify(f.catalog)).toBe(before)})
it('does not make either optional role mandatory or change the fifteen required roles',()=>{expect(PERPETUAL_REVIEW_SERVER_ROLES).toEqual(required);for(const role of roles)expect(PERPETUAL_REVIEW_SERVER_ROLES).not.toContain(role)})
it.each(['unrelated_optional_role','positioning_conditional_extra','macro_liquidity_context_extra'])('still rejects unknown server role %s',role=>{const f=fixture();f.catalog.originals.push(optional(role));expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_required_original_missing')})
it('still rejects a duplicate original source identity',()=>{const f=fixture();f.catalog.originals.push(structuredClone(f.catalog.originals[0]));expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_original_body_mismatch')})
it.each(roles)('still rejects a duplicated %s role with distinct body/source identities',role=>{const f=fixture();f.catalog.originals.push(optional(role,'one'),optional(role,'two'));expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_required_original_missing')})
it.each(['body_tamper','hash_tamper','noncanonical_json'] as const)('still rejects %s for an accepted optional role',attack=>{
 const f=fixture(),row=optional('positioning_conditional');f.catalog.originals.push(row)
 if(attack==='body_tamper'){const body=JSON.parse(row.body_json);body.positioning_conditional.qualified=true;row.body_json=canonicalJson(body)}
 if(attack==='hash_tamper')row.source_ref.hash='0'.repeat(64)
 if(attack==='noncanonical_json')row.body_json=' '+row.body_json
 expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_original_body_mismatch')
})
it('still rejects a missing mandatory original',()=>{const f=fixture();f.catalog.originals=f.catalog.originals.filter((r:any)=>r.role!=='instrument_contract');expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_required_original_missing')})
it('still rejects a required reference absent from the complete catalog',()=>{const f=fixture();expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog,[{ref:'missing-required-original',hash:'f'.repeat(64)}])).toThrow('decision_hub_perpetual_analysis_original_unavailable')})
it('keeps an explicitly cited optional original subject to the required-ref gate',()=>{
 const f=fixture(),row=optional('macro_liquidity_context');f.catalog.originals.push(row)
 expect(validatePerpetualReviewOriginals(f.candidate,f.catalog,[row.source_ref])).toEqual(f.catalog)
 f.catalog.originals.pop();expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog,[row.source_ref])).toThrow('decision_hub_perpetual_analysis_original_unavailable')
})
it('keeps the 640000 total byte limit even for otherwise valid optional rows',()=>{
 const f=fixture();for(const role of roles)f.catalog.originals.push(optional(role));for(const row of [f.catalog.originals[0],f.catalog.originals[1],...f.catalog.originals.slice(-2)]){const body=JSON.parse(row.body_json);body.controlled_padding='x'.repeat(170000);row.body_json=canonicalJson(body);row.source_ref.hash=bodyHash(body)}
 expect(Buffer.byteLength(canonicalJson(f.catalog),'utf8')).toBeGreaterThan(640000)
 expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_originals_oversized')
})
it('does not canonicalize a noncanonical numeric lexeme to manufacture validity',()=>{
 const f=fixture(),row=optional('positioning_conditional');row.body_json=row.body_json.replace('"zero":0','"zero":0.0');row.source_ref.hash=bodyHash(JSON.parse(row.body_json));f.catalog.originals.push(row)
 expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_original_body_mismatch')
})
