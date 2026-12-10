import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class TestPublicSite(unittest.TestCase):
    def run_builder(self, catalog, site):
        return subprocess.run([sys.executable,str(ROOT/"site/build_public.py"),
            "--catalog",str(catalog),"--destination",str(site)],capture_output=True,text=True)

    def test_only_explicit_store_fields_are_published(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            data=root/"catalog.json"
            data.write_text(json.dumps({"generatedAt":"2026-12-03T12:17:35Z","secret":"not-public",
                "apps":[{"package":"org.example.test","name":"Test","evidence":{"source":"private fixture"},
                         "icon":"javascript:alert(1)","banner":"https://public.example/banner.png",
                         "apk":{"download":"https://github.com/demo/project/releases/download/v1/test.apk","size":42,"sha256":"example"},
                         "variants":[{"download":"https://outside.example/wrong.apk"}]}]}))
            site=root/"site"
            run=self.run_builder(data,site)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual({p.name for p in site.iterdir()},{"index.html","details.html","catalog.json","release-watch.json","store.css","bootstrap.js","store.js","ar.json","en.json","zh.json","corefetch-icon.png","corefetch-social.png","robots.txt","sitemap.xml"})
            self.assertIn('property="og:image" content="https://corefetch.siwane.xyz/corefetch-social.png"', (site/"index.html").read_text(encoding="utf-8"))
            self.assertIn('Sitemap: https://corefetch.siwane.xyz/sitemap.xml', (site/"robots.txt").read_text(encoding="utf-8"))
            result=json.loads((site/"catalog.json").read_text())
            self.assertNotIn("secret",result)
            app=result["apps"][0]
            self.assertNotIn("icon",app)
            self.assertNotIn("evidence",app)
            self.assertNotIn("sha256",app["apk"])
            self.assertEqual(app["variants"],[])
            self.assertEqual(app["banner"],"https://public.example/banner.png")
            self.assertIn("CoreFetch",(site/"index.html").read_text())
            self.assertNotEqual(self.run_builder(data,site).returncode,0)

if __name__=="__main__":
    unittest.main()
