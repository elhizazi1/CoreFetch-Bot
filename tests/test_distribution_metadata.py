import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"site"))
from distribution_metadata import add_google_play, provider_apk, providers_for, PROVIDER_SPECS, REVIEWED_PROVIDER_TAGS

class StoreDistributionTests(unittest.TestCase):
    def test_link_uses_reviewed_repository_and_does_not_replace_apk(self):
        apk={"download":"https://github.com/lihenggui/blocker/releases/download/v1/test.apk"}
        a={"package":"com.merxury.blocker","repository":"LIHENGGUI/Blocker","apk":apk}
        bad={"package":"com.merxury.blocker","repository":"fork/Blocker"}
        rows=[a,bad]
        add_google_play(rows)
        self.assertIs(a["apk"],apk)
        self.assertEqual(a["googlePlay"]["url"],"https://play.google.com/store/apps/details?id=com.merxury.blocker")
        self.assertNotIn("googlePlay",bad)
        only=rows[-1]
        self.assertEqual(only["distribution"],"google_play")
        self.assertEqual(only["apk"],{})
        self.assertNotIn("releaseTag",only)
        self.assertNotIn("releaseUrl",only)

    def test_play_only_fallback_does_not_hide_existing_or_pending_apk(self):
        for rows,reserved in [([{"package":"rikka.appops","repository":"example/other"}],set()),([],{"rikka.appops"})]:
            size=len(rows)
            add_google_play(rows,reserved)
            self.assertEqual(len(rows),size)

    def test_providers_match_both_repo_and_package_and_block_wrong_artifact(self):
        def a(repo,pkg,asset):
            return {"repository":repo,"package":pkg,"apk":{"download":"https://github.com/"+repo+"/releases/download/v1/"+asset}}
        p=providers_for([
            a("other/shevery","com.hamondev.shevery","release.apk"),
            a("HmnDev-Tech/shevery","other.fork","release.apk"),
            a("qianyumeng0228/ShizukuX","xyz.shizuku.extra.api","ShizukuX-v13.7.0.apk"),
            a("cr1437/Shizako","com.churan.shizako","shizako-release.apk"),
        ])
        self.assertEqual([r["name"] for r in p[:3]],["Shizuku","ShizukuX Standard","Shizako"])
        nxt=next(r for r in p if r["name"]=="Shizuku-Next")
        self.assertEqual(nxt["package"],p[0]["package"])
        self.assertNotEqual(nxt["repository"],p[0]["repository"])
        self.assertEqual(nxt["apk"],{})
        self.assertTrue(nxt["releaseUrl"].endswith("/tag/v14.0.42-next"))
        self.assertEqual(p[0]["apk"],{})
        self.assertTrue(p[1]["apk"]["download"].endswith("ShizukuX-v13.7.0.apk"))
        self.assertEqual(p[1]["variants"],[])
        self.assertFalse(provider_apk(a("qianyumeng0228/ShizukuX","xyz.shizuku.extra.api","ShizukuX-Drop-In-v13.7.0.apk")["apk"],
                         "qianyumeng0228/ShizukuX","xyz.shizuku.extra.api"))
        self.assertFalse(provider_apk(a("bad/ShizukuX","xyz.shizuku.extra.api","ShizukuX-v13.7.0.apk")["apk"],
                         "qianyumeng0228/ShizukuX","xyz.shizuku.extra.api"))

    def test_site_projection_only_accepts_the_reviewed_play_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            raw=root/"catalog.json"
            raw.write_text(json.dumps({"apps":[{"name":"Unknown","package":"org.example.test",
                "googlePlay":{"package":"org.example.test","url":"https://unknown.example/"},
                "providerKind":"official","repository":"unknown/test"}]}))
            site=root/"site"
            r=subprocess.run([sys.executable,str(ROOT/"site/build_public.py"),"--catalog",str(raw),
                              "--destination",str(site)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            public=json.loads((site/"catalog.json").read_text())
            self.assertNotIn("googlePlay",public["apps"][0])
            self.assertNotIn("providerKind",public["apps"][0])
            self.assertEqual(len(public["providers"]),6)
            self.assertTrue(all(not p["apk"] for p in public["providers"]))

    def test_reviewed_release_metadata_keeps_variants_separate_and_is_never_a_download(self):
        icon=next(iter(json.loads((ROOT/'artwork-seeds.json').read_text()).values()))['icon']
        fixture={(pkg,repo.casefold()):{'publisher':repo.split('/')[0],'embeddedIcon':icon,
                 'releaseTag':REVIEWED_PROVIDER_TAGS.get((pkg,repo.casefold())), 'versionName':'fixture',
                 'longDescription':'Synthetic provider note', 'assetSize':1024,
                 'channel':'rc' if name=='Porter' else 'stable'}
                 for repo,pkg,name,*_ in PROVIDER_SPECS}
        with patch('distribution_metadata.provider_metadata',return_value=fixture):
            self._check_reviewed_provider_metadata()

    def _check_reviewed_provider_metadata(self):
        p=providers_for([])
        official=next(a for a in p if a['providerKind']=='official')
        next_fork=next(a for a in p if a['name']=='Shizuku-Next')
        self.assertEqual(official['package'],next_fork['package'])
        self.assertNotEqual(official['providerPublisher'],next_fork['providerPublisher'])
        for x in p:
            self.assertTrue(x.get('embeddedIcon'))
            self.assertTrue(x.get('longDescription'))
            self.assertTrue(x.get('versionName'))
            self.assertGreater(x['providerReleaseSize'],0)
            self.assertEqual(x.get('apk'),{})
        porter=next(x for x in p if x['name']=='Porter')
        self.assertEqual(porter['providerChannel'],'rc')
        latest=providers_for([{'repository':'rushiranpise/Shizuku-Next',
            'package':'moe.shizuku.privileged.api','releaseTag':'v99.0.0','versionName':'99.0.0',
            'releaseUrl':'https://github.com/rushiranpise/Shizuku-Next/releases/tag/v99.0.0',
            'apk':{'download':'https://github.com/rushiranpise/Shizuku-Next/releases/download/v99.0.0/next.apk','size':5555}}])
        v=next(a for a in latest if a['name']=='Shizuku-Next')
        self.assertEqual(v['versionName'],'99.0.0')
        self.assertNotIn('providerReleaseSize',v)
        self.assertEqual(v['apk']['size'],5555)
