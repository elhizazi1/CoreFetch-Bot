const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const html=fs.readFileSync(new URL('../site/store.js','file://'+__filename),'utf-8');
const grouping=html.slice(html.indexOf('const editionLabels='),html.indexOf('function matchProject'));
const {groupProjects,editionLabel}=vm.runInNewContext(grouping+';({groupProjects,editionLabel})',{
  t:k=>require('../site/ar.json')[k],has:(o,k)=>Object.hasOwn(o,k),collator:new Intl.Collator('en')
});
const apkName='Pulse-2.0.59-32bit.apk', certificate='a'.repeat(64);
const make=(pk, extra={})=>({repo:'xUmutKx/Pulse',pk,n:'Pulse',apkName,certificate,...extra});
const primary=make('com.umutk.pulse');
const ai=make('com.umutk.pulse.ai');
const blackout=make('com.umutk.pulse.blackout');
test('verified Pulse editions form one card, with every download retained',()=>{
  const rows=[blackout,ai,primary].map((a,i)=>({...a,apk:'edition-'+i}));
  const result=groupProjects(rows);
  assert.equal(result.length,1);
  assert.equal(result[0].primary.pk,primary.pk);
  assert.equal(JSON.stringify(result[0].builds.map(a=>a.apk)),JSON.stringify(['edition-2','edition-1','edition-0']));
  assert.match(editionLabel(primary),/32-bit/);assert.match(editionLabel(ai),/AI/);assert.match(editionLabel(blackout),/Blackout/);
});
test('similar name, unlisted package, unverified signer and changed signer do not merge',()=>{
  for(const row of [make(ai.pk,{repo:'other/Pulse'}),make(ai.pk,{certificate:'b'.repeat(64)}),
       make(ai.pk,{certificate:''}),make('com.umutk.pulse.other')]){
    assert.equal(groupProjects([primary,row]).length,2);
  }
});

test('publisher standalone modules are grouped only with the verified main app and exact release assets',()=>{
  const modules=['calendar','clock','code','contacts'];
  const moduleFor=name=>{
    const apkName='Pulse-'+name+'-2.0.59.960.apk',tag='v2.0.59';
    return make('com.umutk.pulse.'+name,{apkName,tag,apk:'https://github.com/xUmutKx/Pulse/releases/download/'+tag+'/'+apkName});
  };
  const family=[...modules.map(moduleFor),blackout,ai,primary];
  const result=groupProjects(family);
  assert.equal(result.length,1);
  assert.equal(result[0].builds.length,7);
  assert.match(editionLabel(moduleFor('calendar')),/Calendar.*تطبيق مستقل/);
  const mismatch={...moduleFor('calendar'),apkName:'Pulse-code-2.0.59.960.apk'};
  const unsafe={...moduleFor('calendar'),apk:'https://example.org/not-upstream.apk'};
  assert.equal(groupProjects([primary,mismatch]).length,2);
  assert.equal(groupProjects([primary,unsafe]).length,2);
  assert.equal(groupProjects(modules.map(moduleFor)).length,4);
});
