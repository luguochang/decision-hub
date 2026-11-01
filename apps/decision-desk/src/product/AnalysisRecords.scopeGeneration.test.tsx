// @vitest-environment jsdom
// Controlled transport fixtures only; no live API or recorded user payload.
import {QueryClient,QueryClientProvider} from '@tanstack/react-query'
import {act} from 'react'
import {createRoot,type Root} from 'react-dom/client'
import {afterEach,beforeEach,expect,it,vi} from 'vitest'
import App from '../App'
import {analysisRecordsApi} from './analysisRecordsApi'
import {api} from '../api/client'
import {settingsApi} from '../api/decisionSettings'
import type {ResearchRunView} from '../api/types'
;(globalThis as typeof globalThis & {IS_REACT_ACT_ENVIRONMENT:boolean}).IS_REACT_ACT_ENVIRONMENT=true
const AT='2026-11-02T00:00:00Z'
const row={run_id:'scope-generation-run',status:'completed',created_at:AT,updated_at:AT,artifact_id:'artifact',event_title:'D-only scope generation',admission_origin:'manual'} as ResearchRunView
type Pending={signal:AbortSignal;owner:string;finish:(reason:string)=>void;reject:(error:Error)=>void}
let owner:string|null,requests:Pending[],host:HTMLDivElement,root:Root,client:QueryClient,unmounted:boolean,ignoreAbort:boolean
const flush=async()=>{await act(async()=>{await new Promise(resolve=>setTimeout(resolve,40))})}
beforeEach(()=>{
 owner='A';requests=[];unmounted=false;ignoreAbort=false;window.history.replaceState(null,'','#/home')
 vi.spyOn(settingsApi,'session').mockImplementation(()=>owner?{owner_id:owner,csrf_token:'D fixture',expires_at:'2099-01-01T00:00:00Z'}:null)
 vi.spyOn(analysisRecordsApi,'runs').mockResolvedValue([row]);vi.spyOn(api,'operations').mockRejectedValue(new Error('D isolated operations'))
 vi.spyOn(api,'researchHome').mockRejectedValue(new Error('D isolated home'));vi.spyOn(api,'researchRecentRuns').mockResolvedValue([]);vi.spyOn(api,'macroEvents').mockResolvedValue([])
 vi.stubGlobal('fetch',vi.fn((input:RequestInfo|URL,init?:RequestInit)=>{
  if(String(input)!=='/v1/decision-settings/research/analysis/scope-generation-run')return Promise.reject(new Error('D denied network'))
  return new Promise<Response>((resolve,reject)=>{
   const signal=init!.signal as AbortSignal,capturedOwner=owner!
   requests.push({signal,owner:capturedOwner,reject,finish:reason=>resolve(new Response(JSON.stringify({owner_id:capturedOwner,run_id:row.run_id,run_status:'completed',instrument_id:'okx:BTC-USDT-SWAP',horizon:'4h',admission_ref:null,baseline_probabilities:null,final_probabilities:null,action:null,reason,valid_until:null,gaps:[],error_code:null,report_error:null,score_error:null,score:null}),{status:200,headers:{'Content-Type':'application/json'}}))})
   if(signal.aborted){reject(signal.reason);return}signal.addEventListener('abort',()=>{if(!ignoreAbort)reject(signal.reason)},{once:true})
  })
 }))
 client=new QueryClient({defaultOptions:{queries:{retry:false}}});client.setQueryData(['analysis-records'],[row])
 host=document.createElement('div');document.body.append(host);root=createRoot(host)
})
afterEach(async()=>{if(!unmounted)await act(async()=>root.unmount());client.clear();host.remove();vi.restoreAllMocks();vi.unstubAllGlobals();sessionStorage.clear()})
async function start(){await act(async()=>root.render(<QueryClientProvider client={client}><App/></QueryClientProvider>));await flush()}
async function nav(scene:string){await act(async()=>{window.history.pushState(null,'','#/'+scene);window.dispatchEvent(new PopStateEvent('popstate'))});await flush()}
async function session(next:string|null,event='decision-hub-settings-session-changed'){owner=next;await act(async()=>window.dispatchEvent(new Event(event)));await flush()}
async function finish(index:number,reason:string){await act(async()=>requests[index].finish(reason));await flush()}
function activeKey(){return client.getQueryCache().getAll().find(q=>q.queryKey[0]==='analysis-record'&&q.getObserversCount()>0)?.queryKey}
it('successful old epoch cache is isolated from a fresh scope while owner and epoch indexes remain unchanged',async()=>{
 await start();const oldKey=activeKey()!;expect(oldKey.slice(0,7)).toEqual(['analysis-record','A',0,row.run_id,AT,'completed','artifact'])
 await finish(0,'SUPERSEDED epoch0');await session('A');expect(requests).toHaveLength(2);const currentKey=activeKey()!
 expect(currentKey[2]).toBe(1);expect(currentKey.at(-1)).toBe(oldKey.at(-1));await finish(1,'CURRENT epoch1')
 await nav('market');await nav('research');expect(host.textContent).not.toContain('SUPERSEDED epoch0');expect(host.textContent).not.toContain('CURRENT epoch1')
 expect(requests).toHaveLength(3);expect(requests[2].signal.aborted).toBe(false)
 const newKey=activeKey()!;expect(newKey.slice(0,7)).toEqual(oldKey.slice(0,7));expect(newKey.at(-1)).not.toBe(oldKey.at(-1))
 await finish(2,'CURRENT_FRESH');expect(host.textContent).toContain('CURRENT_FRESH')
})
it('same-owner session change while outside scope cannot revive a fulfilled old key',async()=>{
 await start();await finish(0,'OLD before outside session');await nav('market');await session('A');await nav('research');expect(host.textContent).not.toContain('OLD before outside session');expect(requests).toHaveLength(2)
 await finish(1,'fresh after outside session');expect(host.textContent).toContain('fresh after outside session')
})
it('logout and same-owner login outside scope require a fresh authenticated read',async()=>{
 await start();await finish(0,'OLD before logout');await nav('market');await session(null,'decision-hub-settings-session-unavailable');await session('A');await nav('research');expect(host.textContent).not.toContain('OLD before logout');expect(requests).toHaveLength(2);expect(requests[1].signal.aborted).toBe(false)
 await finish(1,'fresh login read');expect(host.textContent).toContain('fresh login read')
})
it('unavailable identity on reentry shows no private cache and does not fetch until restored',async()=>{
 await start();await finish(0,'PRIVATE before unavailable');await nav('market');await session(null,'decision-hub-settings-session-unavailable');await nav('research');expect(requests).toHaveLength(1);expect(host.textContent).not.toContain('PRIVATE before unavailable')
 await session('A');expect(requests).toHaveLength(2);await finish(1,'restored authenticated read');expect(host.textContent).toContain('restored authenticated read')
})
it('late rejection from an aborted prior mount cannot corrupt the fresh pending read',async()=>{
 ignoreAbort=true;await start();const oldKey=activeKey()!;await nav('market');expect(requests[0].signal.aborted).toBe(true);await nav('research')
 expect(requests).toHaveLength(2);expect(requests[1].signal.aborted).toBe(false)
 await act(async()=>requests[0].reject(new Error('OLD_SCOPE_LATE_REJECT')));await flush();expect(host.textContent).not.toContain('OLD_SCOPE_LATE_REJECT');expect(requests[1].signal.aborted).toBe(false)
 await finish(1,'fresh surviving result');expect(host.textContent).toContain('fresh surviving result')
 expect(activeKey()!.slice(0,7)).toEqual(oldKey.slice(0,7))
})
it('a complete application remount with the same client does not revive a fulfilled prior mount',async()=>{
 await start();await finish(0,'OLD full App mount');await act(async()=>root.unmount());unmounted=true
 root=createRoot(host);unmounted=false;await start();expect(host.textContent).not.toContain('OLD full App mount');expect(requests).toHaveLength(2)
 await finish(1,'new App authenticated read');expect(host.textContent).toContain('new App authenticated read')
})
