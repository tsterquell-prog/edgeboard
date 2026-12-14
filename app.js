const ESPN='https://site.api.espn.com/apis/site/v2/sports/';
const LEAGUES={
  nfl:{name:'NFL',week:true,urls:()=>[ESPN+'football/nfl/scoreboard']},
  ncaaf:{name:'CFB',week:true,urls:()=>[ESPN+'football/college-football/scoreboard?limit=200',ESPN+'football/college-football/scoreboard?seasontype=3&limit=200',ESPN+'football/college-football/scoreboard?groups=81&limit=200']},
  ncaab:{name:'CBB',urls:d=>[ESPN+`basketball/mens-college-basketball/scoreboard?dates=${d}&groups=50&limit=400`]},
  nhl:{name:'NHL',urls:d=>[ESPN+`hockey/nhl/scoreboard?dates=${d}`]},
};
const TZ='America/Chicago';
const S={league:'top',filter:'plays',q:'',date:todayCT(),picks:null,cache:{},timer:null};

function todayCT(){return new Intl.DateTimeFormat('en-CA',{timeZone:TZ}).format(new Date())}
function addDays(iso,n){const d=new Date(iso+'T12:00:00');d.setDate(d.getDate()+n);return d.toISOString().slice(0,10)}
function ctDate(ts){return new Intl.DateTimeFormat('en-CA',{timeZone:TZ}).format(new Date(ts))}
function fmtTime(ts){return new Date(ts).toLocaleTimeString('en-US',{timeZone:TZ,hour:'numeric',minute:'2-digit'})+' CT'}
function fmtDay(iso){return new Date(iso+'T12:00:00').toLocaleDateString('en-US',{weekday:'long',month:'short',day:'numeric'})}
function imp(m){m=parseFloat(String(m).replace(/even/i,'100'));if(!isFinite(m))return null;return m>0?100/(m+100):-m/(-m+100)}
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

async function loadPicks(){
  S.details=null;
  try{const r=await fetch('./data/picks.json?v='+Date.now(),{cache:'no-store'});S.picks=await r.json()}catch(e){S.picks={games:{}}}
  const g=S.picks.generated;
  document.getElementById('stamp').textContent=g?('Analysis '+new Date(g).toLocaleString('en-US',{timeZone:TZ,month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})+' CT'):'No analysis file yet';
}
async function loadLeague(lg){
  const L=LEAGUES[lg],d=S.date.replaceAll('-',''),key=lg+(L.week?'':d);
  const evs={};
  const res=await Promise.allSettled(L.urls(d).map(u=>fetch(u).then(r=>r.json())));
  res.forEach(r=>{if(r.status==='fulfilled')(r.value.events||[]).forEach(e=>evs[e.id]=e)});
  const reached=res.some(r=>r.status==='fulfilled'&&r.value&&Array.isArray(r.value.events));
  if(!reached){try{const r=await fetch(`./data/espn_${lg}.json?v=`+Date.now());const j=await r.json();(j.events||[]).forEach(e=>evs[e.id]=e);S.snapshot=j.fetched}catch(e){}}
  let list=Object.values(evs).map(e=>parse(e,lg));
  if(L.week){const end=addDays(S.date,6);list=list.filter(g=>g.day>=S.date&&g.day<=end)}
  else list=list.filter(g=>g.day===S.date);
  list.sort((a,b)=>a.ts-b.ts);
  S.cache[key]=list;return list;
}
function side(c,lg){
  const t=c.team||{};const rk=c.curatedRank?.current;
  return {abbr:t.abbreviation,name:(lg==='ncaab'||lg==='ncaaf')?(t.shortDisplayName||t.location):(t.shortDisplayName||t.name),logo:t.logo,rec:c.records?.[0]?.summary||'',rank:rk&&rk<26?rk:null,score:c.score};
}
function parse(e,lg){
  const c=e.competitions[0],cs={};c.competitors.forEach(x=>cs[x.homeAway]=x);
  const o=(c.odds||[])[0]||{},ml=o.moneyline||{};
  const am=ml.away?.close?.odds??o.awayTeamOdds?.moneyLine,hm=ml.home?.close?.odds??o.homeTeamOdds?.moneyLine;
  let fa=null,fh=null;const ia=imp(am),ih=imp(hm);if(ia&&ih){fa=ia/(ia+ih)*100;fh=ih/(ia+ih)*100}
  const st=e.status?.type||c.status?.type||{};
  return {id:e.id,lg,ts:new Date(e.date).getTime(),day:ctDate(e.date),state:st.state,detail:st.shortDetail||st.detail||'',
    away:side(cs.away,lg),home:side(cs.home,lg),am,hm,fa,fh,
    spread:o.details||'',ou:o.overUnder,prov:o.provider?.name||'',neutral:c.neutralSite,
    note:(c.notes||[])[0]?.headline||'',link:(e.links||[]).find(l=>(l.rel||[]).includes('summary'))?.href};
}
function pickFor(g){return S.picks?.games?.[g.id]||null}
function isPlay(p){return p&&(p.rating==='Value'||p.rating==='Lean')}
function edgeOf(g,p){if(!p||!p.side)return null;const m=p.side==='away'?p.modelAway:p.modelHome,f=p.side==='away'?(g.fa??p.fairAway):(g.fh??p.fairHome);return m!=null&&f!=null?m-f:null}

function teamRow(t,ml,fair,model,isAway,g){
  const sc=g.state!=='pre'&&t.score!=null?`<span class="num big">${esc(t.score)}</span>`:`<span class="num">${ml!=null?esc(ml):'–'}</span>`;
  return `<div class="team">${t.logo?`<img src="${esc(t.logo)}" alt="" loading="lazy">`:''}${t.rank?`<span class="rk">${t.rank}</span>`:''}<span class="nm">${esc(t.name)}</span><span class="rec">${esc(t.rec)}</span></div>
  ${sc}<span class="num">${fair!=null?Math.round(fair)+'¢':'–'}</span><span class="num ${model!=null&&fair!=null&&model-fair>=2.5?'edge-pos':''}">${model!=null?Math.round(model)+'%':'–'}</span>`;
}
function card(g){
  const p=pickFor(g),cls=p?.rating==='Value'?'value':p?.rating==='Lean'?'lean':'';
  const status=g.state==='in'?`<span class="live">${esc(g.detail)}</span>`:g.state==='post'?esc(g.detail):fmtTime(g.ts)+(LEAGUES[g.lg].week?' · '+new Date(g.ts).toLocaleDateString('en-US',{timeZone:TZ,weekday:'short'}):'');
  const net=p&&(p.netAway||p.netHome)?`<span>NET <b>${p.netAway??'–'}</b> / <b>${p.netHome??'–'}</b></span>`:'';
  const kal=p&&(p.kalshiAway!=null||p.kalshiHome!=null)?`<span>Kalshi <b>${p.kalshiAway??'–'}¢</b> / <b>${p.kalshiHome??'–'}¢</b></span>`:'';
  const netE=p&&p.netEdge!=null&&p.side?`<span>After fee <b>${p.netEdge>0?'+':''}${p.netEdge} pts</b></span>`:'';
  const mods=p?.models?Object.entries(p.models).map(([k,v])=>`<span>${esc(k)} <b>${Math.round(v[0])}/${Math.round(v[1])}%</b></span>`).join(''):'';
  const e=edgeOf(g,p);
  let pk='';
  if(p&&p.pick){pk=`<div class="pick"><span class="badge b-${esc(p.rating)}">${esc(p.rating)}</span><span class="pt">${esc(p.pick)}</span>${p.buyAt?`<span class="buy">buy ≤ <b>${p.buyAt}¢</b></span>`:''}</div>`}
  const note=p?.note?`<p class="note">${esc(p.note)}</p>`:'';
  const src=[...(p?.sources||[]),...(g.link?[['ESPN game page',g.link]]:[])].map(([n,u])=>`<a href="${esc(u)}" target="_blank" rel="noopener">${esc(n)}</a>`).join('');
  return `<article class="card ${cls}" data-id="${esc(g.id)}">
  <div class="meta"><span><span class="lg">${LEAGUES[g.lg].name}</span>${esc(g.note)}</span><span>${status}</span></div>
  <div class="grid"><span></span><span class="gh">${g.state==='pre'?'ML':'Score'}</span><span class="gh">Fair</span><span class="gh">Model</span>
  ${teamRow(g.away,g.am,g.fa,p?.modelAway,true,g)}${teamRow(g.home,g.hm,g.fh,p?.modelHome,false,g)}</div>
  <div class="lines">${g.spread?`<span>Line <b>${esc(g.spread)}</b></span>`:''}${g.ou?`<span>Total <b>${esc(g.ou)}</b></span>`:''}${e!=null?`<span>Edge <b>${e>0?'+':''}${e.toFixed(1)} pts</b></span>`:''}${netE}${kal}${mods}${net}${g.neutral?'<span>Neutral site</span>':''}</div>
  ${pk}${note}${src?`<div class="src">${src}</div>`:''}<button class="more" aria-expanded="false">Details${p?.sideLeans?` · <b>${p.sideLeans} spread/total lean${p.sideLeans>1?'s':''}</b>`:''} ▾</button><div class="detail" hidden></div></article>`;
}
async function loadDetails(){
  if(S.details)return S.details;
  try{const r=await fetch('./data/details.json?v='+Date.now(),{cache:'no-store'});S.details=(await r.json()).games||{}}catch(e){S.details={}}
  return S.details;
}
function detailHTML(d,g){
  if(!d)return '<p class="muted dsm">No details for this game yet (it may have started or have no lines).</p>';
  const A=esc(g.away.name),H=esc(g.home.name);let h='';
  if(d.leans?.length){
    h+=`<h4>Spread &amp; total</h4><div class="dl">`+d.leans.map(r=>`<div class="lr ${r.rating==='Lean'?'lean':''}"><span class="badge b-${esc(r.rating)}">${esc(r.rating)}</span><span class="lp">${esc(r.pick)}</span><span class="num">fair ${Math.round(r.fair)}¢ · ${esc(r.src)} ${r.price}¢ · <b>${r.edge>0?'+':''}${r.edge}</b>${r.buyAt&&r.rating==='Lean'?` · buy ≤ ${r.buyAt}¢`:''}</span></div>`).join('')+`</div><p class="muted dsm">${esc(d.leans[0].line)}. Pinnacle pulled once a day at 8 AM; edges are after Kalshi's fee.</p>`;
  } else if(!d.pinnacle) h+='<p class="muted dsm">No Pinnacle line for this game, so no spread/total lean.</p>';
  if(d.injuries){h+=`<h4>Injuries</h4><div class="two"><div><b>${A}</b>${(d.injuries.away||['None listed']).map(x=>`<div>${esc(x)}</div>`).join('')}</div><div><b>${H}</b>${(d.injuries.home||['None listed']).map(x=>`<div>${esc(x)}</div>`).join('')}</div></div>`}
  if(d.last5){h+=`<h4>Last 5</h4><div class="two"><div><b>${A}</b>${(d.last5.away||[]).map(x=>`<div class="num sm">${esc(x)}</div>`).join('')}</div><div><b>${H}</b>${(d.last5.home||[]).map(x=>`<div class="num sm">${esc(x)}</div>`).join('')}</div></div>`}
  if(d.series?.length)h+=`<h4>Season series</h4><p class="dsm">${d.series.map(esc).join(' · ')}</p>`;
  if(d.stats?.length)h+=`<h4>Team stats</h4><table class="st"><tr><th></th><th>${A}</th><th>${H}</th></tr>${d.stats.map(([k,a,b])=>`<tr><td>${esc(k)}</td><td class="num">${esc(a)}</td><td class="num">${esc(b)}</td></tr>`).join('')}</table>`;
  return h||'<p class="muted dsm">ESPN has no extra details for this game.</p>';
}
document.getElementById('list').addEventListener('click',async e=>{
  const b=e.target.closest('button.more');if(!b)return;
  const card=b.closest('.card'),box=card.querySelector('.detail');
  if(!box.hidden){box.hidden=true;b.setAttribute('aria-expanded','false');return}
  box.hidden=false;b.setAttribute('aria-expanded','true');box.innerHTML='<p class="muted dsm">Loading…</p>';
  const d=(await loadDetails())[card.dataset.id];
  const g=S.lastList?.find(x=>x.id===card.dataset.id)||{away:{name:'Away'},home:{name:'Home'}};
  box.innerHTML=detailHTML(d,g);
});
function filterList(list){
  const q=S.q.trim().toLowerCase();
  return list.filter(g=>{
    if(q&&!(g.away.name+' '+g.home.name+' '+g.away.abbr+' '+g.home.abbr).toLowerCase().includes(q))return false;
    if(S.filter==='plays')return isPlay(pickFor(g));
    if(S.filter==='live')return g.state==='in';
    return true;
  });
}
function groupByDay(list){
  let out='',cur='';
  list.forEach(g=>{if(g.day!==cur){cur=g.day;out+=`<h2 class="day">${fmtDay(g.day)}</h2>`}out+=card(g)});
  return out;
}
async function render(){
  S.snapshot=null;
  const el=document.getElementById('list');
  el.innerHTML='<div class="skel"></div><div class="skel"></div><div class="skel"></div>';
  const lgs=S.league==='top'?Object.keys(LEAGUES):[S.league];
  const all=(await Promise.all(lgs.map(l=>loadLeague(l).catch(()=>[])))).flat();
  S.lastList=all;
  let list=filterList(all);
  if(S.league==='top'){
    if(S.filter==='plays'){
      const rank={Value:0,Lean:1};
      list.sort((a,b)=>(rank[pickFor(a).rating]-rank[pickFor(b).rating])||((pickFor(b).netEdge??edgeOf(b,pickFor(b))??0)-(pickFor(a).netEdge??edgeOf(a,pickFor(a))??0)));
      el.innerHTML=list.length?`<h2 class="day">Best plays · ${list.length}</h2>`+list.map(card).join(''):empty(all);
    } else {list.sort((a,b)=>a.ts-b.ts);el.innerHTML=list.length?groupByDay(list):empty(all)}
  } else el.innerHTML=list.length?groupByDay(list):empty(all);
  banner();
  clearInterval(S.timer);
  if(all.some(g=>g.state==='in'))S.timer=setInterval(()=>{if(document.visibilityState==='visible')render()},60000);
}
function empty(all){
  if(!all.length)return `<div class="empty">No games on ${fmtDay(S.date)}.</div>`;
  if(S.filter==='plays')return `<div class="empty">No rated plays for this view.<br>Switch to <b>All games</b> to see fair prices for all ${all.length} games.</div>`;
  if(S.filter==='live')return `<div class="empty">No games in progress right now.</div>`;
  return `<div class="empty">No matches.</div>`;
}
function banner(){
  const b=document.getElementById('banner'),p=S.picks;let msg='';
  const today=todayCT();
  if(!p?.generated)msg='The analysis file is missing. Live lines and fair prices still load.';
  else if(p.slateDate!==S.date&&S.date!==today)msg=`Picks cover the ${fmtDay(p.slateDate)} slate. Other dates show live lines and fair prices only.`;
  else if(p.slateDate<today)msg=`Today's analysis hasn't posted yet (last run ${fmtDay(p.slateDate)}). It usually lands by 9:30 AM CT.`;
  if(S.snapshot)msg=(msg?msg+' ':'')+`Lines and Kalshi prices as of ${new Date(S.snapshot).toLocaleTimeString('en-US',{timeZone:TZ,hour:'numeric',minute:'2-digit'})} CT (refreshed every 30 min). Check the price on Kalshi before buying.`;
  if(p?.notes&&p.slateDate===S.date)msg=(msg?msg+' ':'')+p.notes;
  b.hidden=!msg;b.textContent=msg;
}
function setDate(iso){S.date=iso;document.getElementById('dateLabel').textContent=iso===todayCT()?'Today · '+fmtDay(iso):fmtDay(iso);render()}

document.getElementById('tabs').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
  document.querySelectorAll('#tabs button').forEach(x=>x.classList.toggle('on',x===b));S.league=b.dataset.l;render();scrollTo(0,0)});
document.getElementById('seg').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
  document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x===b));S.filter=b.dataset.f;render()});
let qt;document.getElementById('q').addEventListener('input',e=>{S.q=e.target.value;clearTimeout(qt);qt=setTimeout(render,200)});
document.getElementById('prev').onclick=()=>setDate(addDays(S.date,-1));
document.getElementById('next').onclick=()=>setDate(addDays(S.date,1));
document.getElementById('today').onclick=()=>setDate(todayCT());
document.getElementById('refresh').onclick=async e=>{const b=e.currentTarget;b.classList.add('spin');await loadPicks();await render();b.classList.remove('spin')};
document.addEventListener('visibilitychange',async()=>{if(document.visibilityState==='visible'){if(S.date<todayCT())S.date=todayCT();await loadPicks();setDate(S.date)}});
(async()=>{await loadPicks();setDate(S.date)})();
