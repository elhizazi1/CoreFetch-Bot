const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const text=name=>fs.readFileSync(new URL('../site/'+name,'file://'+__filename),'utf8');
const html=text('index.html')+text('details.html'),js=text('store.js'),ar=JSON.parse(text('ar.json')),en=JSON.parse(text('en.json')),zh=JSON.parse(text('zh.json'));
test('all interface keys exist in all three dictionaries and share their placeholders',()=>{
 const keys=new Set([
  ...Array.from(html.matchAll(/data-i18n(?:-[a-z-]+)?="([^"]+)"/g),m=>m[1]),
  ...Array.from(js.matchAll(/\bt\('([^']+)'/g),m=>m[1]),
  ...Object.keys(ar).filter(k=>!/(?:_(?:zero|one|two|few|many|other))$/.test(k))
 ]);
 const fields=str=>[...str.matchAll(/\{(\w+)\}/g)].map(m=>m[1]).sort();
 for(const k of keys){
  assert.ok(ar[k]&&en[k]&&zh[k],k);
  assert.deepEqual(fields(ar[k]),fields(en[k]),k);
  assert.deepEqual(fields(zh[k]),fields(en[k]),k);
 }
});
test('HTML has no inline executable script or stylesheet',()=>{
 assert.doesNotMatch(html,/<style\b|\sstyle=|<script(?![^>]+\bsrc=|[^>]+type="application\/json")[^>]*>/i);
 assert.match(html,/script-src 'self'; style-src 'self'/);
});
test('URL wins over saved language and the catalog request stays independent',async()=>{
 const run=(search,saved,fail=false)=>{
  const calls=[], values=new Map([['cfLanguage',saved]]);
  return {calls,values,start:vm.runInNewContext(text('bootstrap.js')+'\n;languageStartup',{
   location:{search,protocol:'https:'},URLSearchParams,AbortController,AbortSignal,setTimeout,clearTimeout,
   localStorage:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)},
   fetch:async path=>{calls.push(path);return {ok:!(fail&&path==='/zh.json'),json:async()=>path.includes('ar.json')?ar:path.includes('zh.json')?zh:en};}
  })};
 };
 const fallback=run('?lang=zh','ar',true);
 assert.equal((await fallback.start).language,'en');
 assert.deepEqual(fallback.calls,['/catalog.json','/zh.json','/en.json']);
 assert.equal(fallback.values.get('cfLanguage'),'zh');
 const defaultLang=run('?lang=es',null);
 assert.equal((await defaultLang.start).language,'en');
 const saved=run('','ar');
 assert.equal((await saved.start).language,'ar');
});
test('unfiltered home builds translated shelves with working section controls in both views',()=>{
 const code=js.slice(js.indexOf('function shelf(section)'),js.indexOf('const SPOT_BATCH='));
 for(const messages of [ar,en,zh])for(const view of ['store','grid']){
  const opened=[];
  const node=(tag,cls,text)=>({tag,cls,text,children:[],attributes:{},dataset:{},
   classList:{add(){}},append(...children){this.children.push(...children);},setAttribute(k,v){this.attributes[k]=v;}});
  const shelf=vm.runInNewContext(code+';shelf',{
   t:key=>messages[key],el:node,button:(text,onClick,cls)=>({...node('button',cls,text),onClick}),
   count:{format:String},view,HORIZONTAL_PREVIEW:7,GRID_PREVIEW:4,forward:1,nextArrow:'›',prevArrow:'‹',
   openSection:key=>opened.push(key),pcard:app=>node('article','pc',app),
  });
  const apps=Array.from({length:12},(_,i)=>'test.app.'+i);
  const result=shelf({key:'recent',title:messages.categoryRecent,items:apps});
  const [header,cards]=result.children,[heading,controls]=header.children,[more]=controls.children;
  assert.equal(result.attributes['aria-labelledby'],heading.id);
  assert.equal(heading.text,messages.categoryRecent);
  assert.equal(cards.children.length,view==='store'?7:4);
  assert.equal(more.text,messages.showMore);
  assert.equal(more.attributes['aria-label'],messages.showMorePrefix+messages.categoryRecent);
  assert.equal(controls.children.length,view==='store'?3:1);
  more.onClick();assert.deepEqual(opened,['recent']);
 }
});
test('stable sections precede unclassified and beta in the home and navigation source',()=>{
 const code=js.slice(js.indexOf('let sectionCache='),js.indexOf('const providerMotion='));
 const app={primary:{size:10,time:10},builds:[{source:'open_source',cats:['tools']}]};
 const sections=vm.runInNewContext(code+';sections()',{
  t:k=>en[k],catalog:[app],pendingCatalog:[app],betaCatalog:[app],statusCatalog:[app],
  CATL:{recent:'recent',open:'open',light:'light',status:'status'},CATS:[['tools','Tools']]
 });
 assert.equal(Array.from(sections,s=>s.key).join(','),'recent,light,open,tools,status,pending,beta');
});
test('theme is applied before the store starts and rejects unsupported modes',()=>{
 const attrs={},meta={};
 const boot=vm.runInNewContext(text('bootstrap.js')+'\n;({preferredMarketTheme,applyMarketTheme})',{
  document:{documentElement:{dataset:attrs},querySelector:()=>({setAttribute:(k,v)=>meta[k]=v})},
  window:{matchMedia:()=>({matches:true})},location:{protocol:'file:'},URLSearchParams,
  localStorage:{getItem:k=>k==='cfTheme'?'light':null},
 });
 assert.equal(attrs.theme,'light');
 const light=meta.content;
 boot.applyMarketTheme('system');assert.equal(attrs.theme,'system');assert.notEqual(meta.content,light);
 boot.applyMarketTheme('bogus');assert.equal(attrs.theme,'system');
});
test('branded loading status clears on completion and has an explicit watchdog fallback',()=>{
 const attrs={},region={},error={hidden:true};let next,cleared=0;
 const document={
  documentElement:{dataset:attrs},querySelector:()=>null,
  getElementById:id=>id==='marketStartupError'?error:id==='catalog'?{
   setAttribute:(k,v)=>region[k]=v,removeAttribute:k=>delete region[k],
  }:null,
 };
 const loader=vm.runInNewContext(text('bootstrap.js')+'\n;({showMarketLoading,finishMarketLoading})',{
  document,window:{matchMedia:()=>({matches:true})},location:{protocol:'file:'},URLSearchParams,
  setTimeout:(fn,ms)=>{assert.equal(ms,25000);next=fn;return 1;},clearTimeout:id=>{if(id)cleared++;},
 });
 loader.showMarketLoading();
 assert.ok('marketLoading' in attrs);assert.equal(region['aria-busy'],'true');assert.equal(error.hidden,true);
 loader.finishMarketLoading();
 assert.ok(!('marketLoading' in attrs));assert.equal(region['aria-busy'],undefined);assert.equal(cleared,1);
 loader.showMarketLoading();next();
 assert.ok(!('marketLoading' in attrs));assert.equal(error.hidden,false);
 loader.showMarketLoading();assert.equal(error.hidden,true);
});
