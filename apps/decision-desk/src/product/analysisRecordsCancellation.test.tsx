// @vitest-environment jsdom
// Controlled transport fixtures only; no live API or recorded user payload.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi, type MockInstance } from 'vitest'
import { useAnalysisRecords, type AnalysisRecordsState } from './AnalysisRecords'
import { analysisRecordsApi } from './analysisRecordsApi'
import { settingsApi } from '../api/decisionSettings'
import type { ResearchRunView } from '../api/types'
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT:boolean }).IS_REACT_ACT_ENVIRONMENT=true
const at='2026-11-02T00:00:00Z'
const row={run_id:'immutable-run',status:'completed',created_at:at,updated_at:at,artifact_id:'artifact',event_title:'D fixture',admission_origin:'manual'} as ResearchRunView
const detail=(reason='frozen analysis')=>({owner_id:'owner-A',run_id:'immutable-run',run_status:'completed',instrument_id:'okx:BTC-USDT-SWAP',horizon:'4h',admission_ref:null,baseline_probabilities:null,final_probabilities:null,action:null,reason,valid_until:null,gaps:[],error_code:null,report_error:null,score_error:null,score:null})
type Pending={signal:AbortSignal;abortedAtFetch:boolean;aborts:number;serverDone:boolean;finish:(body:ReturnType<typeof detail>)=>void}
let pending:Pending[],state:AnalysisRecordsState,readSpy:MockInstance<typeof analysisRecordsApi.read>
let mounted:{root:Root;client:QueryClient;host:HTMLDivElement;strict:boolean}|null
const flush=async()=>{await act(async()=>{await new Promise(resolve=>setTimeout(resolve,30))})}
function Harness(){state=useAnalysisRecords();return <div>{state.rows.map(r=><p key={r.run.run_id}>{r.detail?.reason??'pending'}</p>)}</div>}
beforeEach(()=>{
 pending=[];mounted=null
 vi.spyOn(settingsApi,'session').mockReturnValue({owner_id:'owner-A',csrf_token:'D fixture',expires_at:'2099-01-01T00:00:00Z'})
 vi.spyOn(analysisRecordsApi,'runs').mockResolvedValue([row]);readSpy=vi.spyOn(analysisRecordsApi,'read')
 vi.stubGlobal('fetch',vi.fn((input:RequestInfo|URL,init?:RequestInit)=>{
  if(String(input)!=='/v1/decision-settings/research/analysis/immutable-run')return Promise.reject(new Error('network_denied:'+String(input)))
  return new Promise<Response>((resolve,reject)=>{
   const signal=init!.signal as AbortSignal
   const request:Pending={signal,abortedAtFetch:signal.aborted,aborts:0,serverDone:false,finish:body=>{request.serverDone=true;resolve(new Response(JSON.stringify(body),{status:200,headers:{'Content-Type':'application/json'}}))}}
   pending.push(request)
   if(signal.aborted){reject(signal.reason);return}
   signal.addEventListener('abort',()=>{request.aborts++;reject(signal.reason)},{once:true})
  })
 }))
})
afterEach(async()=>{if(mounted){const m=mounted;await act(async()=>m.root.unmount());m.client.clear();m.host.remove();mounted=null}vi.restoreAllMocks();vi.unstubAllGlobals();sessionStorage.clear()})
async function show(on:boolean){const m=mounted!,tree=<QueryClientProvider client={m.client}>{on?<Harness/>:<p>other page</p>}</QueryClientProvider>;await act(async()=>m.root.render(m.strict?<StrictMode>{tree}</StrictMode>:tree));await flush()}
async function start(strict=false){const client=new QueryClient({defaultOptions:{queries:{staleTime:5000,retry:1}}});client.setQueryData(['analysis-records'],[row]);const host=document.createElement('div');document.body.append(host);mounted={root:createRoot(host),client,host,strict};await show(true)}
async function finish(index:number,reason='frozen analysis'){await act(async()=>pending[index].finish(detail(reason)));await flush()}
it('StrictMode keeps two synchronous facade calls but emits one transport fetch',async()=>{
 await start(true);expect(readSpy).toHaveBeenCalledTimes(2);expect(pending).toHaveLength(1);expect(pending[0].signal.aborted).toBe(false)
 await finish(0);expect(state.rows[0].detail?.reason).toBe('frozen analysis')
})
it('same-turn caller cancellation happens after synchronous facade call and before fetch',async()=>{
 const controller=new AbortController(),result=analysisRecordsApi.read('immutable-run',controller.signal)
 const assertion=expect(result).rejects.toMatchObject({name:'AbortError'})
 expect(readSpy).toHaveBeenCalledTimes(1);controller.abort();await assertion;expect(pending).toHaveLength(0)
})
it('a route switch after fetch started retains physical abort and emits a new fetch',async()=>{
 await start();expect(pending).toHaveLength(1);await show(false);await show(true);expect(readSpy).toHaveBeenCalledTimes(2);expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true);expect(pending[1].signal.aborted).toBe(false)
 expect(pending.filter(p=>!p.serverDone)).toHaveLength(2)
 await finish(0,'cancelled old response');expect(pending.filter(p=>!p.serverDone)).toHaveLength(1);expect(mounted!.host.textContent).not.toContain('cancelled old response')
 await finish(1,'new response');expect(pending.filter(p=>!p.serverDone)).toHaveLength(0);expect(state.rows[0].detail?.reason).toBe('new response')
})
it('explicit caller cancellation after emission still physically aborts the request',async()=>{
 const controller=new AbortController(),result=analysisRecordsApi.read('immutable-run',controller.signal)
 const assertion=expect(result).rejects.toMatchObject({name:'AbortError'})
 expect(readSpy).toHaveBeenCalledTimes(1);await flush();expect(pending).toHaveLength(1);controller.abort();await assertion;expect(pending[0].signal.aborted).toBe(true)
})
it('superseded epoch stays cancelled when local epoch resets on route remount',async()=>{
 await start();await act(async()=>window.dispatchEvent(new Event('decision-hub-settings-session-changed')));await flush();expect(state.epoch).toBe(1)
 await show(false);await show(true);await finish(0,'superseded epoch content');expect(readSpy).toHaveBeenCalledTimes(3);expect(pending).toHaveLength(3);expect(pending[0].signal.aborted).toBe(true);expect(pending[1].signal.aborted).toBe(true)
 expect(mounted!.host.textContent).not.toContain('superseded epoch content');await finish(2,'fresh remount');expect(state.rows[0].detail?.reason).toBe('fresh remount')
})
