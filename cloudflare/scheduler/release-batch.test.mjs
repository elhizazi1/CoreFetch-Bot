import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readReleaseIndex,releaseShard,runReleaseBatch} from './release-batch.mjs';

const m=60_000,h=60*m,start=Math.floor(Date.UTC(2026,11,10,6,0)/(15*m))*15*m;
const defaultTag='v1';
const row=(repo='sample/app',signed=true)=>[repo,(start-h)/1000,defaultTag,signed];
const latest=(overrides={})=>({tagName:'v2',isDraft:false,isPrerelease:false,publishedAt:new Date(start-m).toISOString(),
  releaseAssets:{nodes:[{name:'app.apk'}]},...overrides});
const index=rows=>({priority:rows.slice(0,16),regular:rows.slice(16)});
const event=(minutes=0,extra={})=>({scheduledTime:start+minutes*m,...extra});
const minuteFor=name=>releaseShard(name);

function sqlite(t){
  const native=new DatabaseSync(':memory:');
  t.after(()=>native.close());
  const maker=(sql,args=[])=>({
    bind(...params){return maker(sql,params);},
    async run(){return native.prepare(sql).run(...args);},
    async all(){return {results:native.prepare(sql).all(...args)};},
    async first(){return native.prepare(sql).get(...args)??null;},
    exec(){return /^\s*(SELECT|WITH)/.test(sql)?{results:native.prepare(sql).all(...args)}:native.prepare(sql).run(...args);}
  });
  return {
    prepare:maker,
    async batch(statements){
      native.exec('BEGIN');
      try{const values=statements.map(item=>item.exec());native.exec('COMMIT');return values;}
      catch(error){native.exec('ROLLBACK');throw error;}
    },
    rows(table){return native.prepare('SELECT * FROM cf_release_batch_v1_'+table).all();}
  };
}
const fixture=(rows,db,mode='live')=>{
  const model={rows};
  return {model,env:{COREFETCH_FAST_RELEASE_MODE:mode,COREFETCH_GITHUB_TOKEN:'secret-test-only',
    GITHUB_REPOSITORY:'catalog/project',GITHUB_WORKFLOW:'shizuku-catalog.yml',GITHUB_REF:'main',
    ADS_DB:db, ASSETS:{fetch:async()=>Response.json(index(model.rows))}}};
};
function mock(state={}){
  const calls=[];
  const published=state.releases??new Map();
  const request=async(url,options)=>{
    assert.equal(new URL(url).origin,'https://api.github.com');
    assert.equal(options.redirect,'manual');
    if(url.endsWith('/graphql')){
      const query=JSON.parse(options.body).query;
      const names=[...query.matchAll(/(r\d+):repository\(owner:"([^"]+)",name:"([^"]+)"\)/g)];
      assert.ok(names.length<=32);
      const data={rateLimit:{remaining:state.remaining??2500,resetAt:new Date(start+h).toISOString()}};
      const errors=[];
      for(const [,alias,owner,repo] of names){
        const slug=owner+'/'+repo, release=published.get(slug);
        if(state.missing?.includes(slug)){
          data[alias]=null;errors.push({type:'NOT_FOUND',path:[alias]});
        }else data[alias]={nameWithOwner:slug,isPrivate:state.private?.includes(slug)??false,latestRelease:release??null};
      }
      calls.push(['graphql',names.map(([, ,o,r])=>o+'/'+r)]);
      if(state.graphqlFailure)return new Response(null,{status:503});
      return Response.json({data,errors});
    }
    if(url.includes('/runs?')){
      const kind=url.includes('storefront')?'site':'catalog';
      calls.push([kind]);
      return Response.json({workflow_runs:state.busy===kind?[{status:'in_progress'}]:[{status:'completed'}]},
        {headers:{'x-ratelimit-remaining':String(state.rest??2000)}});
    }
    if(url.endsWith('/shizuku-catalog.yml/dispatches')){
      calls.push(['dispatch',JSON.parse(options.body)]);
      if(state.throwDispatch)throw Error('network lost response');
      return new Response(null,{status:state.dispatchedStatus??204});
    }
    assert.fail('unexpected endpoint '+url);
  };
  return {calls,request};
}
const sends=calls=>calls.filter(row=>row[0]==='dispatch');

test('every eligible repository is covered exactly once in five ticks with at most 32 aliases per request',async()=>{
  const rows=Array.from({length:703},(_,i)=>row('public/project-'+i));
  rows.push(row('PUBLIC/PROJECT-7'),['invalid*value',0,'x',true]);
  const {env}=fixture(rows,undefined,'observe');
  const {calls,request}=mock();
  for(let tick=0;tick<5;tick++){
    const output=await runReleaseBatch(event(tick),env,request);
    assert.equal(output.status,'observed');
    assert.equal(output.invalid,1);assert.equal(output.examined,output.planned);
  }
  const seen=calls.flatMap(([,batch])=>batch.map(name=>name.toLowerCase()));
  assert.equal(seen.length,703);
  assert.equal(new Set(seen).size,703);
  assert.equal(sends(calls).length,0);
});

test('observation checks private and no-signature rows without queueing them or using action API when empty',async(t)=>{
  const db=sqlite(t),names=['public/old','public/no-baseline','public/private','public/nightly','public/missing','public/no-apk'];
  const {env}=fixture(names.map((name,i)=>row(name,i!==1)),db);
  const {calls,request}=mock({private:[names[2]],missing:[names[4]],releases:new Map([
    [names[0],latest({tagName:'v1'})],[names[1],latest()],[names[2],latest()],
    [names[3],latest({isPrerelease:true})],[names[5],latest({releaseAssets:{nodes:[{name:'file.zip'}]}})]
  ])});
  for(let tick=0;tick<5;tick++)assert.equal((await runReleaseBatch(event(tick),env,request)).status,'no_candidates');
  assert.deepEqual(db.rows('queue'),[]);
  assert.deepEqual(new Set(calls.map(x=>x[0])),new Set(['graphql']));
});

test('busy writer preserves queue; later dispatch is unique, capped at six and uses existing workflow inputs',async(t)=>{
  const db=sqlite(t),names=Array.from({length:100},(_,i)=>'public/rel-'+i).filter(name=>releaseShard(name)===0).slice(0,9);
  assert.equal(names.length,9);
  const {env}=fixture(names.map(name=>row(name)),db);
  const state={busy:'site',releases:new Map(names.map(name=>[name,latest()]))};
  const {calls,request}=mock(state);
  const initial=await runReleaseBatch(event(),env,request);
  assert.equal(initial.status,'storefront_busy');assert.equal(db.rows('queue').length,9);
  state.busy=null;
  const competing=await Promise.all([runReleaseBatch(event(2),env,request),runReleaseBatch(event(2),env,request)]);
  assert.ok(competing.some(x=>x.status==='dispatched'));
  assert.equal(sends(calls).length,1);
  const payload=sends(calls)[0][1];
  assert.equal(payload.ref,'main');
  assert.equal(payload.inputs.trigger_source,'cloudflare-fast-release');
  assert.equal(payload.inputs.publish_fast_release,'true');
  assert.equal(payload.inputs.fast_release_repo.split(',').length,6);
  assert.equal(db.rows('queue').length,9);
  assert.equal(db.rows('queue').filter(x=>x.attempts===1).length,6);
  assert.equal((await runReleaseBatch(event(3),env,request)).status,'slot_used');
  assert.equal(sends(calls).length,1);
  assert.equal((await runReleaseBatch(event(15),env,request)).status,'dispatched');
  assert.equal(sends(calls)[1][1].inputs.fast_release_repo.split(',').length,3);
});

test('deferred dispatch observes, deduplicates and waits for an open slot; index acknowledgement prunes even held row',async(t)=>{
  const db=sqlite(t),name='public/demo',tick=minuteFor(name);
  const {env,model}=fixture([row(name)],db);
  const {calls,request}=mock({releases:new Map([[name,latest()]])});
  assert.equal((await runReleaseBatch(event(tick,{deferDispatch:true}),env,request)).status,'dispatch_deferred');
  assert.equal((await runReleaseBatch(event(tick+5,{deferDispatch:true}),env,request)).status,'dispatch_deferred');
  assert.equal(db.rows('queue').length,1);
  assert.deepEqual(calls.map(x=>x[0]),['graphql','graphql']);
  assert.equal((await runReleaseBatch(event(tick+5),env,request)).status,'dispatched');
  model.rows=[[name,(start-m)/1000,'v2',true]];
  assert.equal((await runReleaseBatch(event(15),env,request)).status,'no_candidates');
  assert.deepEqual(db.rows('queue'),[]);
  assert.equal(sends(calls).length,1);
});

test('REST and GraphQL reserves defer GitHub and leave queued candidates durable',async(t)=>{
  const db=sqlite(t),name='public/demo',tick=minuteFor(name);
  const {env}=fixture([row(name)],db);
  const state={remaining:799,releases:new Map([[name,latest()]])};
  const {calls,request}=mock(state);
  assert.equal((await runReleaseBatch(event(tick),env,request)).status,'observation_incomplete');
  assert.equal(db.rows('queue').length,1);
  assert.equal((await runReleaseBatch(event(tick+5),env,request)).status,'graphql_reserve');
  assert.equal(calls.length,1);
  state.remaining=5000;state.rest=849;
  assert.equal((await runReleaseBatch(event(65+tick),env,request)).status,'rest_reserve');
  assert.equal(sends(calls).length,0);
  assert.equal(db.rows('queue')[0].attempts,0);
});

test('a lost dispatch response consumes a slot and holds rather than discards or immediately retrying the candidate',async(t)=>{
  const db=sqlite(t),name='public/demo',tick=minuteFor(name);
  const {env}=fixture([row(name)],db);
  const state={throwDispatch:true,releases:new Map([[name,latest()]])};
  const {calls,request}=mock(state);
  assert.equal((await runReleaseBatch(event(tick),env,request)).status,'dispatch_unknown');
  assert.equal(db.rows('queue')[0].attempts,1);
  assert.equal(db.rows('dispatch')[0].state,'unknown');
  assert.equal((await runReleaseBatch(event(15),env,request)).status,'no_candidates');
  assert.equal(sends(calls).length,1);
  state.throwDispatch=false;
  assert.equal((await runReleaseBatch(event(120+tick),env,request)).status,'dispatched');
  assert.equal(db.rows('queue')[0].attempts,2);
});

test('rechecks public/latest release and never dispatches an eligible queue row for a repository removed from the index',async(t)=>{
  const db=sqlite(t),name='public/demo',tick=minuteFor(name);
  const {env,model}=fixture([row(name)],db);
  const state={releases:new Map([[name,latest()]])};
  const {calls,request}=mock(state);
  await runReleaseBatch(event(tick,{deferDispatch:true}),env,request);
  model.rows=[];
  assert.equal((await runReleaseBatch(event(tick+1),env,request)).status,'no_candidates');
  model.rows=[row(name)];
  state.private=[name];
  assert.equal((await runReleaseBatch(event(tick+2),env,request)).status,'no_current_candidates');
  assert.equal(sends(calls).length,0);
  assert.equal(db.rows('queue').length,1);
});

test('invalid baseline, no database, and excluded mode fail safely',async()=>{
  const {env}=fixture([row()],undefined);
  const never=()=>assert.fail('unexpected GitHub call');
  assert.equal((await runReleaseBatch(event(),env,never)).status,'queue_not_configured');
  env.COREFETCH_FAST_RELEASE_MODE='off';
  assert.equal((await runReleaseBatch(event(),env,never)).status,'off');
  assert.equal(readReleaseIndex(index([['public/app',-1,'v1',true]])).invalid,1);
});

test('observer skips the next budget-limited tick in the same isolate without needing database writes',async()=>{
  const name='public/demo',tick=minuteFor(name);
  const {env}=fixture([row(name)],undefined,'observe');
  const {calls,request}=mock({remaining:799,releases:new Map([[name,latest()]])});
  assert.equal((await runReleaseBatch(event(tick),env,request)).status,'observation_incomplete');
  assert.equal((await runReleaseBatch(event(tick+5),env,request)).status,'graphql_reserve');
  assert.equal(calls.length,1);
});
