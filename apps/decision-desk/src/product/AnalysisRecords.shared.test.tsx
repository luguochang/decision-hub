// @vitest-environment jsdom
// Controlled transport fixtures only; no live API or recorded user payload.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, act, type ReactNode, type ComponentType } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi, type MockInstance } from 'vitest'
import * as Records from './AnalysisRecords'
import { ResearchSignalBoard } from './ResearchSignalBoard'
import { RouteContent } from './RouteContent'
import { analysisRecordsApi } from './analysisRecordsApi'
import { settingsApi } from '../api/decisionSettings'
import { positioningOverviewApi } from '../api/positioningOverview'
import { macroLiquidityApi } from './macroLiquidityApi'
import type { ResearchRunView } from '../api/types'
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT:boolean }).IS_REACT_ACT_ENVIRONMENT=true
const at='2026-11-02T00:00:00Z'
const row=(overrides:Partial<ResearchRunView>={})=>({run_id:'old-immutable-run',status:'completed',created_at:at,updated_at:at,artifact_id:'artifact',event_title:'D fixture',admission_origin:'manual',...overrides} as ResearchRunView)
const detail=(reason='frozen detail',owner_id='owner-A',run_status='completed')=>({owner_id,run_id:'old-immutable-run',run_status,instrument_id:'okx:BTC-USDT-SWAP',horizon:'4h',admission_ref:null,baseline_probabilities:null,final_probabilities:null,action:null,reason,valid_until:null,gaps:[],error_code:null,report_error:null,score_error:null,score:null})
type Pending={signal:AbortSignal;aborts:number;serverDone:boolean;finish:(body:ReturnType<typeof detail>)=>void}
let owner:string,pending:Pending[],readSpy:MockInstance<typeof analysisRecordsApi.read>
let mounted:{root:Root;client:QueryClient;host:HTMLDivElement;unmounted:boolean;strict:boolean}|null
const exports=Records as unknown as { AnalysisRecordsScope?:ComponentType<{active:boolean;children:ReactNode}>;useSharedAnalysisRecords?:()=>Records.AnalysisRecordsState|null }
const flush=async()=>{await act(async()=>{await new Promise(resolve=>setTimeout(resolve,30))})}
function ScopeProbe(){const value=exports.useSharedAnalysisRecords!();return <div data-shared-epoch={value?.epoch} data-shared-owner={value?.owner??'none'}/>}
function FakeHome(){return <><ResearchSignalBoard events={<p>D event fixture</p>}/></>}
function FakeResearch(){return <Records.AnalysisRecords/>}
function FakeApp({scene}:{scene:string}){
 const route=<RouteContent scene={scene}>{exports.useSharedAnalysisRecords&&<ScopeProbe/>}{scene==='home'?<FakeHome/>:scene==='research'?<FakeResearch/>:<p>non-analysis scene</p>}</RouteContent>
 const Scope=exports.AnalysisRecordsScope
 return Scope?<Scope active={scene==='home'||scene==='research'}>{route}</Scope>:route
}
beforeEach(()=>{
 owner='owner-A';pending=[];mounted=null
 vi.spyOn(settingsApi,'session').mockImplementation(()=>({owner_id:owner,csrf_token:'D fixture',expires_at:'2099-01-01T00:00:00Z'}))
 vi.spyOn(analysisRecordsApi,'runs').mockResolvedValue([row()]);readSpy=vi.spyOn(analysisRecordsApi,'read')
 vi.spyOn(positioningOverviewApi,'read').mockRejectedValue(new Error('D_no_market_request'))
 vi.spyOn(macroLiquidityApi,'read').mockRejectedValue(new Error('D_no_macro_request'))
 vi.stubGlobal('fetch',vi.fn((input:RequestInfo|URL,init?:RequestInit)=>{
  if(String(input)!=='/v1/decision-settings/research/analysis/old-immutable-run')return Promise.reject(new Error('network_denied:'+String(input)))
  return new Promise<Response>((resolve,reject)=>{
   const signal=init!.signal as AbortSignal
   const request:Pending={signal,aborts:0,serverDone:false,finish:body=>{request.serverDone=true;resolve(new Response(JSON.stringify(body),{status:200,headers:{'Content-Type':'application/json'}}))}}
   signal.addEventListener('abort',()=>{request.aborts++;reject(signal.reason)},{once:true});pending.push(request)
  })
 }))
})
afterEach(async()=>{if(mounted){const m=mounted;if(!m.unmounted)await act(async()=>m.root.unmount());m.client.clear();m.host.remove();mounted=null}vi.restoreAllMocks();vi.unstubAllGlobals();sessionStorage.clear()})
async function show(scene:string){const tree=<QueryClientProvider client={mounted!.client}><FakeApp scene={scene}/></QueryClientProvider>;await act(async()=>mounted!.root.render(mounted!.strict?<StrictMode>{tree}</StrictMode>:tree));await flush()}
async function start(scene='home',strict=false){const client=new QueryClient({defaultOptions:{queries:{staleTime:5000,retry:1}}});client.setQueryData(['analysis-records'],[row()]);const host=document.createElement('div');document.body.append(host);mounted={root:createRoot(host),client,host,unmounted:false,strict};await show(scene);expect(pending).toHaveLength(1)}
async function finish(index:number,body=detail()){await act(async()=>pending[index].finish(body));await flush()}
it('actual keyed RouteContent home to research keeps one pending transport',async()=>{
 await start();await show('research');expect(readSpy).toHaveBeenCalledTimes(1);expect(pending).toHaveLength(1);expect(pending[0].signal.aborted).toBe(false)
 await finish(0);expect(mounted!.host.textContent).toContain('frozen detail')
})
it('exit to a non-analysis scene physically aborts and reentry rereads',async()=>{
 await start();await show('market');expect(pending[0].signal.aborted).toBe(true);expect(pending).toHaveLength(1)
 await show('research');expect(pending).toHaveLength(2);await finish(0,detail('cancelled prior scope'));expect(mounted!.host.textContent).not.toContain('cancelled prior scope')
 await finish(1,detail('fresh scope'));expect(mounted!.host.textContent).toContain('fresh scope')
})
it('owner switch preserves physical abort and does not reread again on home-research navigation',async()=>{
 await start();owner='owner-B';await act(async()=>window.dispatchEvent(new Event('decision-hub-settings-session-changed')));await flush()
 expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true)
 await show('research');expect(pending).toHaveLength(2);expect(pending[1].signal.aborted).toBe(false)
 await finish(0,detail('private owner-A'));expect(mounted!.host.textContent).not.toContain('private owner-A')
 await finish(1,detail('owner-B content','owner-B'));expect(mounted!.host.textContent).toContain('owner-B content')
})
it('same-owner epoch remains monotonic across keyed consumer navigation',async()=>{
 await start();await act(async()=>window.dispatchEvent(new Event('decision-hub-settings-session-changed')));await flush();expect(pending[0].signal.aborted).toBe(true)
 await show('research');expect(pending).toHaveLength(2);expect(pending[1].signal.aborted).toBe(false)
 expect(mounted!.host.querySelector('[data-shared-epoch]')?.getAttribute('data-shared-epoch')).toBe('1')
 await finish(0,detail('superseded epoch content'));expect(mounted!.host.textContent).not.toContain('superseded epoch content')
 await finish(1,detail('current epoch'));expect(mounted!.host.textContent).toContain('current epoch')
})
it.each([
 ['status',row({status:'failed'})],['artifact',row({artifact_id:'changed-artifact'})],['terminal-time',row({updated_at:'2026-11-02T00:01:00Z'})],
] as const)('shared source %s change still aborts and rereads',async(name,next)=>{
 await start();await act(async()=>{mounted!.client.setQueryData(['analysis-records'],[next])});await flush();expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true);await finish(0,detail('old '+name));expect(mounted!.host.textContent).not.toContain('old '+name)
 await finish(1,detail('new '+name,'owner-A',name==='status'?'failed':'completed'));expect(mounted!.host.textContent).toContain('new '+name)
})
it('shared history manual refresh still issues a fresh transport',async()=>{
 await start();await finish(0);await show('research');expect(pending).toHaveLength(1)
 const button=Array.from(mounted!.host.querySelectorAll('button')).find(value=>value.textContent==='刷新分析记录')!
 await act(async()=>button.click());await flush();expect(pending).toHaveLength(2)
 await finish(1,detail('manual shared refresh'));expect(mounted!.host.textContent).toContain('manual shared refresh')
})
it('unmounting the application still physically aborts a pending shared read',async()=>{
 await start();await act(async()=>mounted!.root.unmount());mounted!.unmounted=true;expect(pending).toHaveLength(1);expect(pending[0].signal.aborted).toBe(true)
})

it('combined shared scope under root StrictMode emits one fetch and keeps it across the keyed route',async()=>{
 await start('home',true);expect(readSpy).toHaveBeenCalledTimes(2);expect(pending).toHaveLength(1)
 await show('research');expect(readSpy).toHaveBeenCalledTimes(2);expect(pending).toHaveLength(1);expect(pending[0].signal.aborted).toBe(false)
 await finish(0,detail('combined completed read'));expect(mounted!.host.textContent).toContain('combined completed read')
})
