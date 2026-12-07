import {afterEach,describe,it,expect,vi} from 'vitest'
import {render,screen,cleanup,fireEvent} from '@testing-library/react'
import {App} from './main'

afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();sessionStorage.clear();localStorage.clear()})

describe('dashboard',()=>{
 it('requires an administrator token before showing data',()=>{
  sessionStorage.clear();render(<App/>);
  expect(screen.getByText('Connect to your local control plane')).toBeTruthy()
 })
 it('shows when automatic restart is armed instead of labeling it read-only',async()=>{
  sessionStorage.setItem('healops-token','test-only')
  vi.stubGlobal('fetch',vi.fn(async (path:string)=>({ok:true,json:async()=>{
   if(path.endsWith('/dashboard'))return {total:1,healthy:1,unhealthy:0,monitor_online:true,open_incidents:0,recovered:0,failed:0}
   if(path.endsWith('/settings'))return {managed_containers:['pw3-attendance'],auto_restart:true,restart_limit:2,llm_configured:false,github_connected:false,mode:'policy'}
   return []
  }})))
  render(<App/>)
  expect(await screen.findByText('MONITOR ONLINE · AUTO-RESTART ARMED')).toBeTruthy()
 })
 it('switches the dashboard to Korean from Settings and remembers it',async()=>{
  sessionStorage.setItem('healops-token','test-only')
  vi.stubGlobal('fetch',vi.fn(async (path:string)=>({ok:true,json:async()=>{
   if(path.endsWith('/dashboard'))return {total:1,healthy:1,unhealthy:0,monitor_online:true,open_incidents:0,recovered:0,failed:0}
   if(path.endsWith('/settings'))return {managed_containers:['pw3-app'],auto_restart:false,restart_limit:2,llm_configured:false,github_connected:false,mode:'manual'}
   return []
  }})))
  render(<App/>)
  fireEvent.click(screen.getByRole('button',{name:/Settings/}))
  fireEvent.click(screen.getByRole('button',{name:'한국어'}))
  expect(await screen.findByText('모니터 온라인 · 읽기 전용')).toBeTruthy()
  expect(screen.getByRole('button',{name:/개요/})).toBeTruthy()
  expect(screen.getByText('자동 재시작')).toBeTruthy()
  expect(screen.getAllByText('아니오').length).toBeGreaterThan(0)
  expect(screen.getByRole('button',{name:'한국어'}).getAttribute('aria-pressed')).toBe('true')
  expect(localStorage.getItem('healops-lang')).toBe('ko')
  expect(document.documentElement.lang).toBe('ko')
  cleanup();render(<App/>)
  fireEvent.click(screen.getByRole('button',{name:/설정/}))
  fireEvent.click(screen.getByRole('button',{name:'English'}))
  expect(screen.getByRole('button',{name:/Overview/})).toBeTruthy()
 })
 it('uses Korean on the login screen for a Korean browser',()=>{
  vi.spyOn(navigator,'language','get').mockReturnValue('ko-KR')
  render(<App/>)
  expect(screen.getByText('로컬 컨트롤 플레인에 연결')).toBeTruthy()
  expect(screen.getByPlaceholderText('관리자 토큰')).toBeTruthy()
 })
 it('shows the code fix PR for an incident and only links GitHub pull requests',async()=>{
  sessionStorage.setItem('healops-token','test-only');localStorage.setItem('healops-lang','ko')
  const base={container_id:'c1',status:'proposed',created_at:'2026-12-07T00:00:00',logs:'',events:[]}
  const incidents=[
   {...base,id:1,container_name:'healops-broken-app',patch:{id:4,status:'pr_opened',trigger:'auto',branch:'healops/incident-1',pr_url:'https://github.com/o/r/pull/9',files:['app.py'],error:'',diff:'+return a / b if b else 0.0',test_output:'3 passed'}},
   {...base,id:2,container_name:'healops-broken-app',patch:{id:5,status:'pr_opened',trigger:'auto',branch:'',pr_url:'javascript:alert(1)',files:[],error:''}},
   {...base,id:3,container_name:'healops-broken-app',patch:null},
  ]
  const fetchMock=vi.fn(async (path:string,init?:RequestInit)=>({ok:true,json:async()=>{
   if(path.endsWith('/dashboard'))return {total:1,healthy:0,unhealthy:1,monitor_online:true,open_incidents:3,recovered:0,failed:0}
   if(path.endsWith('/settings'))return {managed_containers:['healops-broken-app'],auto_restart:false,restart_limit:2,llm_configured:false,github_connected:false,mode:'manual',auto_patch:true,patch_services:['healops-broken-app'],patch_daily_limit:3}
   if(path.endsWith('/incidents'))return incidents
   return {}
  }}))
  vi.stubGlobal('fetch',fetchMock);vi.stubGlobal('confirm',()=>true)
  render(<App/>)
  fireEvent.click(await screen.findByRole('button',{name:/장애/}))
  fireEvent.click(await screen.findByText('#1 · healops-broken-app'))
  expect(screen.getByText('PR 생성됨')).toBeTruthy()
  expect(screen.getByRole('link',{name:'PR 열기 ↗'}).getAttribute('href')).toBe('https://github.com/o/r/pull/9')
  expect(screen.getByText('+return a / b if b else 0.0')).toBeTruthy()
  fireEvent.click(screen.getByText('#2 · healops-broken-app'))
  expect(screen.queryByRole('link',{name:'PR 열기 ↗'})).toBeNull()
  fireEvent.click(screen.getByText('#3 · healops-broken-app'))
  fireEvent.click(screen.getByRole('button',{name:'코드 수정 요청'}))
  await vi.waitFor(()=>expect(fetchMock.mock.calls.some(([path,init])=>path==='/api/incidents/3/patch'&&init?.method==='POST')).toBe(true))
 })
 it('labels an AI agent approval request as a request, not an approval',async()=>{
  sessionStorage.setItem('healops-token','test-only')
  const incident={id:7,container_id:'c1',container_name:'pw3-app',status:'proposed',created_at:'2026-12-07T00:00:00',logs:'',diagnosis:{cause:'Docker health check is failing',evidence:[],confidence:0.5,provider:'rules'},plan:{id:3,kind:'restart',status:'proposed',attempts:0},events:[{kind:'approval_requested',detail:'agent: health check failing 3x',created_at:'2026-12-07T00:01:00'}]}
  vi.stubGlobal('fetch',vi.fn(async (path:string)=>({ok:true,json:async()=>{
   if(path.endsWith('/dashboard'))return {total:1,healthy:0,unhealthy:1,monitor_online:true,open_incidents:1,recovered:0,failed:0}
   if(path.endsWith('/settings'))return {managed_containers:['pw3-app'],auto_restart:false,restart_limit:2,llm_configured:false,github_connected:false,mode:'manual'}
   if(path.endsWith('/incidents'))return [incident]
   return []
  }})))
  render(<App/>)
  fireEvent.click(await screen.findByRole('button',{name:/Approvals/}))
  expect(await screen.findByText('AI agent requested review')).toBeTruthy()
  expect(screen.getByText(/your decision is still required/)).toBeTruthy()
  expect(screen.getByRole('button',{name:'Approve'})).toBeTruthy()
 })
})
