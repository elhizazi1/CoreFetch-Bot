const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync(new URL('../site/store.js','file://'+__filename),'utf-8');
const slice=(a,b)=>html.slice(html.indexOf(a),html.indexOf(b));
const {reflectedStep,shuffledSpotlight,spotlightPage}=vm.runInNewContext(
  slice('const SPOT_BATCH','function spotlight(list)')+slice('function reflectedStep','function providerTick')+
  ';({reflectedStep,shuffledSpotlight,spotlightPage})');
test('provider moves 1 to 9 and back with no wrap jump',()=>{
  let state=[0,1]; const route=[1];
  for(let i=0;i<17;i++){state=reflectedStep(...state,9);route.push(state[0]+1);}
  assert.deepEqual(route,[1,2,3,4,5,6,7,8,9,8,7,6,5,4,3,2,1,2]);
});
test('shuffle covers every card and compact indicator advances in groups of five',()=>{
  const items=Array.from({length:19},(_,i)=>i);const deck=Array.from(shuffledSpotlight(items,()=>0.2));
  assert.equal(new Set(deck).size,items.length);
  assert.notDeepEqual(deck,items);
  assert.deepEqual([...spotlightPage(4,19)],[5,5,1,4]);
  assert.deepEqual([...spotlightPage(5,19)],[1,5,2,4]);
  assert.deepEqual([...spotlightPage(18,19)],[4,4,4,4]);
});
