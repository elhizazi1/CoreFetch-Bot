import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree.ElementTree import fromstring

import bot
from fdroid_feed import indexed_permissions
from manifest_permissions import from_manifest, sanitize, sdk_from_manifest, sdk_levels
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "site"))
from build_public import asset as public_asset


class PermissionTests(unittest.TestCase):
    def test_declarations_not_definitions_or_grants(self):
        root=fromstring('''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
        <permission android:name="org.example.DEFINITION"/>
        <uses-permission android:name="android.permission.INTERNET"/>
        <uses-permission-sdk-23 android:name="android.permission.CAMERA" android:maxSdkVersion="32"/>
        <uses-permission-sdk-m android:name="android.permission.CAMERA" android:maxSdkVersion="32"/>
        <application android:permission="org.example.COMPONENT"/>
        </manifest>''')
        self.assertEqual(from_manifest(root),[
            {'name':'android.permission.CAMERA','minSdk':23,'maxSdk':32},
            {'name':'android.permission.INTERNET'}])
        self.assertEqual(from_manifest(fromstring('<manifest/>')),[])
        self.assertIsNone(from_manifest(fromstring('<manifest><uses-permission/></manifest>')))

    def test_sdk_levels_are_explicit_and_not_permission_caps(self):
        root=fromstring("""<manifest xmlns:android="http://schemas.android.com/apk/res/android">
          <uses-sdk android:minSdkVersion="0x18" android:targetSdkVersion="37"/>
          <uses-permission android:name="android.permission.CAMERA" android:maxSdkVersion="32"/>
          </manifest>""")
        self.assertEqual(sdk_from_manifest(root),{'minSdkVersion':24,'targetSdkVersion':37})
        self.assertEqual(sdk_from_manifest(fromstring('<manifest/>')),{})
        self.assertEqual(sdk_levels({'minSdkVersion':True,'targetSdkVersion':'37'}),{})
        self.assertEqual(sdk_levels({'minSdkVersion':37,'targetSdkVersion':24}),{})

    def test_signed_store_declarations_have_same_shape(self):
        self.assertIsNone(indexed_permissions({}))
        self.assertEqual(indexed_permissions({'usesPermission':[]}),[])
        self.assertEqual(indexed_permissions({'usesPermission':[{'name':'android.permission.CAMERA','maxSdkVersion':32}]}),
                         [{'name':'android.permission.CAMERA','maxSdk':32}])
        self.assertIsNone(sanitize([{'name':'android.permission.CAMERA','minSdk':True}]))

    def test_old_catalog_backfills_exact_hash_and_keeps_other_edition_unassumed(self):
        sha='a'*64
        def asset(name, digest):
            return dict(name=name,id=name,sha256=digest,size=100,
                        download=f'https://github.com/dev/app/releases/download/v1/{name}')
        phone=asset('phone.apk',sha)
        phone['manifestPermissions']=[]  # Older checkpoints already had permissions.
        tv=asset('tv.apk','b'*64)
        app=dict(package='org.example.app',releaseTag='v1',apk=phone,variants=[tv])
        row={'repo':{'name':'dev/app'},'apps':[app]}
        class Api:
            def check(self):pass
            def download(self,url,path,limit):
                return sha
        with patch('bot.inspect',return_value={'package':'org.example.app','manifestPermissions':[], 'minSdkVersion':24, 'targetSdkVersion':37}) as inspect:
            self.assertEqual(bot.refresh_manifest_permissions(Api(),[row],max_apps=1),1)
            self.assertEqual(phone['manifestPermissions'],[])
            self.assertEqual(phone['minSdkVersion'],24)
            self.assertEqual(public_asset(phone)['targetSdkVersion'],37)
            self.assertNotIn('targetSdkVersion',public_asset(tv))
            self.assertNotIn('manifestPermissions',tv)
            self.assertEqual(bot.refresh_manifest_permissions(Api(),[row],max_apps=2),0)
            # The mismatching TV SHA is rejected before inspection.
            inspect.assert_called_once()
            self.assertEqual(public_asset(phone)['manifestPermissions'],[])
            self.assertNotIn('manifestPermissions',public_asset(tv))

    def test_old_publisher_file_works_without_migration_and_new_optional_fields_pass(self):
        entry={'package_name':'org.example.app','app_website':'https://example.org',
               'locales':{'ar':{'detailed_description':'وصف','banner_url':'assets/ar.png'}}}
        d=bot.publisher_details(entry,'dev/app','main')
        self.assertEqual(d['default']['app_website'],'https://example.org')
        self.assertEqual(d['ar']['detailed_description'],'وصف')
        self.assertTrue(d['ar']['banner_url'].endswith('/main/assets/ar.png'))
        self.assertEqual(bot.publisher_details({'app_name':'App'},'dev/app','main'),{})
