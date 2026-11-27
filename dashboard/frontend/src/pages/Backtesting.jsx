import React, { useEffect, useState } from 'react'
import createPlot from 'react-plotly.js/factory'
import Plotly from 'plotly.js/lib/core'
import scatter from 'plotly.js/lib/scatter'
import bar from 'plotly.js/lib/bar'
import histogram from 'plotly.js/lib/histogram'
import { api } from '../services/api'

Plotly.register([scatter, bar, histogram])
const Plot = createPlot(Plotly)
const strategies=['liquidity_sweep_fvg','liquidity_sweep_choch','bos_order_block','choch_order_block','displacement_fvg','liquidity_sweep_ob_fvg']
const fields={start:'Development start (UTC)',validation_start:'Forward start (UTC)',split:'Holdout start (UTC)',end:'End exclusive (UTC)',initial_balance:'Starting balance',risk_percent:'Risk per trade (%)',min_risk_reward:'Minimum reward/risk',spread_pips:'Spread (pips)',slippage_pips:'Slippage (pips)',commission_per_lot:'Commission per lot',cost_stress_multiplier:'Stress multiplier',execution_delay_seconds:'Signal delay (seconds)'}
const num=v=>typeof v==='number' && Number.isFinite(v) ? v.toLocaleString(undefined,{maximumFractionDigits:3}) : '—'
const utc=v=>v && Number.isFinite(Date.parse(v)) ? new Date(v).toISOString() : '—'
const title=s=>s.replaceAll('_',' ')
const message=e=>typeof e.response?.data?.detail==='string'?e.response.data.detail:e.message
async function download(url,name){
  const {data}=await api.get(url,{responseType:'blob'})
  const a=document.createElement('a');a.href=URL.createObjectURL(data);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
const measures=r=>({'Net return (%)':r.metrics.net_return_pct,'Net profit':r.metrics.net_profit,'Trades':r.ledger.length,'Win rate (%)':r.ledger.length?r.metrics.win_rate:null,'Profit factor (after costs)':r.metrics.profit_factor_after_costs,'Marked drawdown':r.marked_drawdown,'Expectancy':r.ledger.length?r.metrics.expectancy:null,'Average net / trade':r.ledger.length?r.metrics.net_profit/r.ledger.length:null})
function Charts({run}) {
  const [kind,choose]=useState('Closed equity')
  const m=run.metrics,ledger=run.ledger,curve=m.equity_curve||[]
  const pairs=obj=>({type:'bar',x:Object.keys(obj),y:Object.values(obj)})
  const groups=key=>ledger.reduce((map,t)=>({...map,[t[key]]:(map[t[key]]||0)+t.net_profit}),{})
  const charts={'Closed equity':{type:'scatter',mode:'lines',x:curve.map(p=>p.date),y:curve.map(p=>p.equity)},
    'Closed drawdown (%)':{type:'scatter',mode:'lines',x:curve.map(p=>p.date),y:curve.map(p=>p.drawdown_pct)},
    'Monthly return (%)':pairs(m.monthly_returns||{}),'Daily return (%)':pairs(m.daily_returns||{}),
    'Trade P&L distribution':{type:'histogram',x:ledger.map(t=>t.net_profit)},
    'Win / loss counts':pairs({Win:m.winning_trades,Loss:m.losing_trades,Flat:m.breakeven_trades}),
    'Strategy net P&L':pairs(groups('strategy')),'Direction net P&L':pairs(groups('direction')),'Regime net P&L':pairs(m.net_by_entry_regime||{}),'Session net P&L':pairs(m.net_by_entry_session||{}),
    'Holding hours':{type:'histogram',x:ledger.map(t=>(Date.parse(t.exit_time)-Date.parse(t.entry_time))/3600000)}}
  return <section className="card"><h3>Performance chart</h3><label>Series <select value={kind} onChange={e=>choose(e.target.value)}>{Object.keys(charts).map(k=><option key={k}>{k}</option>)}</select></label>
    {ledger.length?<Plot data={[charts[kind]]} layout={{title:{text:kind},height:360,autosize:true,margin:{l:60,t:45,r:20,b:65}}} style={{width:'100%'}} useResizeHandler config={{responsive:true,displaylogo:false,modeBarButtonsToRemove:['sendChartToCloud']}}/>:<p>No executions in this sample.</p>}</section>
}
const ledgerColumns=[
  ['Ticket',t=>t.ticket],['Entry UTC',t=>Date.parse(t.entry_time)],['Exit UTC',t=>Date.parse(t.exit_time)],
  ['Side',t=>t.direction],['Strategy',t=>t.strategy],['Entry',t=>t.entry_price],['Exit',t=>t.exit_price],
  ['SL',t=>t.sl],['TP',t=>t.tp],['Lots',t=>t.volume],['Gross',t=>t.gross_profit],
  ['Commission',t=>t.costs?.commission],['Swap',t=>t.costs?.swap],['Slippage',t=>t.costs?.slippage],
  ['Net',t=>t.net_profit],['Hours',t=>(Date.parse(t.exit_time)-Date.parse(t.entry_time))/3600000],['Reason',t=>t.exit_reason]]
function compareLedger(a,b,read,ascending){
  const x=read(a),y=read(b)
  const missing=v=>v==null || (typeof v==='number'&&!Number.isFinite(v))
  if(missing(x)||missing(y))return Number(missing(x))-Number(missing(y))
  const delta=typeof x==='number'&&typeof y==='number'?x-y:String(x).localeCompare(String(y))
  return ascending?delta:-delta
}
function Ledger({run}){
  const [side,S]=useState(''),[strat,T]=useState(''),[outcome,O]=useState(''),[start,A]=useState(''),[end,B]=useState(''),[page,P]=useState(0),[ticket,inspect]=useState(null)
  const [order,sort]=useState({index:1,ascending:true})
  const rows=run.ledger.filter(t=>(!side||side===t.direction)&&(!strat||strat===t.strategy)&&(!outcome||(t.net_profit>0?'Win':t.net_profit<0?'Loss':'Flat')===outcome)&&(!start||utc(t.entry_time).slice(0,10)>=start)&&(!end||utc(t.entry_time).slice(0,10)<=end))
  rows.sort((a,b)=>compareLedger(a,b,ledgerColumns[order.index][1],order.ascending))
  const visible=Math.min(page,Math.max(0,Math.ceil(rows.length/30)-1))
  const selector=(name,items,value,set)=><label>{name} <select value={value} onChange={e=>{set(e.target.value);P(0);inspect(null)}}><option value="">All</option>{items.map(k=><option key={k}>{k}</option>)}</select></label>
  return <section className="card"><h3>Trade ledger · {rows.length} matching</h3>
    {selector('Direction',['BUY','SELL'],side,S)} {selector('Strategy',run.strategies,strat,T)} {selector('Outcome',['Win','Loss','Flat'],outcome,O)}
    <label> From UTC <input type="date" value={start} onChange={e=>A(e.target.value)}/></label><label> Through UTC <input type="date" value={end} onChange={e=>B(e.target.value)}/></label>
    <div className="table-container"><table><thead><tr>{ledgerColumns.map(([label],index)=><th key={label} aria-sort={order.index===index?(order.ascending?'ascending':'descending'):'none'}><button type="button" className="btn" onClick={()=>{sort({index,ascending:index!==order.index||!order.ascending});P(0)}}>{label}{order.index===index?(order.ascending?' ↑':' ↓'):''}</button></th>)}</tr></thead>
    <tbody>{rows.slice(visible*30,(visible+1)*30).map(t=><tr key={t.ticket}><td><button className="btn" onClick={()=>inspect(t)}>{t.ticket}</button></td>{[utc(t.entry_time),utc(t.exit_time),t.direction,title(t.strategy),t.entry_price,t.exit_price,t.sl,t.tp,t.volume,t.gross_profit,t.costs?.commission,t.costs?.swap,t.costs?.slippage,t.net_profit,(Date.parse(t.exit_time)-Date.parse(t.entry_time))/3600000,t.exit_reason].map((v,i)=><td key={i}>{typeof v==='string'?v:num(v)}</td>)}</tr>)}</tbody></table></div>
    <button className="btn" disabled={!visible} onClick={()=>P(visible-1)}>Previous</button> <button className="btn" disabled={(visible+1)*30>=rows.length} onClick={()=>P(visible+1)}>Next</button>
    {ticket&&<details open><summary>Execution history · {ticket.ticket}</summary><pre style={{overflow:'auto'}}>{JSON.stringify(ticket,null,2)}</pre></details>}</section>
}
function Study({name,onPin,onError}){
  const [doc,D]=useState(null),[index,I]=useState(0)
  useEffect(()=>{let active=true;D(null);I(0);api.get('/api/replays/'+encodeURIComponent(name)+'/report.json').then(r=>{if(active){if(!r.data?.runs?.length)throw Error('No stored runs in report');D(r.data)}}).catch(e=>active&&onError(message(e)));return()=>{active=false}},[name,onError])
  if(!doc)return <p>Loading stored study…</p>
  const r=doc.runs[index]
  return <><section className="card"><h2>{doc.data.symbol} · {doc.data.source_frame} replay</h2><p>{doc.data.synthetic===true?'Synthetic input':doc.data.synthetic===false?'Imported history':'Origin not recorded'} · {doc.data.closed} completed bars · {doc.data.missing_grid_slots} missing grid slots</p><p>Declared source: {doc.data.broker || 'Not recorded'} · Source clock: {doc.data.timezone || 'Not recorded'} · Cutoff UTC: {utc(doc.data.as_of)}</p>
    <p>{doc.data.source_frame==='tick'?'Observed tick sequence; recorded quotes do not establish executable volume.':'Bar replay; the order of prices within a candle is unknown.'} Grid gaps can include scheduled closures.</p>
    <label>Evaluation <select value={index} onChange={e=>I(+e.target.value)}>{doc.runs.map((q,i)=><option key={i} value={i}>{q.label} · {q.strategies.map(title).join(', ')}</option>)}</select></label> <button className="btn" onClick={()=>onPin({name,index,r})}>Pin to comparison</button>
    <div className="grid grid-4">{Object.entries(measures(r)).map(([k,v])=><div key={k}><p>{k}</p><b>{num(v)}</b></div>)}</div>
    <details><summary>Reproduction inputs and cost model</summary><pre style={{overflow:'auto'}}>{JSON.stringify({dataset:doc.data,run_id:doc.run_id,release:doc.release_sha256,parameters:doc.parameters,assumptions:r.assumptions},null,2)}</pre></details>
    {['report.json','summary.csv','ledger.csv',...(doc.summary_pdf?['summary.pdf']:[])].map(f=><button key={f} className="btn" onClick={()=>download('/api/replays/'+encodeURIComponent(name)+'/'+f,f).catch(e=>onError(message(e)))}>{f}</button>)} <button className="btn" onClick={()=>window.print()}>Print / save PDF</button>
  </section><Charts run={r}/><Ledger key={name+index} run={r}/></>
}
export default function Backtesting(){
  const [sets,S]=useState([]),[catalog,C]=useState([]),[legacy,L]=useState([]),[saved,Q]=useState(null),[id,D]=useState(''),[form,F]=useState({}),[selected,T]=useState(strategies),[job,J]=useState(null),[study,V]=useState(''),[pins,P]=useState([]),[error,E]=useState(''),[busy,W]=useState(false)
  const pick=(key,items)=>{const dataset=items.find(d=>d.id===key);D(key);F({...dataset?.defaults,max_positions:dataset?.max_positions??null,risk_sensitivity:!!dataset?.risk_sensitivity})}
  useEffect(()=>{let live=true,timer,seen
    api.get('/api/history/datasets').then(({data})=>{if(live){S(data.datasets);if(data.datasets.length)pick(data.datasets[0].id,data.datasets)}}).catch(e=>live&&E(message(e)))
    api.get('/api/backtests').then(r=>live&&L(r.data.reports)).catch(e=>live&&E(message(e)))
    async function poll(){try{const {data}=await api.get('/api/history/job');if(!live)return;J(data);const key=data.state+data.id;if(seen!==key){const list=await api.get('/api/replays');if(live){C(list.data.reports);if(data.state==='completed')V(data.id);seen=key}}}catch(e){if(live)E(message(e))}finally{if(live)timer=setTimeout(poll,2500)}}poll();return()=>{live=false;clearTimeout(timer)}
  },[])
  const active=job?.state==='running'||job?.state==='cancelling'
  async function submit(e){e.preventDefault();W(true);E('');try{const {data}=await api.post('/api/history/job',{dataset:id,strategies:selected,...form});J(data)}catch(e){E(message(e))}finally{W(false)}}
  return <main className="page"><h1>Historical testing</h1><p>Replay imported prices against the shared strategy engine. Simulated results do not establish future profitability.</p>
    {error&&<div role="alert" className="card">{error} <button onClick={()=>E('')}>Dismiss</button></div>}
    <section className="card"><h2>Create a replay</h2>{!sets.length?<p>No reviewed datasets installed. Add a matching CSV and JSON profile to <code>data/historical/datasets</code> and reload.</p>:<form onSubmit={submit}><label>Dataset / symbol / original timeframe <select value={id} onChange={e=>pick(e.target.value,sets)}>{sets.map(d=><option key={d.id} value={d.id}>{d.id} · {d.symbol} · {d.frame} · {d.synthetic?'synthetic':'imported'}</option>)}</select></label><div className="grid grid-4">{Object.entries(fields).map(([k,label],i)=><label key={k}>{label}<input className="input" required type={i<4?'text':'number'} step="any" value={form[k]??''} onChange={e=>F({...form,[k]:i<4||e.target.value===''?e.target.value:+e.target.value})}/></label>)}</div>
    <label>Simulation position cap <input className="input" type="number" min="1" step="1" placeholder="Use configured limit" value={form.max_positions??''} onChange={e=>F({...form,max_positions:e.target.value===''?null:Number(e.target.value)})}/></label>
    <label><input type="checkbox" checked={!!form.risk_sensitivity} onChange={e=>F({...form,risk_sensitivity:e.target.checked})}/> Compare half-risk sizing in the development window</label>
    <fieldset><legend>Strategies</legend>{strategies.map(s=><label key={s}><input type="checkbox" checked={selected.includes(s)} onChange={()=>T(selected.includes(s)?selected.filter(q=>q!==s):[...selected,s])}/>{title(s)} </label>)}</fieldset>
    <button className="btn btn-primary" disabled={!job||active||busy||!selected.length}>Start replay</button></form>}
    {job?.state!=='idle'&&job&&<p aria-live="polite">{job.dataset} · {job.state} {job.progress?.total?job.progress.completed+'/'+job.progress.total+' periods and strategy sets':''} {job.reason} {active&&<button className="btn" onClick={()=>api.delete('/api/history/job/'+job.id).then(r=>J(r.data)).catch(e=>E(message(e)))}>Cancel replay</button>}</p>}</section>
    <section className="card"><h2>Stored studies</h2><select aria-label="Select stored study" value={study} onChange={e=>V(e.target.value)}><option value="">Select a study</option>{catalog.map(n=><option key={n}>{n}</option>)}</select>{!catalog.length&&<p>No completed studies.</p>}</section>
    {study&&<Study key={study} name={study} onError={E} onPin={p=>P(ps=>[...ps.filter(x=>x.name!==p.name||x.index!==p.index),p].slice(-4))}/>}
    {!!pins.length&&<section className="card"><h2>Compare evaluations</h2><div className="table-container"><table><thead><tr><th>Metric</th>{pins.map(p=><th key={p.name+p.index}>{p.name} · {p.r.label} · {p.r.strategies.join(', ')}</th>)}</tr></thead><tbody>{Object.keys(measures(pins[0].r)).map(k=><tr key={k}><th>{k}</th>{pins.map(p=><td key={p.name+p.index}>{num(measures(p.r)[k])}</td>)}</tr>)}<tr><th>Execution assumptions</th>{pins.map(p=><td key={p.name+p.index}><details><summary>Show</summary><pre>{JSON.stringify(p.r.assumptions,null,2)}</pre></details></td>)}</tr></tbody></table></div><button className="btn" onClick={()=>P([])}>Clear comparison</button></section>}
    {!!legacy.length&&<section className="card"><h2>Earlier database reports</h2>{legacy.map(r=><button className="btn" key={r.id} onClick={()=>api.get('/api/backtests/'+r.id).then(v=>Q(v.data)).catch(e=>E(message(e)))}>Report {r.id}</button>)}{saved&&<pre style={{overflow:'auto'}}>{JSON.stringify(saved,null,2)}</pre>}</section>}
  </main>
}
