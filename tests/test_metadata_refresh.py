import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fast_release import batch_targets
from metadata_refresh import refresh_metadata
from ops.private_catalog_writer import targeted_metadata_patch

NAME='owner/demo'
SHA='a'*40
APP={'repository':NAME,'package':'dev.example.app','releaseTag':'v1','versionCode':1,
     'shortDescription':'old','longDescription':'retained','screenshots':['https://example.net/old.png'],
     'sources':{'shortDescription':'shizu_store.json','longDescription':'shizu_store.json','screenshots':'Fastlane'},
     'apk':{'download':'https://example.org/asset.apk'}}
STATE={'repos':{'8':{'repo':{'name':NAME,'branch':'main'},'apps':[APP]}}}

class Api:
    def __init__(self, sha=SHA):
        self.sha=sha
        self.downloads=[]
    def get(self,path):
        assert path=='/repos/'+NAME+'/commits/'+SHA
        return {'sha':self.sha},None
    def raw(self,path):
        assert '/'+SHA+'/' in path
        return ('{"package_name":"dev.example.app","short_description":"new copy",'
                '"screenshots":["shots/new.png"]}') if path.endswith('/shizu_store.json') else ''
    def download(self,url,path,limit):
        self.downloads.append(url)
        assert url=='https://codeload.github.com/'+NAME+'/zip/'+SHA
        path.write_bytes(b'fixture')

class Metadata(unittest.TestCase):
    def test_metadata_uses_exact_source_no_apk_and_updates_existing_listing(self):
        old=copy.deepcopy(STATE); staged=copy.deepcopy(STATE); api=Api()
        with patch('metadata_refresh.inspect',return_value={}),patch('metadata_refresh.fastlane_archive_text',return_value={}):
            self.assertEqual(refresh_metadata(api,staged,NAME,SHA),'metadata_checked')
        new=staged['repos']['8']['apps'][0]
        self.assertEqual(new['shortDescription'],'new copy')
        self.assertEqual(new['longDescription'],'retained')
        self.assertIn('/'+SHA+'/shots/new.png',new['screenshots'][0])
        self.assertEqual(len(api.downloads),1)
        public=lambda a:{k:v for k,v in a.items() if k!='sources'}
        merged, internal, count, checked=targeted_metadata_patch({'apps':[public(APP)]},
            {'apps':[public(new)]},old,staged,{NAME:SHA})
        self.assertEqual(count,1)
        self.assertEqual(checked,{NAME:SHA})
        self.assertEqual(internal['metadataChecked'],checked)
        self.assertEqual(merged['apps'][0]['releaseTag'],APP['releaseTag'])
        self.assertEqual(merged['apps'][0]['apk'],APP['apk'])
        self.assertEqual(merged['apps'][0]['screenshots'],new['screenshots'])
        new['apk']={'download':'https://example.org/spoof.apk'}
        with self.assertRaises(ValueError):
            targeted_metadata_patch({'apps':[public(APP)]},{'apps':[public(new)]},old,staged,{NAME:SHA})

    def test_failed_lookup_neither_acknowledges_nor_changes_state(self):
        state=copy.deepcopy(STATE)
        self.assertEqual(refresh_metadata(Api('b'*40),state,NAME,SHA),'deferred_metadata')
        self.assertEqual(state,STATE)

    def test_mixed_targets_are_bounded_and_conflicting_or_invalid_inputs_fail(self):
        self.assertEqual(batch_targets(f'{NAME}@{SHA},foo/bar'),((NAME,SHA),('foo/bar','')))
        for value in (f'{NAME}@head',f'{NAME}@{SHA},OWNER/DEMO',f'{NAME}@@{SHA}'):
            with self.assertRaises(ValueError):
                batch_targets(value)
