import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from datetime import date
from unittest.mock import patch

import bot
from inspect_app import source

PKG = 'dev.example.demo'
SHA = 'b' * 40
NAME = 'test/tool'
INFO = {'name':NAME,'description':'fallback','branch':'main','license':'MIT','pushed':'2026-12-02'}
BINARY = {'package':PKG,'versionCode':'42','versionName':'2.1.9','debuggable':False,'split':False,'testOnly':False,
          'manifest':['ShizukuProvider'],'dexComplete':True,'calls':['Lapp/Test;->request'],'alts':{}}
RELS = [{'id':1,'tag_name':'v2.2.0','body':'Release note','html_url':'https://github.com/test/tool/releases/tag/v2.2.0','assets':[
    {'id':2,'name':'tool-release.apk','size':100,'state':'uploaded','browser_download_url':'https://github.com/test/tool/releases/download/v2.2.0/tool-release.apk','digest':'sha256:'+'a'*64}]}]

class Fake:
    def __init__(self, rels=RELS):
        self.reads=[]
        self.downloads=[]
        self.rels=rels
    def get(self,path,etag=None):
        self.reads.append(path)
        if '/commits/' in path:
            return {'sha':SHA},None
        return (None if etag else self.rels),'W/"1"'
    def download(self,url,path,limit):
        self.downloads.append(url)
        path.write_bytes(b'fake')
        return 'a'*64
    def raw(self,url):
        if url.endswith('shizu_store.json'):
            return json.dumps({'package_name':PKG,'name':'Catalog title','short_description':'Manifest short','requires_shizuku':True})
        if url.endswith('full_description.txt'):
            return 'Fastlane long.'
        if url.endswith('/changelogs/42.txt'):
            return 'Fastlane changelog for version 42.'
        if url.endswith('README.md'):
            return '# Fallback title\n\n![banner](assets/banner.png)\n\nREADME fallback would fill unspecified descriptions.'
        return ''

def src(role='mandatory'):
    return {'modules':{'app':{'ids':[PKG],'code':['app/src/main/X.kt'],'manifest':['ShizukuProvider'],'calls':['app/src/main/X.kt'],'alts':({'root':['app/src/main/X.kt']} if role=='optional' else {})}},
            'metadata_paths':['fastlane/metadata/android/en-US/full_description.txt','fastlane/metadata/android/en-US/changelogs/42.txt']}

class TestCatalog(unittest.TestCase):
    def scan(self, fake=None, row=None, binary=None, sc=None):
        a=fake or Fake()
        row=row or {'repo':dict(INFO)}
        b=dict(BINARY) if binary is None else binary
        sc=src() if sc is None else sc
        with patch.object(bot,'inspect',side_effect=lambda k,p:sc if k=='source' else b.copy()):
            state=bot.check_repo(a,row,6,1770000000)
        return a,row,state
    def test_first_then_etag(self):
        a,row,state=self.scan()
        self.assertEqual(state,'indexed')
        self.assertEqual(len(a.downloads),2)
        self.assertIn('/zip/'+SHA,a.downloads[0])
        app=row['apps'][0]
        self.assertEqual((app['package'],app['version'],app['versionCode'],app['versionName']),(PKG,'2.2.0','42','2.1.9'))
        self.assertEqual(app['sourceType'],'open_source')
        self.assertEqual(app['name'],'Catalog title')
        self.assertEqual(app['shortDescription'],'Manifest short')
        self.assertEqual(app['longDescription'],'Fastlane long.')
        self.assertEqual(app['changelog'],'Fastlane changelog for version 42.')
        self.assertTrue(app['banner'].endswith('assets/banner.png'))
        self.assertEqual(app['shizukuRole'],'mandatory')
        _,_,again=self.scan(a,row)
        self.assertEqual(again,'unchanged')
        self.assertEqual(len(a.downloads),2)
    def test_binary_role_stays_review_without_other_engine(self):
        _,row,state=self.scan(sc={})
        self.assertEqual(state,'review')
        self.assertEqual(row['apps'],[])
    def test_binary_optional_no_source(self):
        _,row,state=self.scan(binary=dict(BINARY,alts={'root':['test']}),sc={})
        self.assertEqual(state,'indexed')
        self.assertEqual(row['apps'][0]['sourceType'],'no_source_found')
        self.assertEqual(row['apps'][0]['shizukuRole'],'optional')
    def test_source_optional_and_reviewed_secondary(self):
        _,row,_=self.scan(sc=src('optional'))
        self.assertEqual(row['apps'][0]['shizukuRole'],'optional')
        _,row,_=self.scan(row={'repo':dict(INFO),'submission':{'package':PKG,'role':'secondary','evidence':'Only affects one auxiliary feature.'}},sc={})
        self.assertEqual(row['apps'][0]['shizukuRole'],'secondary')
    def test_release_filters(self):
        r=RELS[0]
        self.assertFalse(bot.apk_assets(dict(r,prerelease=True)))
        self.assertFalse(bot.apk_assets(dict(r,draft=True)))
        self.assertFalse(bot.apk_assets(dict(r,assets=[dict(r['assets'][0],name='tool-debug.apk')])))
        self.assertFalse(bot.apk_assets(dict(r,assets=[dict(r['assets'][0],browser_download_url='https://attacker.example/tool.apk')])))
        _,row,state=self.scan(binary=dict(BINARY,debuggable=True))
        self.assertEqual(state,'review')
        self.assertEqual(row['apps'],[])
    def test_topic_manifest_alone_never_admits(self):
        _,row,state=self.scan(binary=dict(BINARY,calls=[]),sc={})
        self.assertEqual(state,'review')
        self.assertEqual(row['apps'],[])
    def test_asset_replacement_fingerprint(self):
        r=RELS[0]; a=r['assets'][0]
        self.assertNotEqual(bot.fingerprint(r,a),bot.fingerprint(r,dict(a,digest='sha256:changed')))
    def test_source_module_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'fixture.zip'
            with zipfile.ZipFile(p,'w') as z:
                z.writestr('repo/app/build.gradle.kts','android { defaultConfig { applicationId = "'+PKG+'" } }')
                z.writestr('repo/app/src/main/java/Foo.kt','import rikka.shizuku.Shizuku\nfun x(){ Shizuku.requestPermission(4); Shell.cmd("id") }')
                z.writestr('repo/app/src/main/AndroidManifest.xml','<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application><provider android:name="rikka.shizuku.ShizukuProvider"/></application></manifest>')
                z.writestr('repo/fastlane/metadata/android/en-US/title.txt','App')
                z.writestr('repo/demo/src/main/X.kt','import rikka.shizuku.Shizuku\nShizuku.requestPermission(4)')
            s=source(p)
            self.assertEqual(s['modules']['app']['ids'],[PKG])
            self.assertIn('root',s['modules']['app']['alts'])
            self.assertEqual(s['modules']['app']['manifest'],['ShizukuProvider'])
            self.assertNotIn('demo',s['modules'])
            self.assertTrue(s['metadata_paths'])
    def test_discovery_splits_and_resumes(self):
        class Search:
            def get(self,p):
                return ({'incomplete_results':False,'total_count':1501,'items':[]},None)
        state=bot.randata()
        bot.discover(Search(),state,date(2026,12,3))
        self.assertTrue(state['discovery'])
        self.assertTrue(state['coverageWarnings'])
        self.assertIsNone(state.get('fullDate'))
    def test_render_and_json(self):
        _,row,_=self.scan()
        row['last']=1
        row['apps'][0]['name']='<script>alert(1)</script>'
        st=bot.randata()
        st['repos']['1']=row
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            run={'at':'2026-12-03','newRepositories':1,'newApps':1,'checked':1,'apiRequests':2,'status':'completed'}
            bot.emit(st,out,run)
            self.assertIn('&lt;script&gt;', (out/'index.html').read_text())
            self.assertEqual(bot.obj(out/'open-source.json')[0]['package'],PKG)
            self.assertEqual(bot.obj(out/'report.json')['totalApps'],1)

if __name__=='__main__':
    unittest.main()
