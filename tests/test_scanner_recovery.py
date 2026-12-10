import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import bot
from inspect_app import obfuscated_shizuku_calls, source
from test_catalog import BINARY, Fake, INFO, PKG, RELS, src


class ScannerRecoveryTest(unittest.TestCase):
    def test_gradle_fallback_is_only_used_with_unique_release_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'source.zip'
            with zipfile.ZipFile(f, 'w') as z:
                z.writestr('root/android/app/build.gradle.kts',
                           '// applicationId = "org.ignore.comment"\n'
                           'applicationId = localProperties.getProperty("app.applicationId") ?: "' + PKG + '"\n')
                z.writestr('root/android/app/src/main/java/Tools.kt',
                           'import rikka.shizuku.Shizuku\nfun go() { Shizuku.requestPermission(1) }')
                z.writestr('root/android/app/src/main/AndroidManifest.xml',
                           '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
                           '<provider android:name="rikka.shizuku.ShizukuProvider"/></application></manifest>')
            parsed = source(f)
        module = parsed['modules']['android/app']
        self.assertEqual(module['ids'], [])
        self.assertEqual(module['fallbackIds'], [PKG])
        binary = dict(BINARY, calls=[])
        role, evidence = bot.role(parsed, binary, {})
        self.assertEqual(role, 'review')
        self.assertEqual(evidence['sourceBinding'], 'matched_release_application_id_fallback')
        self.assertNotIn('sourceBinding', bot.role(parsed, dict(binary, package='org.test.other'), {})[1])
        parsed['modules']['other'] = module
        self.assertNotIn('sourceBinding', bot.role(parsed, binary, {})[1])

    def test_proxy_in_library_alone_is_not_evidence(self):
        proxies = {'Lx;->a()V'}
        self.assertEqual(obfuscated_shizuku_calls(proxies, []), [])
        self.assertEqual(obfuscated_shizuku_calls(proxies, [('Lx;', 'Lx;->b', ['Lx;->a()V'])]), [])
        self.assertEqual(obfuscated_shizuku_calls(proxies, [(' Ly;'.strip(), 'Ly;->b', ['Lx;->a(I)V'])]), [])
        calls = obfuscated_shizuku_calls(proxies, [('Ly;', 'Ly;->b', ['Lx;->a()V'])])
        role, evidence = bot.role({}, dict(BINARY, calls=[], obfuscatedCalls=calls), {})
        self.assertEqual(role, 'review')
        self.assertEqual(evidence['dexCalls'], ['Ly;->b'])

    def test_existing_dex_cache_is_only_refreshed_once(self):
        binary = dict(BINARY, calls=[])
        fake = Fake()
        row = {'repo': dict(INFO)}
        with patch.object(bot, 'inspect', side_effect=lambda k,p: {} if k=='source' else binary.copy()):
            bot.check_repo(fake,row,6,1770000000)
        self.assertEqual(bot.obsolete_dex_keys(row), {'2'})
        fake.downloads.clear()
        with patch.object(bot, 'inspect', return_value=dict(binary,dexEvidenceRev=1,obfuscatedCalls=['Ly;->b'])):
            self.assertEqual(bot.check_repo(fake,row,6,1770000001),'review')
            self.assertEqual(row['reviews'][0]['evidence']['dexCalls'],['Ly;->b'])
            self.assertEqual(bot.check_repo(fake,row,6,1770000002),'unchanged')
        self.assertEqual(fake.downloads,[RELS[0]['assets'][0]['browser_download_url']])
