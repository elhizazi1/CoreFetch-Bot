import unittest
from unittest.mock import Mock,patch
import fdroid_feed as f

P='me.example.test'
S='a'*64
H='b'*64
NEW='c'*64
def build(code=7,sha=H,signer=S,perms=None):
    return {'manifest':{'versionName':str(code),'versionCode':code,'signer':{'sha256':[signer]},
        'usesPermission':[{'name':p} for p in (list(f.PERMS) if perms is None else perms)]},
        'file':{'name':f'/{P}_{code}.apk','sha256':sha,'size':100}}
def candidate(code=7,sha=H,signer=S):
    return {'package':P,'versionCode':code,'version':str(code),'sha256':sha,'signer':signer,'source':'https://github.com/owner/test','name':'Test App','apkPath':f'/{P}_{code}.apk','size':100}
def approvals():
    return {P:{'versionCode':'7','sha256':H,'signer_sha256':S,'role_hint':'optional'}}

class AdapterTests(unittest.TestCase):
    def test_no_permission_in_latest_does_not_resurface_older(self):
        self.assertIsNone(f.choose(P,{'metadata':{},'versions':{'old':build(),'latest':build(8,perms=[])}}))
    def test_explicit_permission_not_substring(self):
        self.assertIsNone(f.choose(P,{'metadata':{},'versions':{'latest':build(perms=['example.shizuku'])}}))
    def test_unreviewed_stays_out(self):
        apps,queue,download,_=f.review({P:candidate()},{},[],{})
        self.assertEqual((apps,queue[0]['status'],download),([],'new_needs_role_review',0))
    def test_verified_seed_and_repeat_do_not_download(self):
        mock=Mock(side_effect=AssertionError)
        apps,queue,download,state=f.review({P:candidate()},approvals(),[],{},download=mock)
        self.assertEqual((len(apps),queue,download),(1,[],0))
        self.assertEqual(f.review({P:candidate()},approvals(),[],state,download=mock)[2],0)
        mock.assert_not_called()
    def test_existing_app_from_another_variant_stays_out(self):
        a={'package':P+'.fdroid','name':'Different','repository':'owner/test'}
        self.assertEqual(f.review({P:candidate()},approvals(),[a],{})[1][0]['status'],'existing_or_variant')
    @patch('fdroid_feed.static_check')
    def test_verified_update_then_reuse_cache(self,verify):
        c=candidate(8,NEW)
        dl=Mock(return_value=b'example')
        result=f.review({P:c},approvals(),[],{},tools=('sig','aapt'),download=dl)
        self.assertEqual((len(result[0]),result[2]),(1,1))
        verify.assert_called_once()
        self.assertEqual(f.review({P:c},approvals(),[],result[3],tools=('sig','aapt'),download=dl)[2],0)
        dl.assert_called_once()
    def test_signer_change_and_rollback_cannot_be_updates(self):
        self.assertEqual(f.review({P:candidate(8,NEW,'e'*64)},approvals(),[],{})[1][0]['status'],'signer_changed')
        self.assertEqual(f.review({P:candidate(6,NEW)},approvals(),[],{})[1][0]['status'],'version_rollback')
    def test_replaced_asset_and_disappeared_app_are_not_used(self):
        self.assertEqual(f.review({P:candidate(7,NEW)},approvals(),[],{})[1][0]['status'],'same_version_apk_replaced')
        self.assertEqual(f.review({},approvals(),[],{})[1][0]['status'],'not_in_signed_index_or_permission_removed')
    def test_tampered_index_rejected(self):
        with self.assertRaisesRegex(ValueError,'checksum'):
            f.load_index({'index':{'size':2,'sha256':H}},b'{}')
    def test_prerelease_is_held(self):
        c=candidate(8,NEW)
        c['version']='2.0-beta2'
        self.assertEqual(f.review({P:c},approvals(),[],{})[1][0]['status'],'prerelease_not_admitted')

if __name__=='__main__':unittest.main()
