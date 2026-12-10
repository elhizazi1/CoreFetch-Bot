import json
import unittest
from unittest.mock import patch
import bot

def row(name,package=None,**kw):
    return {'repo':{'name':'dev/'+name,'branch':'main','pushed':'unchanged','topics':[]},
            'last':kw.get('last',1),'apps':[{'package':package}] if package else [],
            'reviews':kw.get('reviews',[])}

def cache(r,ps):
    r['publisherMetadata']={'key':bot.publisher_key(r),'packages':ps,'profiles':{}}
    return r

class Fake:
    def __init__(self,raw):
        self.content=raw;self.calls=[]
    def check(self):pass
    def raw(self,url):
        self.calls.append(url)
        if isinstance(self.content,Exception):raise self.content
        return self.content

class PublisherPriorityTests(unittest.TestCase):
    def test_exact_binary_match_precedes_new_hint_and_keeps_an_ordinary_slot(self):
        ordinary=row('a','org.a.app')
        wrong=cache(row('b','org.b.app'),['org.wrong.app'])
        hint=cache(row('new',last=0),['org.new.app'])
        good=cache(row('good','org.good.app'),['org.good.app'])
        self.assertEqual([bot.publisher_priority(x) for x in (ordinary,wrong,hint,good)],[0,0,1,2])
        self.assertEqual(bot.reserve_publisher_slots([ordinary,hint,good,wrong],2),[good,ordinary])
        self.assertEqual(bot.reserve_publisher_slots([ordinary,wrong],1),[ordinary])
        self.assertEqual(bot.reserve_publisher_slots([ordinary,good],0),[])

    def test_pending_exact_match_promotes_and_duplicate_entries_do_not(self):
        good=cache(row('good',reviews=[{'package':'org.good.app'}]),['org.good.app'])
        self.assertEqual(bot.publisher_priority(good),2)
        self.assertEqual(bot.publisher_packages(json.dumps([{'package_name':'org.good.app'},{'applicationId':'org.good.app'}])),[])
        good['repo']['pushed']='new push'
        self.assertEqual(bot.publisher_priority(good),0)

    def test_bounded_probe_rotates_and_does_not_download_any_apk(self):
        a,b=row('a',last=0),row('b',last=0)
        failure=Fake(OSError('temporary'))
        r=bot.prime_publisher_metadata(failure,[a,b],100,max_checks=1)
        self.assertEqual((r['checked'],r['waiting']),(1,2))
        good=Fake('{"package_name":"org.b.app"}')
        r=bot.prime_publisher_metadata(good,[a,b],200,max_checks=1)
        self.assertIn('/dev/b/main/shizu_store.json',good.calls[0])
        self.assertEqual((r['waiting'],r['unconfirmedHints']),(1,1))
        repeat=Fake('')
        r=bot.prime_publisher_metadata(repeat,[b],300,max_checks=1)
        self.assertEqual((r['checked'],len(repeat.calls)),(0,0))

    def test_positive_old_classification_gets_refresh_but_declaration_alone_does_not(self):
        pkg='org.test.app'
        a=row('a',pkg)
        f=Fake('{"package_name":"org.test.app","shizuku_role":"secondary"}')
        bot.load_publisher_metadata(f,a)
        self.assertFalse(bot.needs_role_metadata(a))
        a['apps'][0]['evidence']={'dexComplete':True,'dexCalls':['verified-call']}
        self.assertTrue(bot.needs_role_metadata(a))
        self.assertTrue(bot.refresh_role_metadata(f,a))
        self.assertEqual(len(f.calls),1)
        self.assertEqual(a['publisherRoles']['profiles'][pkg]['role'],'secondary')

    def test_coverage_shows_remaining_partitions_even_when_topics_complete(self):
        st={'fullDate':'2026-12-03','discovery':[],'githubDocs':{'queue':{'a/b':{}},
            'tracks':{'readme':{'jobs':[],'completeThrough':'2026-12-04'},
                      'merged_pr':{'jobs':[{'start':'2026-06-07','end':'2026-07-04','page':2}]}}}}
        cp=bot.coverage_checkpoint(st,{'githubDocs':{'errors':2}})
        self.assertEqual(cp['topicPartitionsRemaining'],0)
        self.assertEqual(cp['docsTracks']['merged_pr']['remainingPartitions'],1)
        self.assertEqual(cp['docsTracks']['merged_pr']['next']['page'],2)
        self.assertEqual((cp['docsCandidateQueue'],cp['docSearchErrors']),(1,2))

    def test_beta_with_valid_publisher_hint_is_not_a_publishable_release(self):
        from test_catalog import Fake as Releases, INFO, PKG, RELS
        beta=Releases([dict(RELS[0],prerelease=True)])
        r={'repo':dict(INFO),'last':0}
        cache(r,[PKG])
        self.assertEqual(bot.publisher_priority(r),1)
        self.assertEqual(bot.check_repo(beta,r,4,100),'no_release_apk')
        self.assertEqual(r['releaseAvailability'],'prerelease_only')
        self.assertEqual(r['apps'],[])
        self.assertEqual(beta.downloads,[])

    def test_beta_notice_uses_explicit_declaration_and_never_admits_apk(self):
        from test_catalog import Fake as Releases, INFO, PKG, RELS
        r={'repo':dict(INFO),'last':0}
        api=Releases([dict(RELS[0],prerelease=True)])
        self.assertEqual(bot.check_repo(api,r,4,100),'no_release_apk')
        f=Fake(json.dumps({'package_name':PKG,'requires_shizuku':True}))
        self.assertEqual(bot.prime_publisher_metadata(f,[r],100,max_checks=1)['checked'],1)
        self.assertEqual(bot.review_report_row(r)['publisherStableNotice'],[PKG])
        self.assertFalse(r['apps'])
