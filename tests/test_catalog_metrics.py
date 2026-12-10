import json
import tempfile
import unittest
from pathlib import Path

from catalog_metrics import count, refresh, update_downloads
import subprocess
import sys


class MetricsTest(unittest.TestCase):
    repo = 'dev/App'

    def asset(self, n, ident, tag='v1'):
        return dict(id=ident, name=n, size=123, download=f'https://github.com/{self.repo}/releases/download/{tag}/{n}')

    def raw(self, asset, n):
        return dict(asset, state='uploaded', download_count=n, browser_download_url=asset['download'])

    def test_exact_assets_and_explicit_zero(self):
        phone=self.asset('phone.apk',1)
        tv=self.asset('tv.apk',2)
        stale=self.asset('old.apk',3)
        wrong_digest=dict(self.asset('replaced.apk',4),sha256='a'*64)
        row={'repo':{'name': self.repo},'apps':[{'releaseTag':'v1','apk':phone,'variants':[tv,stale,wrong_digest]}]}
        update_downloads(row,[{'tag_name':'v1','assets':[
            self.raw(phone,0),self.raw(tv,987),self.raw(dict(stale,id=99),4),
            dict(self.raw(wrong_digest,10),digest='sha256:'+'b'*64)
        ]}])
        self.assertEqual(phone['downloadCount'],0)
        self.assertEqual(tv['downloadCount'],987)
        self.assertNotIn('downloadCount',stale)
        self.assertNotIn('downloadCount',wrong_digest)

    def test_budget_rotation_and_no_fake_values(self):
        class API:
            calls=0
            budget=780
            def get(self,path):
                self.calls+=1
                if path.endswith('/releases?per_page=20'):return [],None
                return {'full_name':path.removeprefix('/repos/'),'stargazers_count':0},None
        rows=[{'repo':{'name':f'dev/App{i:02d}'},'apps':[{}]} for i in range(22)]
        api=API()
        self.assertEqual(refresh(api, rows, 86400),20)
        self.assertEqual(api.calls,40)
        self.assertEqual(rows[0]['repo']['githubStars'],0)
        self.assertNotIn('githubStars',rows[20]['repo'])
        self.assertEqual(refresh(api,rows,86401),2)
        self.assertEqual(api.calls,44)
        self.assertEqual(refresh(api,rows,86402),0)
        api.calls=730
        self.assertEqual(refresh(api,rows,200000),0)
        self.assertIsNone(count(True))
        self.assertIsNone(count('9'))
        self.assertIsNone(count(-1))

    def test_public_projection_preserves_individual_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            phone=dict(self.asset('phone.apk',1),downloadCount=0)
            tv=dict(self.asset('tv.apk',2),downloadCount=21)
            mirror=dict(self.asset('mirror.apk',3),download='https://objects.githubusercontent.com/test.apk',downloadCount=99)
            (root/'catalog.json').write_text(json.dumps({'apps':[{'package':'dev.app','name':'App','repository':self.repo,
                'releaseTag':'v1','githubStars':0,'apk':phone,'variants':[tv,mirror]}]}))
            builder=Path(__file__).resolve().parents[1]/"site"/"build_public.py"
            subprocess.run([sys.executable,str(builder),"--catalog",str(root/"catalog.json"),"--destination",str(root/"out")],check=True)
            app=next(a for a in json.loads((root/'out/catalog.json').read_text())['apps'] if a['package']=='dev.app')
            self.assertEqual(app['githubStars'],0)
            self.assertEqual(app['apk']['downloadCount'],0)
            self.assertEqual(app['variants'][0]['downloadCount'],21)
            self.assertNotIn('downloadCount', app['variants'][1])
