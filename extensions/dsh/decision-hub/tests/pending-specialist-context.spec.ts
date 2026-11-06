import { expect, it, vi, afterEach } from 'vitest'
import { completeFirsts, at } from './specialist-fixture.js'
import { DecisionHubHostBridge } from '../src/host/bridge.js'
import { verifyRetainedRootContext } from '../src/host/retained-context.js'

// Controlled producer replay of actual seq505 -> pending507-510 -> protected513.
// Every child binding/template/delivery comes from production producer functions.
// I/O/config facades are synthetic; no Provider, network, production DB or SDK seq is invented as live evidence.
afterEach(() => vi.restoreAllMocks())
async function replay() {
 vi.spyOn(Date,'now').mockReturnValue(at+100000)
 const f=await completeFirsts()
 const queued=f.root.splice(-4).map(e=>e.data)
 for(const type of ['compaction/start','compaction/summary','compaction/checkpoint','compaction/end']) f.add(f.root,type,{})
 const appends:any[]=[]
 const before=f.root.length, build='c'.repeat(64)
 const session:any={id:f.binding.sessionId,header:{},firstLiveSeq:0,get seq(){return f.root.length},events:f.root,
  deriveMessages:()=>f.root.filter(e=>e.type==='user/message').map(e=>e.data),
  append:(type:string,data:any,options:any)=>{appends.push({type,data,options});return f.add(f.root,type,data)}}
 const agent:any={id:f.binding.sessionId,status:'running',session}
 const link:any={run_id:f.binding.runId,dsh_session_id:f.binding.sessionId,request_hash:f.binding.requestHash,
  generation:1,state:'running',terminal_at:null,deadline_at:f.req.deadline_at,
  upstream_identity:{source_commit:'test-source',source_version:'test-version',plugin_build_hash:build}}
 const correlation={...f.binding,state:'running',terminalAt:null,deadlineAt:f.req.deadline_at}
 const context=async()=>({binding:f.binding,request:f.req,events:structuredClone(f.root),admittedEvidence:[],
  specialists:{template:f.template,sources:f.qualify(await f.source())}})
 const bridge:any=Object.create(DecisionHubHostBridge.prototype)
 Object.assign(bridge,{config:{runtimeMode:'live',sourceCommit:'test-source',sourceVersion:'test-version',pluginBuildHash:build,operationTimeoutMs:60000},
  ctx:{agents:{get:()=>agent},get:()=>({estimateMessage:()=>1})},correlations:{getSession:()=>correlation,getRun:()=>correlation},
  hub:{linkBySession:async()=>link},activity:{assertNotFenced:()=>{}},cancellations:{requested:()=>false},
  terminalDrains:{closingForSession:()=>false},readSynthesisReviewContext:context,selectedSkillPreStep:async(d:any)=>d})
 const workspace:any={id:'workspace-control',role:'user',source:{kind:'plugin',plugin:'workspace-context'},content:[{type:'text',text:'Controlled context'}]}
 const preStep=(messages:any[]=queued)=>bridge.retainedPreStep({agent,messages:queued,turn:1,step:5,signal:new AbortController().signal},
  async()=>({kind:'enter',messages:[...messages,workspace]}))
 const enter=(decision:any)=>{f.add(f.root,'step/start',{turn:1,step:5});for(const m of decision.messages) f.add(f.root,'user/message',m)}
 const verify=async(messages=session.deriveMessages())=>verifyRetainedRootContext({sessionId:agent.id,provider:'mock',model:'mock',messages},
  {...link,execution_session_id:null,parent_session_id:null,plugin_build_hash:build},link,await context())
 return{f,queued,before,workspace,preStep,enter,verify,appends,session}
}
it('keeps the same strict retained-context gate valid when completed specialist reports were pending at pre-step',async()=>{
 const r=await replay();const d=await r.preStep();r.enter(d)
 await expect(r.verify()).resolves.toBeUndefined()
 const marker=r.f.root.filter(e=>e.type==='user/message'&&(e.data.source as any)?.plugin==='decision-hub-protected-context').at(-1)!
 const b=JSON.parse((marker.data.content as any)[1].text)
 expect(b.specialist_completed_outputs).toHaveLength(2)
 for(const m of r.queued) expect(r.f.root.filter(e=>e.type==='user/message'&&e.data.id===m.id)).toHaveLength(1)
 expect(d.messages).toContain(r.workspace)
 expect(r.appends.map(x=>x.data.id)).toEqual(r.queued.map(x=>x.id))
 expect(r.appends.every(x=>JSON.stringify(x.options)===JSON.stringify({surfaceOp:'append'}))).toBe(true)
})

it('rejects changed decision notification before appending any pending original',async()=>{
 const r=await replay();const changed=structuredClone(r.queued[0]);(changed.content as any)[0].text+=' changed'
 await expect(r.preStep([changed,...r.queued.slice(1)])).rejects.toThrow('research_provider_native_context_invalid')
 expect(r.appends).toHaveLength(0);expect(r.f.root).toHaveLength(r.before)
})
it('rejects duplicate notification identities without appending',async()=>{
 const r=await replay()
 await expect(r.preStep([...r.queued,r.queued[0]])).rejects.toThrow('research_provider_native_context_invalid')
 expect(r.appends).toHaveLength(0);expect(r.f.root).toHaveLength(r.before)
})
it('leaves ordinary decision messages at the official SDK append boundary',async()=>{
 const r=await replay();const d=await r.preStep([])
 expect(r.appends).toHaveLength(0);expect(d.messages).toContain(r.workspace)
})
it.each([1,2])('propagates failure on append %i without returning a consumed decision',async nth=>{
 const r=await replay();const append=r.session.append;let calls=0
 r.session.append=(...args:any[])=>{if(++calls===nth)throw new Error('controlled_append_failure');return append(...args)}
 await expect(r.preStep()).rejects.toThrow('controlled_append_failure')
 expect(r.f.root).toHaveLength(r.before+nth-1)
})
it('still rejects a changed protected model input after the pending delivery succeeds',async()=>{
 const r=await replay();r.enter(await r.preStep());const messages=structuredClone(r.session.deriveMessages())
 const marker=messages.filter((m:any)=>m.source?.plugin==='decision-hub-protected-context').at(-1);marker.content[1].text+=' '
 await expect(r.verify(messages)).rejects.toThrow('research_provider_native_context_invalid')
})

it('rejects a changed order of claimed notifications before appending',async()=>{
 const r=await replay()
 await expect(r.preStep([...r.queued].reverse())).rejects.toThrow('research_provider_native_context_invalid')
 expect(r.appends).toHaveLength(0)
})
