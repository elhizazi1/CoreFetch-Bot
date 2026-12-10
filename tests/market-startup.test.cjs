const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const text=name=>fs.readFileSync(new URL('../site/'+name,'file://'+__filename),'utf8');
const html=text('index.html'), bootstrap=text('bootstrap.js');
const en=JSON.parse(text('en.json'));
function sandbox(protocol,fetch){
 const routed=(path,options)=>path.endsWith('/en.json')?Promise.resolve({ok:true,json:async()=>en}):fetch(path,options);
 return vm.runInNewContext(bootstrap+'\n;({marketStartup,fetchMarketCatalog,languageStartup})',{location:{protocol},fetch:routed,AbortController,AbortSignal,URLSearchParams,setTimeout,clearTimeout});
}
test('market requests its catalog once, before reading the body',async()=>{
 const calls=[], data={apps:[{package:'org.example.market'}]};
 const {marketStartup}=sandbox('https:',async(path,options)=>{
   calls.push({path,options});return {ok:true,json:async()=>data};
 });
 assert.equal(calls.length,1);
 assert.equal(calls[0].path,'/catalog.json');
 assert.equal(calls[0].options.credentials,'same-origin');
 assert.equal((await marketStartup).data,data);
 assert.equal(calls.length,1);
});
test('failure is handled, and the loader can retry with a fresh request',async()=>{
 let calls=0;
 const {marketStartup,fetchMarketCatalog}=sandbox('http:',async()=>{
   calls++;return {ok:calls>1,json:async()=>({apps:[]})};
 });
 assert.equal(await marketStartup,null);
 assert.equal((await fetchMarketCatalog()).apps.length,0);
 assert.equal(calls,2);
});
test('file preview does not fetch and the market has no import controls',()=>{
 const {marketStartup}=sandbox('file:',()=>assert.fail('unexpected request'));
 assert.equal(marketStartup,null);
 assert.doesNotMatch(html+text('store.js'),/id="(?:pick|file|embeddedCatalog)"|\b(?:loadFile|openFile|dragDepth)\b/);
 assert.match(html,/id="cfPendingData"/);
});
test('homepage and details share one full-screen expressive indicator',()=>{
 const css=text('store.css');
 for(const markup of [html,text('details.html')]){
  assert.equal((markup.match(/id="marketLoader"/g)||[]).length,1);
  assert.match(markup,/class="expressive-loader-shape"/);
  assert.doesNotMatch(markup,/loader-meter/);
 }
 assert.match(css,/\.market-loader\s*\{[^}]*position:fixed;inset:0/);
 assert.match(css,/@keyframes expressive-morph/);
 assert.match(css,/prefers-reduced-motion:reduce\)\{\s*\.expressive-loader-shape,\.expressive-loader-shape path\{animation:none\}/);
});
test('show the Android handoff on phones and tablets, not PCs or desktop UA overrides',()=>{
 const js=text('store.js');
 const classify=vm.runInNewContext(js.slice(js.indexOf('function isAndroidTouchDevice'),js.indexOf('function setNativeLink'))+';isAndroidTouchDevice',{});
 assert.equal(classify('Android','Mozilla/5.0 (X11; Linux x86_64)',5),true);
 assert.equal(classify('','Mozilla/5.0 (Linux; Android 15; Tablet)',5),true);
 assert.equal(classify('Windows','Mozilla/5.0 (Linux; Android 16; Pixel)',5),false);
 assert.equal(classify('macOS','Mozilla/5.0 (Macintosh)',0),false);
 assert.equal(classify('','Mozilla/5.0 (Windows NT 10.0; Android)',1),false);
 assert.equal(classify('Android','Android',0),false);
});
