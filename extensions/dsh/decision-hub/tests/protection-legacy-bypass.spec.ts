import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import { preparePerpetualSynthesis } from '../src/perpetual-preparation.js'
import { bodyHash, canonicalJson } from '../src/perpetual-synthesis-protocol.js'
import { createSynthesisToolDefinition } from '../src/synthesis-tool.js'
import { createFrozenReviewerToolDefinition } from '../src/reviewer-tool.js'
import { registerSynthesisReviewContext, readQualifiedReviewerContext } from '../src/final-review-gate.js'
import { deterministicIds } from '../src/host/session-correlation.js'

const REQUIRED='decision_hub_final_review_required'
const PREPARE_REQUIRED='decision_hub_perpetual_protection_prepare_required'
const fixture=()=>JSON.parse(readFileSync(new URL('./fixtures/perpetual-preparation.json',import.meta.url),'utf8'))
function activate(value:any) {
 const binding=value.options.binding,row=value.options.review_originals.originals.find((r:any)=>r.source_kind==='server_material'&&r.role==='policies')
 const policies=JSON.parse(row.body_json),body={schema_version:'perpetual-protection-prepare-policy.v1',scope:'ordinary_open',declaration_codec:'perpetual-protection-declaration.v1',instrument_id:binding.context.instrument_id,instrument_ref:binding.context.instrument_ref,task_target_ref:binding.candidate_target_ref,permitted_reference_price_types:['trade']}
 policies.prepare_protection_policy={body,ref:{ref:'decision-policy:prepare_protection_policy.v1',hash:bodyHash(body)}}
 row.body_json=canonicalJson(policies);row.source_ref.hash=bodyHash(policies)
 return value
}
function complete(value:any) {
 const body={schema_version:'controlled-instrument.v1',instrument_id:value.options.binding.context.instrument_id}
 value.options.review_originals.originals.push({source_ref:{ref:'controlled:instrument',hash:bodyHash(body)},original_ref:value.options.binding.context.instrument_ref,source_kind:'run_evidence',role:'controlled_instrument',body_json:canonicalJson(body)})
 const binding=value.options.binding,source=value.options.review_originals.originals[0].source_ref
 for(const candidate of value.draft.candidates.filter((c:any)=>c.action==='open')) {
  const old=value.draft.assumptions.find((a:any)=>a.assumption_id===candidate.exit_ref.local_id)
  const assumption={...structuredClone(old),assumption_id:old.assumption_id+':'+candidate.candidate_id}
  value.draft.assumptions.push(assumption);candidate.exit_ref={local_id:assumption.assumption_id}
  assumption.statement=canonicalJson({schema_version:'perpetual-protection-declaration.v1',candidate_id:candidate.candidate_id,instrument_id:binding.context.instrument_id,instrument_ref:binding.context.instrument_ref,
   reference:{price_type:'trade',evidence_ref:source,value:'100',provider_observed_at:value.options.requested_at,received_at:value.options.requested_at,declared_max_age_seconds:73,age_rationale:'Controlled author assumption.'},
   stop_loss:'90',take_profit:'110',distances:{stop_loss_fraction:'0.01',take_profit_fraction:'0.02',rationale:'Controlled authored distances, not economic qualification.',basis_refs:[source]},narrative:'Controlled declaration only.'})
  assumption.evidence_refs=[source,binding.context.instrument_ref]
 }
 return value
}
function state(value:any,args:any,mode:'live'|'replay'='live') {
 const catalog=value.options.review_originals,binding={runId:catalog.run_id,requestHash:catalog.request_hash,generation:1,...deterministicIds(catalog.run_id,catalog.request_hash,1)}
 const at=Date.parse(value.options.requested_at)
 const context:any={binding,perpetualBinding:value.options.binding,perpetualReviewOriginals:catalog,admittedEvidence:[],
  request:{run_id:catalog.run_id,request_id:value.options.request_id,input_evidence:[],allowed_capabilities:[],output_schema_ref:'decision_product_v2.schema.yaml#/$defs/research_decision_synthesis_v2',execution_mode:mode,pit_cutoff_at:value.options.requested_at,execution_budget:{max_subagents:4}},
  events:[{seq:1,time:at,type:'user/message',data:{source:{kind:'user',rpcId:binding.requestId}}}]}
 const exec=(callId:string)=>({agent:{id:binding.sessionId},callId,signal:new AbortController().signal} as never)
 const call=(id:string,name:string,input:any)=>context.events.push({seq:context.events.length+1,time:at+context.events.length*1000,type:'tool/call',data:{callId:id,name,arguments:input}})
 const result=(id:string,payload:any,error=false)=>context.events.push({seq:context.events.length+1,time:at+context.events.length*1000,type:'tool/result',
  data:error?{message:{content:[{type:'tool-result',toolCallId:id,isError:true,content:[{type:'text',text:payload}]}]}}:{callId:id,value:payload}})
 const providerInput=vi.fn(async()=>undefined),tool=createSynthesisToolDefinition({reviewContext:async()=>context,providerInput})
 const start=vi.fn(async(_provider:string,request:any):Promise<any>=>{
  const prompt=request.prompt[0].text,lines=prompt.split('\n')
  const authorization=JSON.parse(lines[lines.indexOf('AUTHORIZATION_FIXED_FIELDS_JSON')+1]);authorization.verdict='approved'
  const findings=JSON.parse(lines[lines.indexOf('FINDINGS_FIXED_FIELDS_JSON')+1]);findings.summary='Controlled independent witness.'
  const output=[{type:'text',text:JSON.stringify([authorization,findings])}]
  const events=[{seq:0,time:at+1000,type:'user/message',data:{source:{kind:'user'},content:[{type:'text',text:prompt}]}},
   {seq:1,time:at+1001,type:'assistant/message',data:{message:{content:output}}},{seq:2,time:at+1002,type:'turn/end',data:{reason:{kind:'completed'}}}]
  return {id:'controlled-independent-child',localAgent:{id:'controlled-independent-child',session:{header:{parentSession:binding.sessionId},events}},result:Promise.resolve({stopReason:'completed',output}),dispose:async()=>{}}
 })
 const root={},dispose=registerSynthesisReviewContext(root,async()=>context,async()=>context)
 const reviewer=createFrozenReviewerToolDefinition({provider:'spawn',toolName:'subagent_reviewer',backgroundMode:'one-shot',persona:'reviewer',toolFilter:{allow:[]},maxDepth:1},{root,readQualified:readQualifiedReviewerContext,start})
 const review=async()=>{call('review','subagent_reviewer',{});return reviewer.execute({description:'Controlled independent boundary witness',prompt:'ignored',run_in_background:false},exec('review'))}
 return {value,args,context,exec,call,result,tool,providerInput,start,dispose,review}
}
function legacy(active:boolean,mode:'live'|'replay'='live',only?:'no_change'|'hold') {
 const value=fixture()
 if(only) {
  const candidate=value.draft.candidates.find((c:any)=>c.action==='no_change')
  value.draft.candidates=[candidate]
  if(only==='hold'){candidate.position_branch='long';candidate.target_side='long'}
 }
 const normalized=preparePerpetualSynthesis(value.draft,value.options)
 if(active)activate(value)
 return state(value,{candidate:normalized.candidate,review_request:normalized.review_request},mode)
}
async function submit(value:ReturnType<typeof state>,id='legacy') {
 value.call(id,'decision_hub_synthesis_submit',value.args)
 try {const result=await value.tool.execute(value.args,value.exec(id));value.result(id,result);return {error:null,result}}
 catch(error){const message=error instanceof Error?error.message:String(error);value.result(id,message,true);return {error:message,result:null}}
}
async function attemptReview(value:ReturnType<typeof state>) {
 try{return {result:await value.review(),error:null}}
 catch(error){return {result:null,error:error instanceof Error?error.message:String(error)}}
}
describe('frozen policy legacy full-packet bypass',()=>{
 it('requires prepare on the live new-policy full-packet tool path before any reviewer child',async()=>{
  const value=legacy(true)
  try{
   const submitted=await submit(value),reviewed=await attemptReview(value)
   console.info('LIVE_LEGACY_WITNESS '+JSON.stringify({submission_error:submitted.error,reviewer_error:reviewed.error,start_child_count:value.start.mock.calls.length,provider_input_count:value.providerInput.mock.calls.length}))
   expect(submitted.error).toBe(PREPARE_REQUIRED)
   expect(value.providerInput).toHaveBeenCalledTimes(1)
   expect(reviewed.error).toContain('qualified_freeze_required')
   expect(value.start).not.toHaveBeenCalled()
  }finally{value.dispose()}
 })
 it('rejects reconstruction of a recorded required-review legacy freeze under the policy',async()=>{
  const value=legacy(true)
  try{
   value.call('legacy','decision_hub_synthesis_submit',value.args);value.result('legacy',REQUIRED,true)
   const reviewed=await attemptReview(value)
   console.info('HISTORY_REQUIRED_LEGACY_WITNESS '+JSON.stringify({reviewer_error:reviewed.error,start_child_count:value.start.mock.calls.length}))
   expect(reviewed.error).toContain('qualified_freeze_required');expect(value.start).not.toHaveBeenCalled()
  }finally{value.dispose()}
 })
 it('rejects reconstruction of a successful recorded legacy full-packet result under the policy',async()=>{
  const value=legacy(false)
  try{
   expect((await submit(value)).error).toBe(REQUIRED)
   const accepted=await submit(value,'legacy-repeat')
   expect(accepted.error).toBeNull()
   expect((accepted.result as any).schema_version).toBe('decision-hub-synthesis-tool-result.v3')
   const user=value.context.events[0],source=value.context.events[1]
   value.context.events=[user,source]
   value.result('legacy',accepted.result)
   activate(value.value)
   const reviewed=await attemptReview(value)
   console.info('HISTORY_SUCCESS_LEGACY_WITNESS '+JSON.stringify({reviewer_error:reviewed.error,start_child_count:value.start.mock.calls.length}))
   expect(reviewed.error).toContain('qualified_freeze_required');expect(value.start).not.toHaveBeenCalled()
  }finally{value.dispose()}
 })
 it.each(['live','replay'] as const)('preserves no-policy full-packet behavior in %s',async mode=>{
  const value=legacy(false,mode),before=structuredClone(value.args)
  try{
   expect((await submit(value)).error).toBe(REQUIRED)
   const reviewed=await value.review()
   expect((reviewed as any).schema_version).toBe('decision-hub-frozen-review-result.v4')
   expect(value.start).toHaveBeenCalledTimes(1);expect(value.args).toEqual(before)
  }finally{value.dispose()}
 })
 it.each(['no_change','hold'] as const)('preserves policy full-packet %s without requiring an open declaration',async action=>{
  const value=legacy(true,'live',action)
  try{
   expect((await submit(value)).error).toBe(REQUIRED)
   expect((await value.review() as any).schema_version).toBe('decision-hub-frozen-review-result.v4')
   expect(value.start).toHaveBeenCalledTimes(1)
  }finally{value.dispose()}
 })
 it('keeps the normal typed new-policy prepare, independent review and approved finalize path',async()=>{
  const input=complete(activate(fixture())),args={action:'prepare',request_id:input.options.request_id,draft:input.draft}
  const value=state(input,args)
  try{
   value.call('prepare','decision_hub_synthesis_submit',args)
   const prepared:any=await value.tool.execute(args,value.exec('prepare'));value.result('prepare',prepared)
   expect(prepared.preparation.prepared_call_id).toBe('prepare')
   const reviewed:any=await value.review();value.result('review',reviewed)
   expect(value.start).toHaveBeenCalledTimes(1)
   const finalize={action:'finalize',request_id:input.options.request_id,prepared_call_id:'prepare'}
   value.call('finalize','decision_hub_synthesis_submit',finalize)
   const final:any=await value.tool.execute(finalize,value.exec('finalize'))
   expect(final.review_gate.status).toBe('matched');expect(final.review_gate.reason).toBe('exact_target')
  }finally{value.dispose()}
 })
})
