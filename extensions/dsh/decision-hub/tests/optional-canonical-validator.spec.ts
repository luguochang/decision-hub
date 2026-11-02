import {createHash} from 'node:crypto'
import {readFileSync} from 'node:fs'
import {expect,it} from 'vitest'
import {preparePerpetualSynthesis} from '../src/perpetual-preparation.js'
import {canonicalJson,validatePerpetualReviewOriginals} from '../src/perpetual-synthesis-protocol.js'
const privateCatalog={originals:JSON.parse(readFileSync(new URL('./fixtures/python-canonical-optional-rows.json',import.meta.url),'utf8'))}
function fixture(){const {draft,options}=JSON.parse(readFileSync(new URL('./fixtures/perpetual-preparation.json',import.meta.url),'utf8'));return{candidate:preparePerpetualSynthesis(draft,options).candidate,catalog:options.review_originals}}
it('accepts the controlled Python scientific-number optional original without changing bytes or hash',()=>{
 const f=fixture();const row=privateCatalog.originals.find((value:any)=>value.role==='positioning_conditional');
 expect(row.body_json).toContain('1.794e-05');const before=JSON.stringify(row);f.catalog.originals.push(structuredClone(row));
 expect(validatePerpetualReviewOriginals(f.candidate,f.catalog)).toEqual(f.catalog);expect(JSON.stringify(row)).toBe(before)
})
it('retains the legacy mandatory validator and ordinary catalogs',()=>{const f=fixture();expect(validatePerpetualReviewOriginals(f.candidate,f.catalog)).toEqual(f.catalog)})

it.each(['fixed_float','upper_exponent','raw_hash_tamper'])('still rejects a changed optional body: %s',attack=>{
 const f=fixture();const row=structuredClone(privateCatalog.originals.find((value:any)=>value.role==='positioning_conditional'));
 if(attack==='fixed_float')row.body_json=row.body_json.replace('1.794e-05','0.00001794');
 if(attack==='upper_exponent')row.body_json=row.body_json.replace('1.794e-05','1.794E-05');
 if(attack==='raw_hash_tamper')row.body_json=row.body_json.replace('1.794e-05','1.795e-05');
 if(attack!=='raw_hash_tamper')row.source_ref.hash=createHash('sha256').update(row.body_json,'utf8').digest('hex');
 f.catalog.originals.push(row);expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_original_body_mismatch')
})
it('does not apply optional canonical syntax to a mandatory server role',()=>{
 const f=fixture();const row=f.catalog.originals[0];row.body_json='{"source_metric":1.794e-05}';
 // Deliberately recompute only the raw hash: the unchanged mandatory JS canonical gate must reject.
 row.source_ref.hash=createHash('sha256').update(row.body_json,'utf8').digest('hex');
 expect(()=>validatePerpetualReviewOriginals(f.candidate,f.catalog)).toThrow('decision_hub_perpetual_review_original_body_mismatch')
})
