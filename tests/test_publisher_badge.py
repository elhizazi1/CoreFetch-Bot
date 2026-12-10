import json
import tempfile
import unittest
from pathlib import Path

import bot
import test_public


class TestPublisherBadge(unittest.TestCase):
    def test_requires_exact_package_and_rejects_malformed_or_conflicting_data(self):
        self.assertEqual(bot.publisher_packages('{'), [])
        self.assertEqual(bot.publisher_packages('{"requires_shizuku":true}'), [])
        self.assertEqual(bot.publisher_packages('{"package_name":"test.app","packageName":"other.app"}'), [])
        self.assertEqual(bot.publisher_packages('[{"package_name":"test.app"},{"applicationId":"test.second"}]'),
                         ['test.app', 'test.second'])

    def test_batches_without_rescan_or_override_and_refreshes_if_repo_changes(self):
        class Fake:
            calls=0
            raw_data='{"package_name":"test.app","requires_shizuku":false}'
            def raw(self,url):
                self.calls+=1
                self.url=url
                return self.raw_data
        api=Fake()
        common={'branch':'main','pushed':'today'}
        row={'repo':{'name':'dev/project',**common},'apps':[{'package':'test.app','shizukuRole':'optional'}, {'package':'other.app'}]}
        review={'repo':{'name':'dev/review',**common},'apps':[],'reviews':[{'package':'test.app'}]}
        other={'repo':{'name':'dev/other',**common},'apps':[{'package':'other.app'}]}
        bot.refresh_publisher_badges(api,[row,review,other],max_checks=1)
        self.assertEqual(api.calls,1)
        self.assertTrue(api.url.endswith('/dev/project/main/shizu_store.json'))
        self.assertIs(row['apps'][0]['publisherMetadataMatched'],True)
        self.assertIs(row['apps'][1]['publisherMetadataMatched'],False)
        self.assertEqual(row['apps'][0]['shizukuRole'],'optional')
        self.assertEqual(review['reviews'],[{'package':'test.app'}])
        bot.refresh_publisher_badges(api,[row,review,other],max_checks=1)
        self.assertEqual(api.calls,2)
        row['repo']['pushed']='tomorrow'
        api.raw_data=''
        bot.refresh_publisher_badges(api,[row,review,other],max_checks=1)
        self.assertEqual(api.calls,3)
        self.assertIs(row['apps'][0]['publisherMetadataMatched'],False)

    def test_public_builder_accepts_only_boolean_true(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            data=root/'catalog.json'
            rows=[{'package':'test.'+key,'publisherMetadataMatched':value} for key,value in
                  [('yes',True),('no',False),('lie','true')]]
            data.write_text(json.dumps({'apps':rows}))
            site=root/'site'
            run=test_public.TestPublicSite().run_builder(data,site)
            self.assertEqual(run.returncode,0,run.stderr)
            out=json.loads((site/'catalog.json').read_text())['apps']
            self.assertIs(out[0]['publisherMetadataMatched'],True)
            self.assertNotIn('publisherMetadataMatched',out[1])
            self.assertNotIn('publisherMetadataMatched',out[2])
