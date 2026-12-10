"""Regression proofs for app artwork and bounded cached backfill."""
import io
import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess
import sys

import bot
from artwork import embedded_icon, web_art
from test_catalog import INFO, Fake

ROOT=Path(__file__).resolve().parents[1]
ICON=next(iter(json.loads((ROOT/'artwork-seeds.json').read_text()).values()))['icon']


class TestArtwork(unittest.TestCase):
    def test_reject_readme_badge_and_only_accept_constrained_webp(self):
        bad='https://img.shields.io/github/v/release/acme/app?logo=github'
        self.assertIsNone(web_art(bad))
        self.assertIsNone(bot.image(bad,'example/app','main'))
        self.assertIsNone(web_art('https://example.com/badge/version.svg'))
        self.assertIsNone(embedded_icon('data:image/svg+xml;base64,PHN2Zz4='))
        self.assertEqual(embedded_icon(ICON),ICON)

    def test_missing_icon_download_is_bounded_and_cached(self):
        raw=b'fixture'
        digest=hashlib.sha256(raw).hexdigest()
        url='https://github.com/test/tool/releases/download/v1/tool.apk'
        app={'package':'dev.example.fixture','apk':{'id':1,'sha256':digest,'size':len(raw),'download':url}}
        row={'repo':dict(INFO),'apps':[app],'binaryCache':{'1':{'package':app['package'],'sha256':digest}}}
        class Runner(Fake):
            def check(self):pass
            def download(self,url,path,limit):
                self.downloads.append(url)
                path.write_bytes(raw)
                return digest
        api=Runner()
        with patch.object(bot,'inspect',return_value={'package':'dev.example.wrong','embeddedIcon':ICON}) as check:
            self.assertEqual(bot.refresh_missing_artwork(api,[row],max_bytes=1),0)
            self.assertEqual(bot.refresh_missing_artwork(api,[row]),0)
            check.assert_called_once()
            self.assertNotIn('embeddedIcon',app)
        with patch.object(bot,'inspect',return_value={'package':app['package'],'embeddedIcon':ICON}) as check:
            self.assertEqual(bot.refresh_missing_artwork(api,[row]),1)
            self.assertEqual(bot.refresh_missing_artwork(api,[row]),0)
            check.assert_called_once()
        self.assertEqual(row['binaryCache']['1']['embeddedIcon'],ICON)
        self.assertEqual(api.downloads,[url,url])

    def test_store_builder_drops_badge_keeps_verified_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); cat=root/'catalog.json'
            cat.write_text(json.dumps({'apps':[{'package':'dev.example.fixture',
             'icon':'https://img.shields.io/badge/platform-android.svg','embeddedIcon':ICON}]}))
            result=subprocess.run([sys.executable,str(ROOT/'site/build_public.py'),'--catalog',str(cat),
                                   '--destination',str(root/'public')],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            app=json.loads((root/'public/catalog.json').read_text())['apps'][0]
            self.assertNotIn('icon',app)
            self.assertEqual(app['embeddedIcon'],ICON)
