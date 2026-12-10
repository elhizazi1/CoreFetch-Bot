import json
import unittest
from unittest.mock import patch

import bot
from publisher_role import declared_roles
from test_catalog import BINARY, Fake, INFO, PKG


class PublisherRoleTest(unittest.TestCase):
    def parse(self, **metadata):
        return declared_roles(json.dumps(dict(package_name=PKG, **metadata)))

    def test_accept_explicit_role_and_optional_bullet_only(self):
        self.assertEqual(self.parse(shizuku_role='secondary'), {PKG:'secondary'})
        self.assertEqual(self.parse(requires_shizuku=False), {})
        self.assertEqual(self.parse(shizuku_role='mandatory', requires_shizuku=False), {})
        self.assertEqual(self.parse(shizuku_role='optional', shizukuRole='secondary'), {})
        self.assertEqual(self.parse(shizuku_role='optional', packageName='org.other.app'), {})
        self.assertEqual(self.parse(shizuku_role='optional', requires_shizuku=True), {})
        statement='- **Optional integrations:** Shizuku and Dhizuku can provide additional capabilities where supported.'
        self.assertEqual(self.parse(requires_shizuku=False, detailed_description=statement), {PKG:'optional'})
        self.assertEqual(self.parse(requires_shizuku=False, detailed_description='<!--\n'+statement+'\n-->'), {})
        self.assertEqual(self.parse(requires_shizuku=False, detailed_description='\u0060\u0060\u0060md\n'+statement+'\n\u0060\u0060\u0060'), {})
        self.assertEqual(self.parse(requires_shizuku=False, detailed_description='- Optional integrations: Shizuku is not supported.'), {})

    def test_cached_proof_promotes_and_retraction_removes_publisher_role(self):
        class Publisher(Fake):
            metadata={'package_name':PKG,'shizuku_role':'optional','requires_shizuku':False}
            def raw(self,url):
                return json.dumps(self.metadata) if url.endswith('shizu_store.json') else ''
        fake=Publisher()
        row={'repo':dict(INFO)}
        b=dict(BINARY,dexEvidenceRev=1,calls=[],obfuscatedCalls=['Lx;->permission'])
        with patch.object(bot,'inspect',side_effect=lambda k,p: {} if k=='source' else b.copy()):
            self.assertEqual(bot.check_repo(fake,row,6,10000),'review')
        fake.downloads.clear()
        self.assertEqual(bot.check_repo(fake,row,6,10001,refresh_publisher=True),'indexed')
        self.assertEqual(fake.downloads,[])
        self.assertEqual(row['apps'][0]['shizukuRole'],'optional')
        self.assertEqual(row['apps'][0]['roleSource'],'publisher')
        self.assertFalse(bot.needs_role_metadata(row))
        row['repo']['pushed']='2026-12-04'
        fake.metadata={'package_name':PKG,'requires_shizuku':False}
        with patch.object(bot,'inspect',return_value={}):
            self.assertEqual(bot.check_repo(fake,row,6,16000,refresh_publisher=True),'review')
        self.assertEqual(row['apps'],[])
        self.assertFalse(any(url.endswith('.apk') for url in fake.downloads))

    def test_metadata_cannot_admit_manifest_only_apk(self):
        fake=Fake()
        row={'repo':dict(INFO)}
        key=bot.role_metadata_key(row)
        row['publisherRoles']={'key':key,'roles':{PKG:'optional'},'pending':False}
        with patch.object(bot,'inspect',side_effect=lambda k,p: {} if k=='source' else dict(BINARY,calls=[])):
            self.assertEqual(bot.check_repo(fake,row,6,10000),'review')
        self.assertEqual(row['apps'],[])
