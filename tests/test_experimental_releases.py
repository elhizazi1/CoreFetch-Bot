import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import experimental_releases as x
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'site'))
from pending_roles import pending_payload,beta_payload
from test_catalog import BINARY, INFO, PKG

R='test/tool'
T='v2.3-beta.2'
A='c'*64
D=b'fixture bytes only'
F={'name':'tool-beta.2.apk','id':1,'state':'uploaded','size':len(D),'digest':'sha256:'+hashlib.sha256(D).hexdigest(),
   'browser_download_url':f'https://github.com/{R}/releases/download/{T}/tool-beta.2.apk'}
B={'id':1,'draft':False,'prerelease':True,'tag_name':T,'html_url':f'https://github.com/{R}/releases/tag/{T}','assets':[F]}
P={'dexComplete':True,'dexCalls':['Ltest/A;->verified']}
S={'status':'verified','signerSha256Set':[A]}

class Fake:
    def download(self,url,path,limit):
        path.write_bytes(D)
        return hashlib.sha256(D).hexdigest()

class ExperimentalReleasesTests(unittest.TestCase):
    def test_beta_assets_never_appear_in_stable_lane(self):
        for rel in (B,dict(B,prerelease=False)):
            self.assertEqual(bot.apk_assets(rel),[])
            self.assertTrue(x.release_assets([rel],R)[1])
        bad=dict(F,name='tool-debug.apk',browser_download_url=F['browser_download_url'].replace(F['name'],'tool-debug.apk'))
        self.assertEqual(x.release_assets([dict(B,assets=[bad])],R),(None,None))

    def test_real_proof_required_and_same_url_replacement_disables_old_beta(self):
        r={'repo':dict(INFO),'last':0}
        budget={'downloads':0,'maxDownloads':2,'newVerified':0,'errors':0}
        with patch.object(x,'verify_signers',return_value=S):
            x.stage_beta(Fake(),r,[B],budget,lambda k,p:dict(BINARY),bot.role,bot.proven_usage)
        st=r['betaReleaseRecord']
        self.assertEqual(st['status'],'verified')
        self.assertEqual(budget['newVerified'],1)
        self.assertTrue(st['lastGood']['betaRelease'])
        self.assertEqual(r.get('apps'),None)
        change=dict(B,assets=[dict(F,updated_at='later')])
        with patch.object(x,'verify_signers',return_value={'status':'invalid'}):
            x.stage_beta(Fake(),r,[change],budget,lambda k,p:dict(BINARY),bot.role,bot.proven_usage)
        self.assertEqual(st['status'],'invalid_signature')
        self.assertEqual(st['lastGood']['apk']['download'],F['browser_download_url'])
        self.assertEqual(budget['downloads'],2)

    def test_manifest_only_is_not_enough_for_beta(self):
        with patch.object(x,'verify_signers',return_value=S):
            status,rec=x.inspect_beta(Fake(),INFO,B,F,lambda k,p:dict(BINARY,calls=[]),bot.role,bot.proven_usage,[],None)
        self.assertEqual((status,rec),('usage_not_confirmed',None))

    def test_public_pending_and_beta_are_isolated(self):
        stable='v2.2'
        stable_url=f'https://github.com/{R}/releases/download/{stable}/stable.apk'
        stable_apk={'name':'stable.apk','size':45,'download':stable_url,
                    'signatureStatus':'verified','signerSha256Set':[A]}
        e={'reason':'Static evidence or role needs review','asset':'stable.apk','package':PKG,
           'releaseTag':stable,'releaseUrl':f'https://github.com/{R}/releases/tag/{stable}',
           'evidence':P,'verifiedApk':stable_apk}
        beta={'name':'Test Beta','betaRelease':True,'repository':R,'package':PKG,'releaseTag':T,
              'releaseUrl':B['html_url'],'publisherMetadataMatched':True,'awaitingStable':True,'apk':{'name':F['name'],'size':len(D),'download':F['browser_download_url'],
              'signatureStatus':'verified','signerSha256Set':[A]}}
        report={'repositories':[{'repository':R,'entries':[e]}],'betaBuilds':[beta]}
        self.assertEqual(pending_payload(report,set())[0]['apk']['download'],stable_url)
        self.assertEqual(beta_payload(report)[0]['apk']['download'],F['browser_download_url'])
        self.assertEqual(pending_payload(report,{PKG}),[])
        self.assertEqual(len(beta_payload(report)),1)
        self.assertTrue(beta_payload(report)[0]['publisherMetadataMatched'])
        self.assertTrue(beta_payload(report)[0]['awaitingStable'])
        unsigned=dict(e,package='com.example.unsigned',verifiedApk=None)
        older=dict(e,releaseTag='v1.0',releaseUrl=f'https://github.com/{R}/releases/tag/v1.0',
                   verifiedApk=None,storeCard={'icon':'https://example.com/icon.png'})
        report['repositories'][0]['entries']=[e,older,unsigned]
        pending={a['package']:a for a in pending_payload(report,set())}
        self.assertEqual(pending[PKG]['apk']['download'],stable_url)
        self.assertFalse(pending['com.example.unsigned'].get('apk'))
        report['repositories'][0]['entries']=[e]
        e['verifiedApk']=dict(stable_apk,download=F['browser_download_url'])
        self.assertFalse(pending_payload(report,set())[0].get('apk'))
        beta['apk']['signatureStatus']='unavailable'
        self.assertEqual(beta_payload(report),[])
