import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PendingRolesTest(unittest.TestCase):
    def test_only_pending_with_dex_and_safe_release_are_shown(self):
        repo = "example/Good-App"
        evidence = {"dexComplete": True, "dexCalls": ["Ltest/A;->check private-dex-evidence"]}
        base = {"reason": "Static evidence or role needs review", "asset": "release.apk",
                "releaseTag": "v1", "releaseUrl": f"https://github.com/{repo}/releases/tag/v1",
                "evidence": evidence}
        good = dict(base, package="org.example.good")
        entries = [good, good, dict(good, package="org.example.listed"),
                   dict(good, package="org.example.manifest", evidence={"dexComplete": True, "apkManifest": ["ShizukuProvider"], "dexCalls": []}),
                   dict(good, package="org.example.incomplete", evidence=dict(evidence, dexComplete=False)),
                   dict(good, package="org.example.debug", reason="APK is debuggable, a split, or test-only"),
                   dict(good, package="org.example.badlink", releaseUrl="https://github.com.attacker.test/example/Good-App/releases/tag/v1"),
                   dict(good, package="org.example.wrongrepo", releaseUrl="https://github.com/other/project/releases/tag/v1")]
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t)
            catalog = folder / "catalog.json"
            catalog.write_text(json.dumps({"apps": [{"package": "org.example.listed", "shizukuRole": "mandatory"}]}))
            review = folder / "review.json"
            review.write_text(json.dumps({"repositories": [{"repository": repo, "entries": entries}]}))
            site = folder / "public"
            result = subprocess.run([sys.executable, str(ROOT / "site/build_public.py"),
                                     "--catalog", str(catalog), "--destination", str(site)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            files = {p.name for p in site.iterdir()}
            self.assertEqual(files, {"index.html","details.html","catalog.json","release-watch.json","store.css","bootstrap.js","store.js","ar.json","en.json","zh.json","corefetch-icon.png","corefetch-social.png","robots.txt","sitemap.xml"})
            page = (site / "index.html").read_text()
            data=json.loads(re.search(r'id="cfPendingData">(.*?)</script>',page,re.S)[1])
            self.assertEqual([app['package'] for app in data['apps']],['org.example.good'])
            self.assertEqual(data['apps'][0]['shizukuRole'],'unclassified')
            details = (site / "details.html").read_text()
            self.assertEqual(json.loads(re.search(r'id="cfPendingData">(.*?)</script>',details,re.S)[1]), data)

            self.assertNotIn('cf-pending-card',page)
            self.assertNotIn('download',data['apps'][0].get('apk',{}))
            for forbidden in ["org.example.listed", "org.example.manifest", "org.example.incomplete",
                              "org.example.debug", "org.example.badlink", "org.example.wrongrepo", "private-dex-evidence"]:
                self.assertNotIn(forbidden, page)
            published = json.loads((site / "catalog.json").read_text())["apps"]
            self.assertEqual([r["package"] for r in published if r.get("distribution") != "google_play"], ["org.example.listed"])
            self.assertEqual(published[0]["shizukuRole"], "mandatory")

    def test_publisher_status_is_a_card_without_download_and_never_duplicated(self):
        sys.path.insert(0,str(ROOT/'site'))
        from pending_roles import publisher_status_payload
        pkg='test.nxtpaper.demo'
        group={'repository':'dev/Project-NXTPAPER','releaseAvailability':'prerelease_only',
               'publisherStableNotice':[pkg],'publisherCards':{pkg:{'name':'NXTPAPER',
               'download':'https://outside.example/beta.apk','icon':'javascript:alert(1)'}}}
        review={'repositories':[group,dict(group,repository='bad/../inject'),
                                dict(group,repository='dev/no-metadata',publisherStableNotice=[])]}
        cards=publisher_status_payload(review,set(),[],[])
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]['name'],'NXTPAPER')
        self.assertTrue(cards[0]['statusOnly'] and cards[0]['publisherMetadataDeclared'])
        for key in ('apk','download','releaseUrl','icon','publisherMetadataMatched'):
            self.assertNotIn(key,cards[0])
        self.assertEqual(publisher_status_payload(review,{pkg},[],[]),[])
        self.assertEqual(publisher_status_payload(review,set(),[{'package':pkg}],[]),[])
        self.assertEqual(publisher_status_payload(review,set(),[],[{'package':pkg,
                         'repository':'DEV/PROJECT-NXTPAPER'}]),[])
