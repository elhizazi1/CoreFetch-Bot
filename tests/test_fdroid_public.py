import importlib.util, json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import bot

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'site'))
spec=importlib.util.spec_from_file_location('cf_public',Path(__file__).resolve().parents[1]/'site'/'build_public.py')
pub=importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)
PK='dev.demo.app'
APK='https://f-droid.org/repo/'+PK+'_42.apk'
RELEASE='https://f-droid.org/packages/'+PK+'/'
DIGEST='a'*64

class FeedPublishingTests(unittest.TestCase):
    def test_public_builder_scopes_fdroid_urls_to_app_package(self):
        self.assertEqual(pub.fdroid_url(APK,PK,True),APK)
        self.assertEqual(pub.fdroid_url(RELEASE,PK),RELEASE)
        self.assertIsNone(pub.fdroid_url(APK,'dev.other.app',True))
        self.assertIsNone(pub.fdroid_url(APK+'?extra=1',PK,True))
        self.assertIsNone(pub.fdroid_url(APK.replace('f-droid.org','f-droid.org.invalid'),PK,True))
        self.assertNotIn('download',pub.asset({'download':APK}))
    def test_public_build_preserves_provenance_and_hashes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'catalog.json'
            r={'package':PK,'distribution':'fdroid','releaseUrl':RELEASE,'roleSource':'fdroid_docs',
               'apk':{'download':APK,'signerSha256':DIGEST,'sha256':DIGEST}}
            src.write_text(json.dumps({'apps':[r]}))
            pub.build(src,root/'public')
            out=json.loads((root/'public/catalog.json').read_text())['apps'][0]
            self.assertEqual(out["apk"]["signatureStatus"],"verified")
            self.assertEqual(out["apk"]["signerSha256Set"],[r["apk"]["signerSha256"]])
            self.assertEqual(out,{**r,"apk":{**r["apk"],"signatureStatus":"verified","signerSha256Set":[r["apk"]["signerSha256"]]}})
    def test_refresh_failure_retains_existing_fdroid_rows(self):
        st=bot.randata(); st['fdroid']={'rows':[{'package':PK}],'stats':{'active':1}}
        with patch('bot.subprocess.run',side_effect=OSError):
            bot.refresh_fdroid(st)
        self.assertEqual(st['fdroid']['rows'],[{'package':PK}])
        self.assertEqual(st['fdroid']['stats']['status'],'cached')
        self.assertEqual(st['fdroid']['stats']['apkDownloads'],0)
