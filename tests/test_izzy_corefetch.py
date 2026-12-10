import importlib.util
import sys
import unittest
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

import bot
import fdroid_feed as feed
import fdroid_sync as sync

SITE=Path(__file__).resolve().parents[1]/'site'
sys.path.insert(0,str(SITE))
spec=importlib.util.spec_from_file_location('cf_iz_public',SITE/'build_public.py')
pub=importlib.util.module_from_spec(spec);spec.loader.exec_module(pub)

PK='dev.sample.app'
URL=feed.IZZY_BASE+'/'+PK+'_10.apk'
BLOCK='dev.example.archivedfork'

class IzzyTests(unittest.TestCase):
    def test_source_exact_package_and_host(self):
        self.assertEqual(pub.distribution_url(URL,PK,True,'izzy'),URL)
        self.assertIsNone(pub.distribution_url(URL,PK,True,'fdroid'))
        self.assertIsNone(pub.distribution_url(URL,'dev.wrong.app',True,'izzy'))
        self.assertIsNone(pub.distribution_url(URL+'?track=1',PK,True,'izzy'))
        self.assertIsNone(pub.distribution_url(URL.replace('apt.izzysoft.de','apt.izzysoft.de.invalid'),PK,True,'izzy'))
    def test_static_network_allowlist_and_separate_trust_roots(self):
        with self.assertRaisesRegex(ValueError,'source URL'):
            feed.fetch(URL,1,feed.BASE)
        with self.assertRaisesRegex(ValueError,'signing key'):
            feed.signed_entry(b'',feed.PIN,'NEBO')
    def test_fork_is_explicitly_held_before_review(self):
        approved=sync.approvals('izzy')
        self.assertEqual(approved,{})
        self.assertNotIn(BLOCK,approved)
        apps,queue,download,_=feed.review({BLOCK:{'package':BLOCK}},approved,[],{},excluded={BLOCK:{'reason':'archived_fork','upstreamPackage':'dev.example.original'}})
        self.assertFalse(apps or download)
        self.assertEqual(queue[0]['status'],'archived_fork')
        self.assertEqual(queue[0]['upstreamPackage'],'dev.example.original')
    def test_izzy_failure_does_not_mutate_fdroid_checkpoint(self):
        st=bot.randata();st['fdroid']={'stats':{'status':'ok'}}
        st['izzy']={'rows':[{'package':PK}],'stats':{'active':1}}
        with patch('bot.subprocess.run',side_effect=URLError('test outage')):
            bot.refresh_fdroid(st,'izzy')
        self.assertEqual(st['izzy']['stats']['status'],'cached')
        self.assertEqual(st['izzy']['rows'],[{'package':PK}])
        self.assertEqual(st['fdroid'],{'stats':{'status':'ok'}})
