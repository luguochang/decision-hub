// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAnalysisRecords, type AnalysisRecordsState } from './AnalysisRecords'
import { analysisRecordsApi } from './analysisRecordsApi'
import { settingsApi } from '../api/decisionSettings'
import type { ResearchRunView } from '../api/types'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const at = '2026-11-02T00:00:00Z'
const row = (overrides: Partial<ResearchRunView> = {}) => ({ run_id:'same-frozen-run', status:'researching', created_at:at, updated_at:at, artifact_id:null, event_title:'研究列表心跳回归夹具', admission_origin:'manual', ...overrides } as ResearchRunView)
const detail = (id='same-frozen-run', reason='frozen admission read', owner_id='probe-owner', run_status='running') => ({ owner_id, run_id:id, run_status, instrument_id:'okx:BTC-USDT-SWAP', horizon:'4h', admission_ref:null, baseline_probabilities:null, final_probabilities:null, action:null, reason, valid_until:null, gaps:[], error_code:null, report_error:null, score_error:null, score:null })
type Pending = { url:string; signal:AbortSignal; aborts:number; finish:(body:ReturnType<typeof detail>)=>void }
let owner:string, pending:Pending[], list:ResearchRunView[], state:AnalysisRecordsState
let mounted:{ root:Root; client:QueryClient; host:HTMLDivElement } | null
const flush = async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve,30)) }) }
function Harness() { state=useAnalysisRecords(); return <div>{state.rows.map(r=><p key={r.run.run_id} data-run-id={r.run.run_id}>{r.detail?.reason??'pending'}</p>)}</div> }
beforeEach(() => {
 owner='probe-owner';pending=[];list=[row()];mounted=null
 vi.spyOn(settingsApi,'session').mockImplementation(()=>({owner_id:owner,csrf_token:'test-session',expires_at:'2099-01-01T00:00:00Z'}))
 vi.spyOn(analysisRecordsApi,'runs').mockImplementation(async()=>list)
})
afterEach(async () => {
 if (mounted) { const value=mounted;await act(async()=>value.root.unmount());value.client.clear();value.host.remove();mounted=null }
 vi.restoreAllMocks();vi.unstubAllGlobals();sessionStorage.clear()
})
async function start(initial=row(),ignoreAbort=false) {
 list=[initial]
 vi.stubGlobal('fetch',vi.fn((input:RequestInfo|URL,init?:RequestInit)=>{
  const url=String(input)
  if (!url.startsWith('/v1/decision-settings/research/analysis/')) return Promise.reject(new Error('probe_network_denied:'+url))
  return new Promise<Response>((resolve,reject)=>{
   const request:Pending={url,signal:init!.signal as AbortSignal,aborts:0,finish:body=>resolve(new Response(JSON.stringify(body),{status:200,headers:{'Content-Type':'application/json'}}))}
   request.signal.addEventListener('abort',()=>{request.aborts++;if(!ignoreAbort)reject(new DOMException('fixture request aborted','AbortError'))},{once:true})
   pending.push(request)
  })
 }))
 const host=document.createElement('div');document.body.append(host)
 const root=createRoot(host),client=new QueryClient({defaultOptions:{queries:{retry:false}}})
 mounted={root,client,host}
 await act(async()=>root.render(<QueryClientProvider client={client}><Harness/></QueryClientProvider>));await flush()
 expect(pending).toHaveLength(1)
}
async function update(next:ResearchRunView) { list=[next];await act(async()=>{mounted!.client.setQueryData(['analysis-records'],list)});await flush() }
async function finish(index:number,body=detail()) { await act(async()=>pending[index].finish(body));await flush() }
it('heartbeat updates retain one pending read and allow its frozen result to finish',async()=>{
 await start()
 for(let i=1;i<=3;i++)await update(row({updated_at:`2026-11-02T00:00:0${i}Z`}))
 expect(pending,'same run/status/artifact should keep original in-flight read').toHaveLength(1)
 expect(pending[0].signal.aborted).toBe(false)
 await finish(0);expect(state.rows[0].detail?.reason).toBe('frozen admission read')
})
it('completed frozen detail stays visible across researching heartbeats',async()=>{
 await start();await finish(0)
 await update(row({updated_at:'2026-11-02T00:00:01Z'}));await update(row({updated_at:'2026-11-02T00:00:02Z'}))
 expect(pending).toHaveLength(1);expect(state.rows[0].detail?.reason).toBe('frozen admission read')
})
it('late original response survives heartbeat even when fake transport ignores cancellation',async()=>{
 await start(row(),true);await update(row({updated_at:'2026-11-02T00:00:01Z'}));await finish(0)
 expect(state.rows[0].detail?.reason,'heartbeat must not discard original frozen result').toBe('frozen admission read')
 expect(pending).toHaveLength(1)
})
it.each(['completed','failed'] as const)('status transition to %s starts a new read',async status=>{
 await start();await update(row({status}))
 expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true)
 await finish(1,detail(undefined,'terminal '+status,owner,status));expect(state.rows[0].detail?.run_status).toBe(status)
})
it('artifact identity change starts a new read with same researching status/time',async()=>{
 await start();await update(row({artifact_id:'artifact-v1'}));expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true)
 await finish(1,detail(undefined,'artifact added'));expect(state.rows[0].detail?.reason).toBe('artifact added')
})
it.each(['completed','queued','retry_wait','admitted'] as const)('%s still keys freshness by updated_at',async status=>{
 await start(row({status}));await update(row({status,updated_at:'2026-11-02T00:00:01Z'}));expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true)
})
it('manual refresh still rereads a resolved researching detail',async()=>{
 await start();await finish(0)
 await act(async()=>state.refresh());await flush();expect(pending).toHaveLength(2);expect(analysisRecordsApi.runs).toHaveBeenCalledTimes(2)
 await finish(1,detail(undefined,'manual reread'));expect(state.rows[0].detail?.reason).toBe('manual reread')
})
it('owner change isolates in-flight data and reads for new owner',async()=>{
 await start();owner='second-owner';await act(async()=>window.dispatchEvent(new Event('decision-hub-settings-session-changed')));await flush();expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true);expect(state.rows[0].detail).toBeUndefined()
 await finish(1,detail(undefined,'second owner detail',owner));expect(state.rows[0].detail?.owner_id).toBe('second-owner')
})
it('session epoch change with same owner still starts a new read',async()=>{
 await start();await act(async()=>window.dispatchEvent(new Event('decision-hub-settings-session-changed')));await flush();expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true)
})
it('run id change still starts an independent read',async()=>{
 await start();await update(row({run_id:'other-frozen-run'}));expect(pending).toHaveLength(2);expect(pending[0].signal.aborted).toBe(true)
 await finish(1,detail('other-frozen-run','other frozen admission'));expect(state.rows[0].detail?.run_id).toBe('other-frozen-run')
})
