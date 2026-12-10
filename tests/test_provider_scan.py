import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import provider_scan as s
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"site"))
from distribution_metadata import providers_for

R='RikkaApps/Shizuku'
P='moe.shizuku.privileged.api'
RAW=b'diagnostic test fixture'
A='a'*64
B='b'*64

def rel(repo=R,tag='v13.7.0',name='shizuku-v13.7.0-release.apk'):
    prefix=f'https://github.com/{repo}/releases/'
    return {'id':12,'tag_name':tag,'html_url':prefix+'tag/'+tag,'published_at':'2026-12-04T00:00:00Z',
            'assets':[{'id':13,'name':name,'state':'uploaded','size':len(RAW),'browser_download_url':prefix+'download/'+tag+'/'+name,
                      'digest':'sha256:'+hashlib.sha256(RAW).hexdigest()}]}

class Fake:
    rel=rel()
    forks=[]
    requests=[]
    def __init__(self):
        self.requests=[];self.downloads=[]
    def check(self):pass
    def get(self,url,etag=None):
        self.requests.append(url)
        if '/forks?' in url:return self.forks,None
        return (None,'abc') if etag else ([self.rel],'abc')
    def download(self,url,path,limit):
        self.downloads.append(url);path.write_bytes(RAW)
        return hashlib.sha256(RAW).hexdigest()

def info(kind,path):
    if kind!='provider':raise ValueError('Wrong analyzer')
    return {'package':P,'split':False,'testOnly':False,'debuggable':False,'versionName':'13.7.0','versionCode':'42'}

def signer(v):return {'status':'verified','signerSha256Set':[v]}

class ProviderScanTests(unittest.TestCase):
    def test_new_release_is_verified_then_unchanged_uses_cache(self):
        a=Fake(); st={}
        with patch.object(s,'PROJECTS',(s.PROJECTS[0],)),patch.object(s,'verify_signers',return_value=signer(A)):
            w=s.refresh(a,st,10000,info)
            later=s.refresh(a,st,10000+s.INTERVAL,info)
        self.assertEqual(w['newVerified'],1)
        self.assertEqual(later['cached'],1)
        self.assertEqual(len(a.downloads),1)
        self.assertEqual(s.public_records(st)[0]['apk']['signerSha256Set'],[A])

    def test_only_standard_release_not_compat_dropin_rc_or_foreign(self):
        repo='thejaustin/ShizukuPlus'
        _r,pkg,rule=next(v for v in s.PROJECTS if v[0]==repo)
        def a(name,tag='v13.9.1'):return rel(repo,tag,name)
        good=a('Shizuku+-v13.9.1.apk')
        self.assertEqual(s.choices([a('Shizuku+-Drop-In-v13.9.1.apk'),good],repo,rule)[1]['name'],'Shizuku+-v13.9.1.apk')
        prerelease=a('Shizuku+-v13.9.1.apk','v13.9.1-rc1')
        self.assertEqual(s.choices([prerelease],repo,rule),(None,None))
        foreign=json.loads(json.dumps(good))
        foreign['assets'][0]['browser_download_url']=foreign['assets'][0]['browser_download_url'].replace(repo,'wrong/author')
        self.assertEqual(s.choices([foreign],repo,rule),(None,None))

    def test_signer_change_and_wrong_package_are_not_auto_published(self):
        a=Fake(); st={}
        with patch.object(s,'PROJECTS',(s.PROJECTS[0],)),patch.object(s,'verify_signers',return_value=signer(A)):
            s.refresh(a,st,10000,info)
        key=R.casefold()
        old=st['entries'][key]['verified']
        st['entries'][key]['etag']=None
        a.rel=rel(tag='v13.7.1',name='shizuku-v13.7.1-release.apk')
        with patch.object(s,'PROJECTS',(s.PROJECTS[0],)),patch.object(s,'verify_signers',return_value=signer(B)):
            s.refresh(a,st,10000+s.INTERVAL,info)
        self.assertEqual(st['entries'][key]['status'],'signer_changed')
        self.assertEqual(st['entries'][key]['verified'],old)
        self.assertEqual(s.public_records(st),[])
        with patch.object(s,'verify_signers',return_value=signer(A)):
            r=s.verify_release(a,lambda k,p:dict(info(k,p),package='org.other.fork'),R,P,a.rel,a.rel['assets'][0],old)
        self.assertEqual(r,('wrong_package_or_build',None))

    def test_fork_leads_automatic_but_not_public_downloads(self):
        a=Fake();a.forks=[{'full_name':'somelegit/Service','fork':True,'private':False},
                         {'full_name':'bad/../private','fork':True,'private':True}]
        st={}
        s.refresh(a,st,10000,info,max_probes=0)
        self.assertEqual(list(st['forkLeads']),['somelegit/service'])
        self.assertEqual(s.public_records(st),[])

    def test_public_shelf_uses_only_verified_assets_for_new_links(self):
        a=Fake()
        with patch.object(s,'verify_signers',return_value=signer(A)):
            _,r=s.verify_release(a,info,R,P,a.rel,a.rel['assets'][0],None)
        printed=providers_for([], [r])
        x=next(v for v in printed if v['repository']==R)
        self.assertEqual(x['releaseTag'],'v13.7.0')
        self.assertTrue(x['apk']['download'].endswith('shizuku-v13.7.0-release.apk'))
        shuffled={**r,'apk':{**r['apk'],'signatureStatus':'unavailable'}}
        self.assertEqual(providers_for([], [shuffled])[0]['apk'],{})
        foreign={**r,'repository':'arbitrary/Project'}
        self.assertEqual(providers_for([], [foreign])[0]['apk'],{})

    def test_a_held_publisher_cannot_fall_back_to_an_old_shelf_apk(self):
        base={'repository':'qianyumeng0228/ShizukuX','package':'xyz.shizuku.extra.api',
              'apk':{'name':'ShizukuX-v13.7.0.apk','size':9000,
                     'download':'https://github.com/qianyumeng0228/ShizukuX/releases/download/v13.7.0/ShizukuX-v13.7.0.apk'}}
        reviewed=providers_for([base],download_holds=[base])
        build=next(x for x in reviewed if x['repository']==base['repository'])
        self.assertEqual(build['apk'],{})
        self.assertTrue(build['downloadReview'])

    def test_latest_endpoint_recovers_stable_outside_the_recent_page(self):
        a=Fake(); good=rel()
        with patch.object(a,'get',side_effect=lambda path,etag=None:
            (good,None) if path.endswith('/latest') else
            ([],None) if '/forks?' in path else ([dict(good,prerelease=True)],'recent')):
            with patch.object(s,'PROJECTS',(s.PROJECTS[0],)),patch.object(s,'verify_signers',return_value=signer(A)):
                r=s.refresh(a,{},10000,info)
        self.assertEqual(r['newVerified'],1)

    def test_previous_pending_signature_retries_without_waiting_for_interval(self):
        a=Fake()
        st={'entries':{R.casefold():{'last':10000,'etag':'old','status':'pending_signature'}}}
        with patch.object(s,'PROJECTS',(s.PROJECTS[0],)),patch.object(s,'verify_signers',return_value=signer(A)):
            run=s.refresh(a,st,10001,info)
        self.assertEqual(run['newVerified'],1)
        self.assertEqual(st['entries'][R.casefold()]['verifierRev'],s.VERIFIER_REV)

    def test_only_the_verified_main_porter_rc_falls_back_when_no_stable(self):
        repo,pkg,rule=next(r for r in s.PROJECTS if r[0]==s.PORTER)
        tag='v0.8.2-rc0'
        a=Fake()
        main=rel(repo,tag,f'porter-{tag}-release.apk')
        compat=rel(repo,tag,f'porter-compat-{tag}-release.apk')['assets'][0]
        main['assets'].insert(0,compat)
        a.rel=main
        st={'entries':{repo.casefold():{'last':10000,'etag':'old','status':'no_stable_asset'}}}
        with patch.object(s,'PROJECTS',((repo,pkg,rule),)),patch.object(s,'verify_signers',return_value=signer(A)):
            run=s.refresh(a,st,10001,lambda k,p:dict(info(k,p),package=pkg))
        self.assertEqual(run['newVerified'],1)
        self.assertEqual(a.downloads,[main['assets'][1]['browser_download_url']])
        r=s.public_records(st)[0]
        self.assertEqual(r['providerChannel'],'rc')
        result=next(x for x in providers_for([],[r]) if x['repository']==repo)
        self.assertEqual(result['providerChannel'],'rc')
        self.assertEqual(result['apk']['name'],main['assets'][1]['name'])
        unverified={**r,'apk':{**r['apk'],'signatureStatus':'unavailable'}}
        result=next(x for x in providers_for([],[unverified]) if x['repository']==repo)
        self.assertNotIn('download',result['apk'])
        self.assertEqual(s.choices([dict(main,assets=[compat])],repo,rule,rc=True),(None,None))
        self.assertEqual(s.choices([main],repo,rule),(None,None))
