import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import bot
import apk_signatures as sig
from test_catalog import BINARY, Fake, INFO, PKG, RELS, src

A='a'*64
B='b'*64
signed=lambda cert:{"signatureStatus":"verified","signerSha256Set":[cert]}

class SignerTest(unittest.TestCase):
    def test_exit_status_controls_verification_and_only_signers_are_read(self):
        text=f"Signer #1 certificate SHA-256 digest: {A}\nSource Stamp Signer certificate SHA-256 digest: {B}\n"
        with patch.dict('os.environ',{'COREFETCH_VERIFY_APK_SIGNATURE':'1'}):
            with patch.object(sig,'command',return_value=['apksigner']),patch.object(sig.subprocess,'run',return_value=subprocess.CompletedProcess([],0,text,'')) as run:
                self.assertEqual(sig.verify_signers('/tmp/test.apk'),{'status':'verified','signerSha256Set':[A]})
                self.assertEqual(run.call_args.args[0],['apksigner','verify','--print-certs','/tmp/test.apk'])
                run.return_value=subprocess.CompletedProcess([],1,text,'bad signature')
                self.assertEqual(sig.verify_signers('/tmp/test.apk'),{'status':'invalid'})
                run.return_value=subprocess.CompletedProcess([],0,'unexpected text','')
                self.assertEqual(sig.verify_signers('/tmp/test.apk'),{'status':'unavailable'})

    def scan(self, row, rels, result):
        a=Fake(copy.deepcopy(rels))
        with patch.object(bot,'inspect',side_effect=lambda k,p:src() if k=='source' else dict(BINARY)),patch.object(bot,'verify_signers',return_value=result) as verifier:
            bot.check_repo(a,row,6,1770000000)
        return verifier.call_count

    def test_unchanged_files_keep_verification(self):
        row={'repo':dict(INFO)}
        count=self.scan(row,RELS,{'status':'verified','signerSha256Set':[A]})
        self.assertEqual(count,1)
        row['etag']=None
        self.assertEqual(self.scan(row,RELS,{'status':'invalid'}),0)
        self.assertEqual(row['apps'][0]['apk']['signerSha256Set'],[A])
        marker=copy.deepcopy(row['marker'])
        marker.append([1,'v2.2.0',55,None,'now',100,'other.apk'])
        self.assertEqual(set(sig.keep_unchanged_binary(row,marker)),{'2'})

    def test_mismatched_signer_on_new_tag_keeps_previous_release(self):
        row={'repo':dict(INFO)}
        self.scan(row,RELS,{'status':'verified','signerSha256Set':[A]})
        old=copy.deepcopy(row['apps'][0]['apk'])
        new=copy.deepcopy(RELS)
        new[0]['tag_name']='v2.3.0'
        new[0]['assets'][0]['browser_download_url']=old['download'].replace('v2.2.0','v2.3.0')
        row['etag']=None
        self.scan(row,new,{'status':'verified','signerSha256Set':[B]})
        self.assertEqual(row['apps'][0]['apk'],old)
        self.assertIn('pending review',row['reviews'][0]['reason'])

    def test_replaced_asset_at_same_url_is_not_offered(self):
        row={'repo':dict(INFO)}
        self.scan(row,RELS,{'status':'verified','signerSha256Set':[A]})
        modified=copy.deepcopy(RELS)
        modified[0]['assets'][0]['updated_at']='later'
        row['etag']=None
        self.scan(row,modified,{'status':'verified','signerSha256Set':[B]})
        self.assertNotIn('download',row['apps'][0]['apk'])
        self.assertTrue(row['apps'][0]['downloadReview'])
        self.assertEqual(row['apps'][0]['apk']['signerSha256Set'],[A])

    def test_new_invalid_apk_never_published(self):
        row={'repo':dict(INFO)}
        self.scan(row,RELS,{'status':'invalid'})
        self.assertFalse(row['apps'])
        self.assertEqual(row['reviews'][0]['reason'],'APK signature verification failed')

    def test_distinct_source_is_not_a_merger_and_requires_repo_match(self):
        main={'package':PKG,'repository':'alice/project','apk':signed(A)}
        def fd(repo,cert):
            return {'package':PKG,'repository':repo,'apk':{'signerSha256':cert,'download':'url'}}
        r=sig.distribution_choices([main],{'fdroid':[fd('Alice/Project',B)],'izzy':[fd('looks/similar',A)]})[0]
        self.assertEqual([x['signerRelation'] for x in r['otherDistributions']],['different_signers'])
        self.assertNotIn('otherDistributions',main)
        self.assertEqual(sig.signer_relation({},signed(A)),'unknown')
        self.assertEqual(sig.signer_relation(signed(A),signed(A)),'same_current_signers')

    def test_signed_feed_keeps_only_approved_exact_project_overlap(self):
        import fdroid_feed as feed
        c={'package':PKG,'name':'Demo','source':'https://github.com/alice/project',
           'signer':B,'sha256':A,'version':'1','versionCode':42}
        row={'package':PKG,'name':'Demo','repository':'Alice/Project'}
        seeds={PKG:{'signer_sha256':B,'versionCode':'42','sha256':A}}
        accepted,queue,n,cache=feed.review({PKG:c},seeds,[row],{},keep_same_project=True)
        self.assertEqual(len(accepted),1)
        self.assertEqual((queue,n),([],0))
        for unresolved in ({},seeds):
            blocked=[row] if not unresolved else [row,{**row,'repository':'someone/fork'}]
            self.assertFalse(feed.review({PKG:c},unresolved,blocked,{},keep_same_project=True)[0])

    def test_public_projection_requires_signed_official_distribution_link(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            app={'package':PKG,'name':'Test','apk':{'download':'https://github.com/test/tool/releases/download/v1/tool.apk',**signed(A)}}
            app['otherDistributions']=[{'distribution':'fdroid','signerRelation':'same_current_signers',
                'apk':{'download':'https://f-droid.org/repo/'+PKG+'_42.apk','signerSha256':B}},
                {'distribution':'izzy','apk':{'download':'https://evil.example/test.apk','signerSha256':B}}]
            inp=root/'input.json';inp.write_text(json.dumps({'apps':[app]}))
            subprocess.run([sys.executable,'site/build_public.py','--catalog',str(inp),'--destination',str(root/'site')],check=True,capture_output=True)
            item=json.loads((root/'site/catalog.json').read_bytes())['apps'][0]
            self.assertEqual(item['apk']['signerSha256Set'],[A])
            self.assertEqual([r['signerRelation'] for r in item['otherDistributions']],['different_signers'])

    def test_sdk37_scheme_prefix_and_legacy_output(self):
        text=(f"V2 Signer: certificate DN: CN=Test\n"
              f"V2 Signer: certificate SHA-256 digest: {A.upper()}\r\n"
              f"V3.1 Signer #2: certificate SHA-256 digest: {B}\n"
              f"Signer #1 certificate SHA-256 digest: {A}\n"
              "Source Stamp Signer certificate SHA-256 digest: "+'c'*64+"\n")
        self.assertEqual(sig.collect_signers(text),[A,B])
        with patch.dict('os.environ',{'COREFETCH_VERIFY_APK_SIGNATURE':'1'}):
            with patch.object(sig,'command',return_value=['apksigner']),patch.object(sig.subprocess,'run',return_value=subprocess.CompletedProcess([],0,text,'')):
                self.assertEqual(sig.verify_signers('/tmp/test.apk'),{'status':'verified','signerSha256Set':[A,B]})
