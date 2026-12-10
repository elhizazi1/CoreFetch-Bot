const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync(new URL('../site/store.js','file://'+__filename),'utf-8');
const context=vm.createContext({});
const rows=vm.runInContext(
  html.slice(html.indexOf('const HORIZONTAL_PREVIEW'),html.indexOf('function fill()'))+';resultRowCount',context);
test('publisher matches fit two independent rails when both can hold four apps',()=>{
  assert.equal(rows(0,true),0);
  for(let n=1;n<8;n++)assert.equal(rows(n,true),1);
  for(const n of [8,9,10,24,463])assert.equal(rows(n,true),2);
});
test('small horizontal results use one row and larger results stay balanced',()=>{
  assert.equal(rows(0,false),0);
  for(let n=1;n<8;n++)assert.equal(rows(n,false),1);
  for(const [n,r] of [[8,2],[10,2],[12,3],[15,3],[16,4],[89,4]])assert.equal(rows(n,false),r);
});
