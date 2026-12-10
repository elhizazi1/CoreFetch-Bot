const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const js=fs.readFileSync(new URL('../site/store.js','file://'+__filename),'utf8');
const panels=vm.runInNewContext(js.slice(js.indexOf('function browsePanels('),js.indexOf('function render(){'))+';browsePanels');
test('home gives each layout its own discovery panels',()=>{
 for(const [mode,expected] of [
  ['store',{spot:true,hero:false,providers:true}],
  ['grid',{spot:false,hero:false,providers:true}],
  ['list',{spot:false,hero:false,providers:false}],
 ])assert.deepEqual({...panels(mode,false,true,true)},expected,mode);
});
test('filtered views suppress the discovery banner without changing the provider policy',()=>{
 for(const mode of ['store','grid','list']){
  assert.deepEqual({...panels(mode,true,true,true)},{spot:false,hero:false,providers:mode!=='list'});
  assert.deepEqual({...panels(mode,false,false,false)},{spot:false,hero:mode==='store',providers:false});
 }
});
