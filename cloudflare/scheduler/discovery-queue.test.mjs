import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {discoveryTick,localSlot,approvedSlug,COMMUNITY} from './discovery-queue.mjs';

const hour=3600000;
const epoch=Date.UTC(2026,5,10,9); // 10:00 Africa/Casablanca
const ISO=new Date(epoch-hour).toISOString(), member='example/candidate';
function db(t){
  const n=new DatabaseSync(':memory:');t.after(()=>n.close());
  const p=(sql,args=[])=>({
    bind(...params){return p(sql,params);},
    first:async()=>n.prepare(sql).get(...args)??null,
    all:async()=>({results:n.prepare(sql).all(...args)}),
    run:async()=>({meta:n.prepare(sql).run(...args)}),
    sync:()=>n.prepare(sql).run(...args)
  });
  return {prepare:p,async batch(stmts){n.exec('BEGIN');try{const values=stmts.map(x=>x.sync());n.exec('COMMIT');return values;}catch(e){n.exec('ROLLBACK');throw e;}}};
}
function make(t,{mode='live',found=true,community=true,busy=false}={}){
  const env={
    COREFETCH_DISCOVERY_MODE:mode,COREFETCH_GITHUB_TOKEN:'test',
    GITHUB_REPOSITORY:'owner/corefetch',GITHUB_WORKFLOW:'shizuku-catalog.yml',GITHUB_REF:'main',
    CATALOG_DB:db(t),ASSETS:{fetch:()=>Response.json({apps:[{repository:'already/public'}]})}
  };
  const sent=[],reqs=[];
  const request=async (url,options)=>{
    const u=new URL(url);assert.equal(u.origin,'https://api.github.com');reqs.push(u.pathname);
    if(u.pathname.startsWith('/search/repositories'))return Response.json({items:found?[{full_name:member,private:false,pushed_at:ISO},{full_name:'already/public',private:false,pushed_at:ISO},{full_name:'private/app',private:true,pushed_at:ISO}]:[],total_count:3});
    if(u.pathname==='/repos/'+COMMUNITY)return Response.json({private:false,full_name:COMMUNITY,owner:{id:123}});
    if(u.pathname.endsWith('/issues'))return Response.json(community?[{number:2,comments:2,labels:[{name:'catalog-approved'}]}]:[]);
    if(u.pathname.endsWith('/comments'))return Response.json([
      {user:{id:123},body:'/approve https://github.com/JingMatrix/LSPatch',created_at:ISO},
      {user:{id:987},body:'/approve https://github.com/fake/app',created_at:ISO}
    ]);
    if(u.pathname.endsWith('/runs'))return Response.json({workflow_runs:busy?[{status:'in_progress'}]:[]},{headers:{'x-ratelimit-remaining':'2999'}});
    if(u.pathname.endsWith('/dispatches')){sent.push(JSON.parse(options.body));return new Response(null,{status:204});}
    assert.fail(u.pathname);
  };
  return {env,request,sent,reqs};
}
test('window handles Casablanca local UTC offset and suspension without fixed offset',()=>{
  assert.equal(localSlot(epoch),'2026-06-10T10');
  assert.equal(localSlot(epoch+8*hour),'2026-06-10T18');
  assert.equal(localSlot(epoch+15*60000),null);
  assert.equal(localSlot(Date.UTC(2026,2,1,10)),'2026-03-01T10');
});
test('community approval must be a valid exact repository by the repository owner',()=>{
  assert.equal(approvedSlug({user:{id:123},body:'/approve https://github.com/JingMatrix/LSPatch'},123),'JingMatrix/LSPatch');
  assert.equal(approvedSlug({user:{id:124},body:'/approve https://github.com/JingMatrix/LSPatch'},123),null);
  assert.equal(approvedSlug({user:{id:123},body:'/approve https://github.com/JingMatrix/LSPatch/extra'},123),null);
});
test('hourly candidates queue without a runner; then one launch includes community and skips known/private repos',async t=>{
  const f=make(t);
  assert.equal((await discoveryTick({scheduledTime:epoch-hour},f.env,f.request)).status,'observed');
  assert.equal(f.sent.length,0);
  assert.equal((await discoveryTick({scheduledTime:epoch+60000},f.env,f.request)).status,'dispatched');
  assert.deepEqual(f.sent,[{ref:'main',inputs:{trigger_source:'cloudflare-discovery',discovery_repo:'JingMatrix/LSPatch,example/candidate'}}]);
  assert.equal((await discoveryTick({scheduledTime:epoch+120000},f.env,f.request)).status,'already_dispatched');
  assert.equal(f.sent.length,1);
});
test('empty candidates, busy writer and observe mode do not launch a runner',async t=>{
  for(const [cfg,status] of [[{found:false,community:false},'no_candidates'],[{busy:true},'writer_busy'],[{mode:'observe'},'observed']]){
    const f=make(t,cfg);
    assert.equal((await discoveryTick({scheduledTime:epoch},f.env,f.request)).status,status);
    assert.equal(f.sent.length,0);
  }
});
