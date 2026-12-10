import copy
import unittest
from ops.private_catalog_writer import targeted_release_patch, verified_state, merge_public
from verify_release_delta import verify

SIGNER='a'*64

def row(package,repo,tag='v1',code=1,signer=SIGNER):
    return {'package':package,'repository':repo,'shizukuRole':'optional','about':'existing text',
        'versionCode':code,'releaseTag':tag,'publishedAt':f'2026-12-{code:02}T00:00:00Z',
        'apk':{'signatureStatus':'verified','signerSha256Set':[signer]}}

class PublicRunnerPublication(unittest.TestCase):
    def setUp(self):
        self.a=row('dev.sample.a','some/first')
        self.b=row('dev.sample.b','some/second')
        self.before={'apps':[self.a,self.b],'providers':[{'name':'kept'}],'generatedAt':'old'}
        self.state={'repos':{'42':{'repo':{'name':'some/first'},'apps':[self.a]},
                            '43':{'repo':{'name':'some/second'},'apps':[self.b]}},
                    'manualNotes':{'42':'keep'},'runs':['keep']}

    def test_preserve_prior_rows_and_only_update_eligible_release(self):
        new=row('dev.sample.a','some/first','v2',2)
        new['about']='untrusted new value'
        other=row('dev.sample.b','some/second','v2',2)
        original=copy.deepcopy(self.before)
        merged,n=targeted_release_patch(self.before,{'apps':[new,other]}, {'some/first'})
        self.assertEqual(n,1)
        self.assertEqual(merged['apps'][0]['about'],'existing text')
        self.assertEqual(merged['apps'][1],self.b)
        self.assertEqual(merged['providers'],self.before['providers'])
        self.assertEqual(original,self.before)
        stage=copy.deepcopy(self.state)
        stage['repos']['42']['apps']=[new]
        stage['repos']['43']['apps']=[other]
        stage['runs']=['non-authoritative']
        verified=verified_state(self.state,stage,{'some/first'},merged,self.before,'release')
        self.assertEqual(verified['runs'],['keep'])
        self.assertEqual(verified['repos']['43'],self.state['repos']['43'])
        self.assertEqual(verified['repos']['42']['apps'][0]['releaseTag'],'v2')

    def test_publish_verified_metadata_and_keep_other_catalog_fields(self):
        self.a.update(shortDescription='old',longDescription='preserve',screenshots=['https://example.org/old.png'])
        new={**row('dev.sample.a','some/first','v2',2),'shortDescription':'new',
             'longDescription':' ', 'screenshots':['https://example.org/new.png']}
        after,count=targeted_release_patch(self.before,{'apps':[new]},{'some/first'})
        self.assertEqual(count,1)
        self.assertEqual(after['apps'][0]['shortDescription'],'new')
        self.assertEqual(after['apps'][0]['longDescription'],'preserve')
        self.assertEqual(after['apps'][0]['screenshots'],['https://example.org/new.png'])
        self.assertEqual(after['apps'][1],self.b)
        stage=copy.deepcopy(self.state)
        stage['repos']['42']['apps']=[new]
        updated=verified_state(self.state,stage,{'some/first'},after,self.before,'release')
        self.assertEqual(updated['repos']['42']['apps'][0]['screenshots'],['https://example.org/new.png'])
        for unsolicited in ({'shortDescription':'empty old tag'},
                            {'screenshots':[]},{'screenshots':['https://x.example/a', 'http://bad.example/b']}):
            invalid={**self.before,'apps':[{**self.a,**unsolicited},self.b]}
            with self.assertRaises(ValueError):
                verify(self.before,invalid,{'some/first'})

    def test_changed_signer_and_injected_membership_cannot_publish(self):
        wrong=row('dev.sample.a','some/first','v2',2,'b'*64)
        invented=row('dev.sample.x','some/first')
        after,count=targeted_release_patch(self.before,{'apps':[wrong,invented]}, {'some/first'})
        self.assertEqual(count,0)
        self.assertEqual(after,self.before)

    def test_discovery_adds_only_new_verified_members_without_replacing_existing(self):
        extra=row('dev.sample.c','another/project')
        changed=row('dev.sample.a','another/project')
        result,count=merge_public(self.before,{'apps':[extra,changed]}, {'another/project'})
        self.assertEqual(count,1)
        self.assertEqual(result['apps'],[self.a,self.b,extra])
        stage=copy.deepcopy(self.state)
        stage['repos']['99']={'repo':{'name':'another/project'},'apps':[extra,changed]}
        state=verified_state(self.state,stage,{'another/project'},result,self.before,'discovery')
        self.assertEqual(state['repos']['99']['apps'],[extra])
        self.assertEqual({k:state['repos'][k] for k in self.state['repos']},self.state['repos'])

    def test_public_and_private_apk_changes_must_agree(self):
        after,n=targeted_release_patch(self.before,{'apps':[row('dev.sample.a','some/first','v2',2)]},{'some/first'})
        self.assertEqual(n,1)
        with self.assertRaises(ValueError):
            verified_state(self.state,self.state,{'some/first'},after,self.before,'release')
