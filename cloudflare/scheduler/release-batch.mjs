// Release observations are independent of discovery and never retrieve APK bytes.
// The existing writer still verifies and signs off on every catalog change.
const MINUTE=60_000, SLOT=15*MINUTE, SHARDS=5, ALIASES=32, MAX_SEND=6;
const INDEX_LIMIT=5_000, INDEX_BYTES=1_000_000, READ_PAGE=10_000;
const GRAPHQL_RESERVE=800, REST_RESERVE=850;
const REPO=/^[a-z0-9][a-z0-9-]{0,38}\/[a-z0-9_.-]{1,100}$/i;
const validRepo=name=>typeof name==='string'&&REPO.test(name)&&! /\/\.{1,2}$/.test(name);
const validTag=tag=>typeof tag==='string'&&tag.length>0&&tag.length<=120&&!/[\x00-\x1f\x7f]/.test(tag);
const validRow=row=>Array.isArray(row)&&(row.length===3||row.length===4&&typeof row[3]==='boolean')&&
  validRepo(row[0])&&Number.isSafeInteger(row[1])&&row[1]>=0&&Number.isSafeInteger(row[1]*1000)&&validTag(row[2]);
const lower=name=>name.toLowerCase();
// In observe mode do not initialize a queue. A warm isolate can still avoid
// spending more requests after GitHub says it is inside the reserve.
const observerBackoff=new WeakMap();
const result=(status,fields={})=>{console.info('CoreFetch release batch',status,JSON.stringify(fields));return {status,...fields};};

export function readReleaseIndex(value) {
  const {priority,regular}=Array.isArray(value)?{priority:[],regular:value}:value??{};
  if(!Array.isArray(priority)||!Array.isArray(regular)||priority.length+regular.length>INDEX_LIMIT)return null;
  const entries=new Map();
  let invalid=0;
  for(const row of [...priority,...regular]){
    if(!validRow(row)){invalid++;continue;}
    const key=lower(row[0]), old=entries.get(key);
    if(!old){entries.set(key,row);continue;}
    const best=row[1]>old[1]?row:old;
    // A duplicated conflicting baseline must not promote the repository to writable.
    entries.set(key,[best[0],best[1],best[2],old[3]===true&&row[3]===true&&old[1]===row[1]&&old[2]===row[2]]);
  }
  return {entries,invalid};
}
export function releaseShard(repo) {
  let hash=2166136261;
  for(const char of lower(repo))hash=Math.imul(hash^char.charCodeAt(0),16777619);
  return (hash>>>0)%SHARDS;
}
const releaseHint=(data,row,epoch)=>{
  if(data?.isPrivate!==false||lower(String(data.nameWithOwner))!==lower(row[0]))return null;
  const release=data.latestRelease;
  if(!release||release.isDraft!==false||release.isPrerelease!==false||!validTag(release.tagName)||release.tagName===row[2])return null;
  const published=Date.parse(release.publishedAt);
  if(!(published>row[1]*1000&&published<=epoch+5*MINUTE)||!release.releaseAssets?.nodes?.some(a=>typeof a?.name==='string'&&/\.apk$/i.test(a.name)))return null;
  return {repo:row[0],key:lower(row[0]),tag:release.tagName,published};
};
const CHUNKS=(list,n)=>Array.from({length:Math.ceil(list.length/n)},(_,i)=>list.slice(i*n,(i+1)*n));

const SCHEMA=[
  `CREATE TABLE IF NOT EXISTS cf_release_batch_v1_queue (
    repo_key TEXT NOT NULL, tag TEXT NOT NULL, repo TEXT NOT NULL, published INTEGER NOT NULL,
    seen INTEGER NOT NULL, ready INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    slot INTEGER, PRIMARY KEY (repo_key, tag))`,
  'CREATE INDEX IF NOT EXISTS cf_release_batch_v1_ready ON cf_release_batch_v1_queue (ready, seen)',
  `CREATE TABLE IF NOT EXISTS cf_release_batch_v1_dispatch (
    slot INTEGER PRIMARY KEY, claim TEXT NOT NULL, state TEXT NOT NULL, started INTEGER NOT NULL)`,
  'CREATE TABLE IF NOT EXISTS cf_release_batch_v1_pause (kind TEXT PRIMARY KEY, until_epoch INTEGER NOT NULL)'
];
const p=(db,sql,args=[])=>args.length?db.prepare(sql).bind(...args):db.prepare(sql);
const run=(db,sql,args)=>p(db,sql,args).run();
const all=async(db,sql,args)=>(await p(db,sql,args).all()).results??[];
const first=(db,sql,args)=>p(db,sql,args).first();
const initialize=db=>db.batch(SCHEMA.map(sql=>p(db,sql)));
const pause=(db,kind,until)=>run(db,`INSERT INTO cf_release_batch_v1_pause(kind,until_epoch) VALUES(?,?)
  ON CONFLICT(kind) DO UPDATE SET until_epoch=MAX(until_epoch,excluded.until_epoch)`,[kind,until]);
const paused=async(db,kind,epoch)=>db&&(await first(db,'SELECT until_epoch FROM cf_release_batch_v1_pause WHERE kind=?',[kind]))?.until_epoch>epoch;
const nextReset=(raw,epoch,fallback=15*MINUTE)=>{
  const time=typeof raw==='string'&&/^\d+$/.test(raw)?Number(raw)*1000:Date.parse(raw);
  return Number.isFinite(time)&&time>epoch&&time<=epoch+2*3600e3?time+MINUTE:epoch+fallback;
};
async function enqueue(db,rows,epoch){
  if(!rows.length)return;
  const statements=CHUNKS(rows,16).map(group=>p(db,`INSERT INTO cf_release_batch_v1_queue
   (repo_key,tag,repo,published,seen,ready) VALUES ${group.map(()=>'(?,?,?,?,?,?)').join(',')}
   ON CONFLICT(repo_key,tag) DO NOTHING`,group.flatMap(x=>[x.key,x.tag,x.repo,x.published,epoch,epoch])));
  await db.batch(statements);
}
const superseded=(row,baseline)=>baseline&&(baseline[2]===row.tag||baseline[1]*1000>=row.published);
async function pending(db,index,epoch){
  // Reconcile ready and held items, including accepted writers whose index has finally propagated.
  // Cap per tick and rotate the ready reads by last attempt; never drop merely because an API is unavailable.
  if(epoch%(5*MINUTE)<MINUTE){
    const rows=await all(db,'SELECT repo_key,tag,published FROM cf_release_batch_v1_queue ORDER BY seen DESC LIMIT 10000');
    const done=rows.filter(row=>superseded(row,index.get(row.repo_key)));
    if(done.length)await db.batch(CHUNKS(done,40).map(group=>p(db,`DELETE FROM cf_release_batch_v1_queue
      WHERE (repo_key,tag) IN (${group.map(()=>'(?,?)').join(',')})`,group.flatMap(x=>[x.repo_key,x.tag]))));
    await run(db,'DELETE FROM cf_release_batch_v1_dispatch WHERE started<?',[epoch-3*86400e3]);
  }
  // Rank only actionable rows; retain observed versions until the index acknowledges them.
  const ready=await all(db,`SELECT repo_key,tag,repo,published,attempts FROM cf_release_batch_v1_queue
    WHERE ready<=? ORDER BY ready,seen,published DESC LIMIT ?`,[epoch,READ_PAGE]);
  const seen=new Set(),selected=[];
  for(const row of ready){
    const baseline=index.get(row.repo_key);
    if(baseline?.[3]!==true||superseded(row,baseline)||seen.has(row.repo_key))continue;
    seen.add(row.repo_key);selected.push(row);
    if(selected.length===12)break;
  }
  return selected;
}
async function hold(db,rows,until){
  if(!rows.length)return;
  await run(db,`UPDATE cf_release_batch_v1_queue SET ready=MAX(ready,?)
    WHERE (repo_key,tag) IN (${rows.map(()=>'(?,?)').join(',')})`,[until,...rows.flatMap(x=>[x.repo_key,x.tag])]);
}
async function reserve(db,slot,epoch,rows) {
  const claim=crypto.randomUUID();
  const values=rows.flatMap(x=>[x.repo_key,x.tag]);
  const ops=await db.batch([
    p(db,`INSERT INTO cf_release_batch_v1_dispatch(slot,claim,state,started) VALUES(?,?,'reserved',?)
      ON CONFLICT(slot) DO NOTHING`,[slot,claim,epoch]),
    p(db,`UPDATE cf_release_batch_v1_queue SET attempts=attempts+1,ready=?+(3600000 * MIN(attempts,22)),slot=?
      WHERE ready<=? AND (repo_key,tag) IN (${rows.map(()=>'(?,?)').join(',')})
      AND EXISTS(SELECT 1 FROM cf_release_batch_v1_dispatch WHERE slot=? AND claim=?)`,
      [epoch+2*3600e3,slot,epoch,...values,slot,claim]),
    p(db,`SELECT q.repo,q.repo_key,q.tag,q.attempts FROM cf_release_batch_v1_queue q
      JOIN cf_release_batch_v1_dispatch s ON s.slot=q.slot WHERE s.slot=? AND s.claim=? ORDER BY q.repo_key`,[slot,claim])
  ]);
  return ops[2]?.results??[];
}
const finish=(db,slot,state)=>run(db,'UPDATE cf_release_batch_v1_dispatch SET state=? WHERE slot=?',[state,slot]);
const retryFor=(response,epoch)=>{
  const header=response.headers.get('retry-after');
  return header&&/^\d+$/.test(header)?epoch+Math.min(Number(header)*1000,2*3600e3)+MINUTE:
    nextReset(response.headers.get('x-ratelimit-reset'),epoch);
};
function github(env,request){
  const headers={Authorization:'Bearer '+env.COREFETCH_GITHUB_TOKEN.trim(),Accept:'application/vnd.github+json',
    'Content-Type':'application/json','User-Agent':'CoreFetch-Release-Watch'};
  return (path,body)=>request('https://api.github.com'+path,{redirect:'manual',headers,
    ...(body?{method:'POST',body:JSON.stringify(body)}:{})});
}
async function observe(call,batch,epoch){
  const query='{rateLimit{remaining resetAt} '+batch.map(([slug],i)=>{
    const [owner,name]=slug.split('/').map(x=>JSON.stringify(x));
    return `r${i}:repository(owner:${owner},name:${name}){nameWithOwner isPrivate latestRelease{tagName publishedAt isDraft isPrerelease releaseAssets(first:24){nodes{name}}}}`;
  }).join(' ')+'}';
  try{
    const response=await call('/graphql',{query});
    if(!response.ok)return {failure:true,blocked:[401,403,429].includes(response.status)?retryFor(response,epoch):null};
    const payload=await response.json(),data=payload.data,limit=data?.rateLimit;
    if(!data||!Number.isInteger(limit?.remaining))return {failure:true};
    const found=new Map();
    let missing=0, unavailable=0;
    const failed=new Set(), notFound=new Set();
    let malformedError=false;
    for(const error of Array.isArray(payload.errors)?payload.errors:[]){
      const alias=error?.path?.[0];
      if(typeof alias!=='string'||!/^r\d+$/.test(alias)){malformedError=true;continue;}
      if(error.type==='NOT_FOUND'&&error.path.length===1&&data[alias]===null)notFound.add(alias);
      else failed.add(alias);
    }
    if(malformedError)return {failure:true,blocked:limit.remaining<GRAPHQL_RESERVE?nextReset(limit.resetAt,epoch):null};
    batch.forEach((row,i)=>{
      const alias='r'+i,node=data[alias];
      if(notFound.has(alias)){missing++;return;}
      if(failed.has(alias)||typeof node?.isPrivate!=='boolean'||lower(String(node?.nameWithOwner))!==lower(row[0])){unavailable++;return;}
      found.set(lower(row[0]),releaseHint(node,row,epoch));
    });
    return {found,missing,unavailable,blocked:limit.remaining<GRAPHQL_RESERVE?nextReset(limit.resetAt,epoch):null};
  }catch{return {failure:true};}
}
async function writersIdle(call,origin,epoch){
  for(const name of ['shizuku-catalog.yml','corefetch-storefront.yml']){
    try{
      const response=await call(origin+name+'/runs?per_page=20');
      if(!response.ok)return {status:'writer_status_unavailable',blocked:[401,403,429].includes(response.status)?retryFor(response,epoch):null};
      const rest=response.headers.get('x-ratelimit-remaining');
      if(!rest||!/^\d+$/.test(rest)||Number(rest)<REST_RESERVE)return {status:'rest_reserve',blocked:retryFor(response,epoch)};
      const list=(await response.json()).workflow_runs;
      if(!Array.isArray(list))return {status:'writer_status_unavailable'};
      if(list.some(row=>row.status!=='completed'))return {status:name==='shizuku-catalog.yml'?'catalog_busy':'storefront_busy'};
    }catch{return {status:'writer_status_unavailable'};}
  }
  return null;
}

export async function runReleaseBatch(event,env,request=fetch){
  const mode=env.COREFETCH_FAST_RELEASE_MODE;
  if(mode!=='observe'&&mode!=='live')return {status:'off'};
  const epoch=event.scheduledTime;
  const token=env.COREFETCH_GITHUB_TOKEN, ref=env.GITHUB_REF, repo=env.GITHUB_REPOSITORY;
  if(!(typeof token==='string'&&token.trim())||!Number.isSafeInteger(epoch)||epoch<0||!env.ASSETS?.fetch||
     (mode==='live'&&(!validRepo(repo)||typeof ref!=='string'||!ref.trim()||ref!==ref.trim()||env.GITHUB_WORKFLOW!=='shizuku-catalog.yml')))return result('configuration_missing');
  const db=mode==='live'?(env.CATALOG_DB??env.ADS_DB):null;
  if(mode==='live'&&!db?.batch)return result('queue_not_configured');
  let index;
  try{
    const response=await env.ASSETS.fetch(new Request('https://corefetch.siwane.xyz/release-watch.json'));
    if(!response.ok)return result('index_not_ready');
    const body=await response.text();
    if(body.length>INDEX_BYTES)return result('index_out_of_bounds');
    index=readReleaseIndex(JSON.parse(body));
    if(!index)return result('index_invalid');
  }catch{return result('index_not_ready');}
  const shard=Math.floor(epoch/MINUTE)%SHARDS;
  const batch=[...index.entries.values()].filter(row=>releaseShard(row[0])===shard);
  const stats={shard,eligible:index.entries.size,invalid:index.invalid,planned:batch.length,examined:0,
    missing:0,unavailable:0,candidates:0,verifiedBaseline:0};
  const call=github(env,request),observations=new Map();
  let stop=false;
  try{
    if(db)await initialize(db);
    if((mode==='observe'&&(observerBackoff.get(env)||0)>epoch)||await paused(db,'graphql',epoch))return result('graphql_reserve',{...stats,unavailable:stats.planned});
    for(const group of CHUNKS(batch,ALIASES)){
      const reply=await observe(call,group,epoch);
      if(reply.failure){
        stats.unavailable+=group.length;
        if(db)await pause(db,'graphql',reply.blocked||epoch+2*MINUTE);
        else observerBackoff.set(env,reply.blocked||epoch+2*MINUTE);
        stop=true;break;
      }
      stats.examined+=reply.found.size+reply.missing;stats.missing+=reply.missing;stats.unavailable+=reply.unavailable;
      const verified=[];
      for(const [key,hint] of reply.found){
        observations.set(key,hint);
        if(hint){stats.candidates++;if(index.entries.get(key)[3]===true){stats.verifiedBaseline++;verified.push(hint);}}
      }
      if(db)await enqueue(db,verified,epoch);
      if(reply.blocked){
        if(db)await pause(db,'graphql',reply.blocked);
        else observerBackoff.set(env,reply.blocked);
        stop=true;break;
      }
    }
    stats.unavailable+=Math.max(0,stats.planned-stats.examined-stats.unavailable);
    if(mode==='observe')return result(stop||stats.unavailable?'observation_incomplete':'observed',stats);
    if(stop)return result('observation_incomplete',stats);
    if(event.deferDispatch===true)return result('dispatch_deferred',stats);
    const slot=Math.floor(epoch/SLOT);
    // An obsolete ScheduledEvent may still finish its survey, but it must not
    // create a writer in the wall-clock slot belonging to another invocation.
    const isLate=()=>typeof event.cron==='string'&&Math.floor(Date.now()/SLOT)!==slot;
    if(isLate())return result('late_dispatch_deferred',stats);
    if(await first(db,'SELECT slot FROM cf_release_batch_v1_dispatch WHERE slot=?',[slot]))return result('slot_used',stats);
    const ready=await pending(db,index.entries,epoch);
    if(!ready.length)return result('no_candidates',stats);
    if(await paused(db,'writer',epoch))return result('writer_backoff',stats);
    const origin='/repos/'+repo+'/actions/workflows/';
    const notIdle=await writersIdle(call,origin,epoch);
    if(notIdle){
      await pause(db,'writer',notIdle.blocked||epoch+2*MINUTE);
      return result(notIdle.status,stats);
    }
    const recheck=ready.filter(row=>!observations.has(row.repo_key));
    if(recheck.length){
      const reply=await observe(call,recheck.map(row=>index.entries.get(row.repo_key)),epoch);
      if(reply.failure||reply.blocked){
        await pause(db,'graphql',reply.blocked||epoch+2*MINUTE);
        return result('recheck_deferred',stats);
      }
      for(const [key,hint] of reply.found)observations.set(key,hint);
    }
    const selected=[],stale=[];
    for(const row of ready){
      const latest=observations.get(row.repo_key);
      if(latest?.tag!==row.tag){stale.push(row);continue;}
      if(selected.length<MAX_SEND)selected.push(row);
    }
    if(stale.length)await hold(db,stale,epoch+30*MINUTE);
    if(!selected.length)return result('no_current_candidates',stats);
    if(isLate())return result('late_dispatch_deferred',stats);
    const claimed=await reserve(db,slot,epoch,selected);
    if(!claimed.length)return result('slot_used',stats);
    let response;
    try{
      response=await call(origin+'shizuku-catalog.yml/dispatches',{ref,inputs:{fast_release_repo:claimed.map(row=>row.repo).join(','),
        publish_fast_release:'true',trigger_source:'cloudflare-fast-release'}});
    }catch{
      await finish(db,slot,'unknown');
      return result('dispatch_unknown',{...stats,held:claimed.length});
    }
    if([200,204].includes(response.status)){
      await finish(db,slot,'accepted');
      return result('dispatched',{...stats,dispatched:claimed.length});
    }
    const uncertain=response.status>=500;
    await finish(db,slot,uncertain?'unknown':'refused');
    if([401,403,429].includes(response.status))await pause(db,'writer',retryFor(response,epoch));
    return result(uncertain?'dispatch_unknown':'dispatch_refused',{...stats,held:claimed.length,code:response.status});
  }catch{return result('queue_unavailable',stats);}
}
