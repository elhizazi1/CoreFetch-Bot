const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync(new URL('../site/store.js','file://'+__filename),'utf8');
const f=vm.runInNewContext(html.slice(html.indexOf('function activeCategory'),html.indexOf('function currentCategory'))+';({activeCategory,selectCategory,syncCategory})');
test('publisher, sort, query and license are not part of switching categories',()=>{
 const next=f.selectCategory('pending','beta','optional','source_unverified');
 assert.deepEqual({...next},{section:'pending',role:'unclassified',source:'source_unverified'});
 assert.deepEqual({...f.selectCategory('adb',next.section,next.role,next.source)},{section:'adb',role:'unclassified',source:'source_unverified'});
});
test('the two shared shortcuts mirror independent fields and do not override other active categories',()=>{
 assert.equal(f.activeCategory('','unclassified','source_unverified'),'pending');
 assert.equal(f.activeCategory('','optional','open_source'),'open');
 assert.equal(f.activeCategory('beta','unclassified','open_source'),'beta');
 assert.equal(f.syncCategory('pending','','source_unverified'),'');
 assert.equal(f.syncCategory('open','optional','source_available'),'');
 assert.equal(f.syncCategory('adb','optional','source_available'),'adb');
 assert.deepEqual({...f.selectCategory('open','recent','optional','source_unverified')},{section:'open',role:'optional',source:'open_source'});
});
test('All leaves unrelated filters alone; mirrored selection can be cleared',()=>{
 assert.deepEqual({...f.selectCategory('','beta','optional','source_unverified')},{section:'',role:'optional',source:'source_unverified'});
 assert.deepEqual({...f.selectCategory('','pending','unclassified','source_unverified')},{section:'',role:'',source:'source_unverified'});
 assert.deepEqual({...f.selectCategory('','open','optional','open_source')},{section:'',role:'optional',source:''});
});
