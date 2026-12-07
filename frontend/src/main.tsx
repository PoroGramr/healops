import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { initialLang, LANG_NAMES, LANGS, saveLang, translator, type Key, type Lang } from './i18n'
import './style.css'

type Incident = {id:number;container_id:string;container_name:string;status:string;created_at:string;logs:string;diagnosis?:{cause:string;evidence:string[];confidence:number;provider:string};plan?:{id:number;kind:string;status:string;attempts:number};patch?:Patch|null;events:{kind:string;detail:string;created_at:string}[]}
type Patch = {id:number;status:string;trigger:string;branch:string;pr_url:string;files:string[];error:string;diff?:string;test_output?:string}
type Container = {id:string;name:string;image:string;status:string;health:string;logs:string;last_seen:string}
type Counts = {total:number;healthy:number;unhealthy:number;open_incidents:number;recovered:number;failed:number;monitor_online:boolean}
type Settings = {managed_containers:string[];auto_restart:boolean;restart_limit:number;llm_configured:boolean;github_connected:boolean;mode:string;auto_patch?:boolean;patch_services?:string[];patch_daily_limit?:number}
const stages=['detected','diagnosing','proposed','awaiting_approval','repairing','verifying','resolved']
const PAGES=[['Overview','◫'],['Containers','⬡'],['Incidents','⚡'],['AI Analysis','✦'],['Approvals','◇']] as const

function LanguagePicker({lang,onChange,label}:{lang:Lang;onChange:(lang:Lang)=>void;label:string}){
  return <div className="lang-switch" role="group" aria-label={label}>{LANGS.map(l=><button key={l} type="button" lang={l} aria-pressed={lang===l} className={lang===l?'active':''} onClick={()=>onChange(l)}>{LANG_NAMES[l]}</button>)}</div>
}

export function App(){
  const [token,setToken]=useState(sessionStorage.getItem('healops-token')||'')
  const [lang,setLang]=useState<Lang>(initialLang)
  const [page,setPage]=useState('Overview')
  const [counts,setCounts]=useState<Counts|null>(null)
  const [containers,setContainers]=useState<Container[]>([])
  const [incidents,setIncidents]=useState<Incident[]>([])
  const [settings,setSettings]=useState<Settings|null>(null)
  const [selected,setSelected]=useState<number|null>(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const t=translator(lang)
  const statusLabel=(s:string)=>t.dynamic(`status.${s}`,s.replaceAll('_',' '))
  useEffect(()=>{document.documentElement.lang=lang},[lang])
  function changeLang(next:Lang){saveLang(next);setLang(next)}
  async function request<T>(path:string, init?:RequestInit):Promise<T>{
    const r=await fetch('/api'+path,{...init,headers:{Authorization:`Bearer ${token}`,...init?.headers}})
    if(!r.ok) throw new Error(`API ${r.status}: ${r.status===401?t('invalidToken'):await r.text()}`)
    return r.json()
  }
  async function refresh(){
    if(!token)return
    try{
      const [a,b,c,d]=await Promise.all([request<Counts>('/dashboard'),request<Container[]>('/containers'),request<Incident[]>('/incidents'),request<Settings>('/settings')])
      setCounts(a);setContainers(b);setIncidents(c);setSettings(d);setError('')
    }catch(e){setError(String(e))}
  }
  useEffect(()=>{void refresh();const timer=setInterval(()=>{void refresh()},5000);return()=>clearInterval(timer)},[token])
  async function decide(id:number,approved:boolean){
    if(!confirm(approved?t('confirmApprove'):t('confirmReject')))return
    setBusy(true)
    try{await request(`/plans/${id}/decision?approved=${approved}`,{method:'POST'});await refresh()}catch(e){setError(String(e))}finally{setBusy(false)}
  }
  async function patchAction(path:string,question?:string){
    if(question&&!confirm(question))return
    setBusy(true)
    try{await request(path,{method:'POST'});await refresh()}catch(e){setError(String(e))}finally{setBusy(false)}
  }
  function connect(value:string){sessionStorage.setItem('healops-token',value);setToken(value)}
  function disconnect(){sessionStorage.removeItem('healops-token');setToken('')}
  const current=incidents.find(i=>i.id===selected)
  const navLabel=(name:string)=>t(`nav.${name}` as Key)
  const healthy=(c:Container)=>c.status==='running'&&c.health!=='unhealthy'
  const settingValue=(value:unknown)=>Array.isArray(value)?value.join(', '):typeof value==='boolean'?t(value?'yes':'no'):String(value)
  const prLink=(url:string)=>/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+$/.test(url)?<a className="pr-link" href={url} target="_blank" rel="noopener noreferrer">{t('openPr')}</a>:null
  const patchPanel=(i:Incident)=>i.patch?<div className="patch">
    <p><span className={'badge '+i.patch.status}>{t.dynamic(`patch.${i.patch.status}`,i.patch.status)}</span> <span className="muted">#{i.patch.id} · {t.dynamic(`trigger.${i.patch.trigger}`,i.patch.trigger)}{i.patch.branch?` · ${i.patch.branch}`:''}</span> {prLink(i.patch.pr_url)} {i.patch.status==='queued'&&<button disabled={busy} onClick={()=>void patchAction(`/patches/${i.patch!.id}/cancel`)}>{t('cancelCodeFix')}</button>}</p>
    {i.patch.error&&<p className="event">{i.patch.error}</p>}
    {i.patch.files.length>0&&<p className="muted">{t('changedFiles')}: {i.patch.files.join(', ')}</p>}
    {i.patch.diff&&<pre>{i.patch.diff}</pre>}
    {i.patch.test_output&&<details><summary className="muted">{t('testOutput')}</summary><pre>{i.patch.test_output}</pre></details>}
  </div>:settings?.patch_services?.includes(i.container_name)?<div className="patch"><button disabled={busy} onClick={()=>void patchAction(`/incidents/${i.id}/patch`,t('confirmCodeFix'))}>{t('requestCodeFix')}</button><p className="muted">{t('codeFixNote')}</p></div>:<p className="muted">{t('codeFixUnavailable')}</p>
  const languagePanel=<section className="panel settings"><h2>{t('displayTitle')}</h2><div className="setting"><div><span>{t('language')}</span><p className="muted">{t('languageBody')}</p></div><LanguagePicker lang={lang} onChange={changeLang} label={t('language')}/></div></section>

  return <div className="shell">
    <aside>
      <div className="brand"><span className="brandmark">✳</span><div>HEAL<span>OPS</span><small>CONTROL PLANE</small></div></div>
      <div className="section-label">{t('workspace')}</div>
      <nav>{PAGES.map(([name,icon])=><button key={name} onClick={()=>setPage(name)} className={page===name?'active':''}><b>{icon}</b>{navLabel(name)}{name==='Incidents'&&counts?.open_incidents?<em>{counts.open_incidents}</em>:null}</button>)}</nav>
      <div className="section-label settings-label">{t('system')}</div>
      <nav><button className={page==='Settings'?'active':''} onClick={()=>setPage('Settings')}><b>⚙</b>{navLabel('Settings')}</button></nav>
      <div className="sidebar-footer"><span className="live-dot"/> {t('localOnly')} <small>Docker MVP · v0.1</small></div>
    </aside>
    <main>
      <header>
        <div><div className="eyebrow">HEALOPS / {navLabel(page).toUpperCase()}</div><h1>{navLabel(page)}</h1><p>{page==='Overview'?t('subtitleOverview'):t('subtitleDefault')}</p></div>
        <div className="header-actions"><span className="status-pill"><span className="live-dot"/> {counts?.monitor_online?`${t('monitorOnline')} · ${settings?.auto_restart?t('autoRestartArmed'):t('readOnlyMode')}`:t('monitorOffline')}</span><button className="refresh" onClick={()=>void refresh()}>{t('refresh')}</button></div>
      </header>
      {!token?<>
        <div className="panel auth"><h2>{t('authTitle')}</h2><p>{t('authBody')}</p><input type="password" aria-label={t('tokenPlaceholder')} placeholder={t('tokenPlaceholder')} onKeyDown={e=>{if(e.key==='Enter')connect(e.currentTarget.value)}}/><button onClick={()=>connect((document.querySelector('.auth input') as HTMLInputElement).value)}>{t('connect')}</button><LanguagePicker lang={lang} onChange={changeLang} label={t('language')}/></div>
      </>:<>
        {error&&<div role="alert" className="error">{error} <button onClick={disconnect}>{t('changeToken')}</button></div>}
        {page==='Overview'&&<>
          <div className="stats">{([['stat.total',counts?.total,'⬡'],['stat.healthy',counts?.healthy,'✓'],['stat.unhealthy',counts?.unhealthy,'!'],['stat.open',counts?.open_incidents,'⚡'],['stat.recovered',counts?.recovered,'↗'],['stat.failed',counts?.failed,'×']] as const).map(([label,value,icon])=><div className="stat" key={label}><span>{icon}</span><small>{t(label)}</small><strong>{value??'—'}</strong></div>)}</div>
          <div className="grid">
            <section className="panel"><div className="panel-head"><h2>{t('recentIncidents')}</h2><button onClick={()=>setPage('Incidents')}>{t('viewAll')}</button></div>{incidents.length?incidents.slice(0,6).map(i=><div className="row" key={i.id} onClick={()=>{setSelected(i.id);setPage('Incidents')}}><span className="incident-icon">⚡</span><div><b>{i.container_name}</b><small>{i.diagnosis?.cause||t('investigating')}</small></div><span className={'badge '+i.status}>{statusLabel(i.status)}</span></div>):<p className="empty">{t('noIncidentsYet')}</p>}</section>
            <section className="panel"><div className="panel-head"><h2>{t('containerHealth')}</h2><button onClick={()=>setPage('Containers')}>{t('viewAll')}</button></div>{containers.length?containers.map(c=><div className="row" key={c.id}><span className={'health-indicator '+(healthy(c)?'good':'bad')}/><div><b>{c.name}</b><small>{c.image}</small></div><span className="muted">{c.health==='none'?c.status:c.health}</span></div>):<p className="empty">{t('noContainers')}</p>}</section>
          </div>
        </>}
        {page==='Containers'&&<section className="panel"><div className="panel-head"><h2>{t('managedContainers')}</h2><span className="muted">{t('observedCount',{n:containers.length})}</span></div>{containers.map(c=><details key={c.id} className="detail"><summary><span className={'health-indicator '+(healthy(c)?'good':'bad')}/><b>{c.name}</b><span>{c.image}</span><span className="badge">{c.health==='none'?c.status:c.health}</span></summary><div className="details-body"><p>ID: {c.id} · {t('lastSeen')}: {new Date(c.last_seen).toLocaleString(lang)}</p><h3>{t('recentLogs')}</h3><pre>{c.logs||t('noLogs')}</pre><h3>{t('incidentHistory')}</h3>{incidents.filter(i=>i.container_name===c.name).map(i=><p key={i.id}>#{i.id} · {statusLabel(i.status)} · {i.diagnosis?.cause}</p>)}</div></details>)}</section>}
        {page==='Incidents'&&<div className="grid">
          <section className="panel"><div className="panel-head"><h2>{t('incidentTimeline')}</h2><span className="muted">{t('recordedCount',{n:incidents.length})}</span></div>{incidents.map(i=><div className={'row selectable '+(selected===i.id?'selected':'')} key={i.id} onClick={()=>setSelected(i.id)}><span className="incident-icon">⚡</span><div><b>#{i.id} · {i.container_name}</b><small>{new Date(i.created_at).toLocaleString(lang)}</small></div><span className={'badge '+i.status}>{statusLabel(i.status)}</span></div>)}{!incidents.length&&<p className="empty">{t('noIncidentsRecorded')}</p>}</section>
          <section className="panel"><h2>{t('incidentDetails')}</h2>{current?<><h3>#{current.id} · {current.container_name}</h3><div className="stages">{stages.map((s,index)=><span className={stages.indexOf(current.status)>=index?'complete':''} key={s}>{statusLabel(s)}</span>)}</div><p><span className={'badge '+current.status}>{statusLabel(current.status)}</span></p><h3>{t('diagnosis')}</h3><p>{current.diagnosis?.cause||t('pending')}</p><h3>{t('codeFix')}</h3>{patchPanel(current)}<h3>{t('auditEvents')}</h3>{current.events.map((e,k)=><p className="event" key={k}><b>{e.kind}</b> · {e.detail}</p>)}<h3>{t('recentLogs')}</h3><pre>{current.logs}</pre></>:<p className="empty">{t('selectIncident')}</p>}</section>
        </div>}
        {page==='AI Analysis'&&<section className="panel"><div className="panel-head"><h2>{t('diagnosticFindings')}</h2><span className="muted">{t('ruleFallback')}</span></div>{incidents.map(i=><article className="analysis" key={i.id}><div><span className="incident-icon">✦</span><b>#{i.id} · {i.container_name}</b><span className="badge">{i.diagnosis?.provider||t('providerPending')}</span></div><h3>{i.diagnosis?.cause}</h3><small>{t('confidence')}: {i.diagnosis?Math.round(i.diagnosis.confidence*100):0}%</small><ul>{i.diagnosis?.evidence.map((ev,k)=><li key={k}>{ev}</li>)}</ul></article>)}</section>}
        {page==='Approvals'&&<section className="panel"><div className="panel-head"><h2>{t('pendingApprovals')}</h2><span className="muted">{t('humanInLoop')}</span></div>{incidents.filter(i=>i.plan?.status==='proposed').map(i=><div className="approval" key={i.id}><div><h3>#{i.id} · {t('restartOf',{name:i.container_name})}</h3><p>{i.diagnosis?.cause}</p><small>{t('structuredAction',{id:i.container_id})}</small>{i.events.filter(e=>e.kind==='approval_requested').map((e,k)=><p className="event" key={k}><b>{t('agentRequested')}</b> · {e.detail} <span className="muted">{t('agentRequestNote')}</span></p>)}<p className="muted">{t('noSourceDiff')}</p></div><div><button className="approve" disabled={busy} onClick={()=>void decide(i.plan!.id,true)}>{t('approve')}</button><button disabled={busy} onClick={()=>void decide(i.plan!.id,false)}>{t('reject')}</button></div></div>)}{!incidents.some(i=>i.plan?.status==='proposed')&&<p className="empty">{t('noPlans')}</p>}</section>}
        {page==='Settings'&&<>
          {languagePanel}
          <section className="panel settings"><h2>{t('runtimeConfig')} <span className="badge">{t('readOnlyBadge')}</span></h2><p>{t('settingsBody')}</p>{settings&&Object.entries(settings).map(([key,value])=><div className="setting" key={key}><span>{t.dynamic(`setting.${key}`,key.replaceAll('_',' '))}</span><b>{settingValue(value)}</b></div>)}<button onClick={disconnect}>{t('disconnect')}</button></section>
        </>}
      </>}
    </main>
  </div>
}

if(document.getElementById('root'))createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>)
