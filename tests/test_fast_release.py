import copy
import unittest

from fast_release import refresh

REPO = 'Owner/Repo'
SIGN = {'signatureStatus':'verified','signerSha256Set':['a'*64]}
OLD = {'package':'org.example.app','repository':REPO,'versionCode':'11','versionName':'2.5.0',
       'releaseTag':'2.5.0','publishedAt':'2026-12-01T00:00:00Z','apk':SIGN,
       'longDescription':'Keep me','localeOverrides':{'ar':{'longDescription':'ابقني'}},
       'shizukuRole':'mandatory','variants':[]}
NEW = {**OLD,'versionCode':'12','versionName':'2.5.1','version':'2.5.1','releaseTag':'2.5.1',
       'publishedAt':'2026-12-07T21:00:00Z','changelog':'New','longDescription':'Do not replace',
       'localeOverrides':{},'apk':{**SIGN,'download':'https://github.com/Owner/Repo/releases/download/2.5.1/app.apk'}}

def fixture():
    return {'repos':{'1':{'repo':{'name':REPO},'apps':[copy.deepcopy(OLD)],'last':15,'etag':'old'},
                     '2':{'repo':{'name':'Another/Repo'},'apps':[]}},'history':[]}

def pretend(app=NEW,result='indexed',extra=()):
    def scan(api,row,cap,stamp,**options):
        assert cap == 6 and not options['refresh_source'] and not options['refresh_dex']
        row.update(apps=[copy.deepcopy(app),*extra],last=99,etag='new')
        return result
    return scan

class Verification(unittest.TestCase):
    def test_only_release_fields_change(self):
        state=fixture()
        before=copy.deepcopy(state)
        self.assertEqual(refresh(None,state,REPO.lower(),42,pretend()),'updated')
        updated=state['repos']['1']['apps'][0]
        self.assertEqual(updated['versionCode'],'12')
        self.assertEqual(updated['longDescription'],OLD['longDescription'])
        self.assertEqual(updated['localeOverrides'],OLD['localeOverrides'])
        self.assertEqual(updated['changelog'],'New')
        before['repos']['1']['apps'][0]=updated
        self.assertEqual(state,before)

    def test_guard_does_not_mutate_checkpoint(self):
        rejected=[
            ({**NEW,'package':'org.example.changed'},'indexed',()),
            ({**NEW,'shizukuRole':'optional'},'indexed',()),
            ({**NEW,'apk':{**SIGN,'signerSha256Set':['b'*64]}},'indexed',()),
            ({**NEW,'apk':{}},'indexed',()),
            ({**NEW,'publishedAt':'2026-11-30T00:00:00Z'},'indexed',()),
            ({**NEW,'versionCode':'10'},'indexed',()),
            ({**NEW,'releaseTag':'2.5.0'},'indexed',()),
            ({**NEW,'variants':[{**SIGN,'versionCode':'9'}]},'indexed',()),
            (NEW,'partial',()),
            (NEW,'indexed',({**NEW,'package':'org.example.twice'},)),
        ]
        for app,result,extra in rejected:
            state=fixture()
            with self.subTest(app=app,result=result,extra=extra):
                self.assertTrue(refresh(None,state,REPO,42,pretend(app,result,extra)).startswith('deferred'))
                self.assertEqual(state,fixture())

    def test_unknown_repo_not_scanned(self):
        state=fixture()
        def nope(*a,**kw):
            self.fail('Unindexed repo must not be checked')
        self.assertEqual(refresh(None,state,'owner/unknown',42,nope),'not_indexed')

    def test_no_change(self):
        state=fixture()
        self.assertEqual(refresh(None,state,REPO,42,pretend(result='unchanged')),'unchanged')
        self.assertEqual(state,fixture())

class Changelog(unittest.TestCase):
    def test_notes_are_taken_from_the_verified_release_without_extra_request(self):
        for text in ['New release notes', None]:
            state=fixture()
            class GitHub:
                calls=0
                def get(self, path, etag):
                    self.calls+=1
                    return [{'tag_name':'2.5.1','body':text}], 'etag'
            def scan(api, row, *a, **kw):
                api.get('/repos/Owner/Repo/releases?per_page=20')
                row['apps']=[{**NEW,'changelog':'Old pinned metadata'}]
                return 'indexed'
            api=GitHub()
            self.assertEqual(refresh(api,state,REPO,1,scan),'updated')
            self.assertEqual(state['repos']['1']['apps'][0].get('changelog'),text)
            self.assertEqual(api.calls,1)
