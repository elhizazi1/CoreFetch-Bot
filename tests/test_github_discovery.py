import datetime as dt
import unittest
from urllib.parse import urlsplit,parse_qs
import bot
import github_discovery as gd

DAY=dt.date(2026,12,4)
def repo(name,ident,**kw):
    return {'id':ident,'full_name':name,'private':False,'topics':[],**kw}
def merged(name,title='Support Shizuku',url=None):
    return {'state':'closed','pull_request':{'merged_at':'2026-12-03'},'title':title,
            'repository_url':url or 'https://api.github.com/repos/'+name}
def hits(items,n=None):
    return {'total_count':len(items) if n is None else n,'incomplete_results':False,'items':items}
class Fake:
    def __init__(self,readme=None,prs=None,repos=None):
        self.readme=readme or [];self.prs=prs or [];self.repos=repos or {};self.calls=[]
    def get(self,path):
        self.calls.append(path)
        if path.startswith('/search/repositories?'):return hits(self.readme),None
        if path.startswith('/search/issues?'):return hits(self.prs),None
        if path.startswith('/repos/'):
            v=self.repos.get(path[7:])
            if isinstance(v,Exception):raise v
            return v,None
        raise AssertionError(path)
class GitHubDocsTests(unittest.TestCase):
    def test_both_channels_admit_public_no_topic_repos_as_candidates_only(self):
        s=bot.randata()
        a=repo('alice/catalog',10);b=repo('reader/project',11)
        f=Fake([a],[merged('reader/project')],{'alice/catalog':a,'reader/project':b})
        r=gd.run(f,s,DAY,bot.register)
        self.assertEqual(r['enrolled'],2)
        self.assertEqual(r['searchRequests'],2)
        self.assertEqual(r['repoProbes'],2)
        self.assertIn('apk in:readme',parse_qs(urlsplit(f.calls[0]).query)['q'][0])
        self.assertIn('is:merged',parse_qs(urlsplit(f.calls[1]).query)['q'][0])
        self.assertEqual(s['repos']['10']['docDiscoverySignals'],['readme'])
        self.assertEqual(s['repos']['11']['docDiscoverySignals'],['merged_pr'])
        self.assertFalse(any(row.get('apps') for row in s['repos'].values()))
    def test_reject_custom_urls_mentions_and_nonmerged_issue_shapes(self):
        self.assertIsNone(gd.match_name(merged('a/b',url='https://example.com/repos/a/b'),'merged_pr'))
        self.assertIsNone(gd.match_name(merged('a/b','Mention shizukuban'),'merged_pr'))
        self.assertIsNone(gd.match_name(dict(merged('a/b'),pull_request=None),'merged_pr'))
        self.assertIsNone(gd.match_name(repo('a/b',1,archived=True),'readme'))
    def test_queue_persists_across_runs_and_limits_repo_probes(self):
        s=bot.randata()
        rs={f'owner/app{i}':repo(f'owner/app{i}',i+100) for i in range(24)}
        f=Fake(list(rs.values()),[],rs)
        a=gd.run(f,s,DAY,bot.register)
        b=gd.run(f,s,DAY,bot.register)
        self.assertEqual((a['enrolled'],a['queue'],b['enrolled'],b['queue']),(12,12,12,0))
        self.assertEqual(len(s['repos']),24)
    def test_known_repo_not_probed_and_duplicate_is_enrolled_once(self):
        a=repo('reader/project',17);s=bot.randata();bot.register(s,a)
        f=Fake([a],[merged('ReAdeR/project')],{'reader/project':a})
        r=gd.run(f,s,DAY,bot.register)
        self.assertEqual(r['repoProbes'],0)
        self.assertNotIn('docDiscoveryOnly',s['repos']['17'])
    def test_fork_checked_from_authoritative_repository_metadata(self):
        s=bot.randata()
        f=Fake([], [merged('other/project')], {'other/project':repo('other/project',55,fork=True)})
        r=gd.run(f,s,DAY,bot.register)
        self.assertFalse(s['repos'])
        self.assertEqual(r['enrolled'],0)
    def test_search_lane_failure_does_not_block_other_lane(self):
        s=bot.randata(); a=repo('reader/project',17)
        class Soft(Fake):
            def get(self,path):
                if path.startswith('/search/repositories?'):raise OSError('temporary')
                return super().get(path)
        f=Soft([], [merged('reader/project')], {'reader/project':a})
        r=gd.run(f,s,DAY,bot.register)
        self.assertEqual((r['status'],r['errors'],r['enrolled']),('partial',1,1))
        self.assertEqual(s['githubDocs']['tracks']['readme']['jobs'][0]['page'],1)
    def test_split_when_search_limit_exceeded(self):
        s=bot.randata()
        class Split(Fake):
            def get(self,path):return hits([],2000 if path.startswith('/search/repositories?') else 0),None
        r=gd.run(Split(),s,DAY,bot.register)
        self.assertEqual(r['enrolled'],0)
        j=s['githubDocs']['tracks']['readme']['jobs']
        self.assertEqual(len(j),4)
        self.assertGreater(j[0]['start'],j[1]['end'])

    def test_historical_lane_keeps_recent_cursor_and_adds_no_named_seed(self):
        s=bot.randata()
        new=dict(start='2026-11-28',end='2026-12-04',page=3)
        old=dict(start='2026-06-07',end='2026-11-04',page=1)
        s['githubDocs']={'tracks':{
            'readme':{'jobs':[], 'completeThrough':'2026-12-04'},
            'merged_pr':{'target':'2026-12-04','jobs':[new,old]}
        }}
        a=repo('arbitrary/historical-project',30)
        class Hist(Fake):
            def get(self,path):
                if not path.startswith('/search/'):return super().get(path)
                self.calls.append(path)
                q=parse_qs(urlsplit(path).query)
                if '2026-06-07..2026-07-04' in q['q'][0]:
                    return hits([merged(a['full_name'])]),None
                self.assert_recent(q)
                return hits([{}]*30,140),None
            def assert_recent(self,q):
                if q['page']!=['3']:raise AssertionError(q['page'])
        f=Hist(repos={a['full_name']:a})
        r=gd.run(f,s,DAY,bot.register)
        self.assertEqual((r['searchRequests'],r['historicalSearchRequests'],r['historicalCandidates']),(2,1,1))
        self.assertEqual(s['githubDocs']['tracks']['merged_pr']['jobs'],[dict(new,page=4),dict(old,start='2026-07-05')])
        self.assertEqual(s['repos']['30']['docDiscoverySignals'],['merged_pr'])
        self.assertFalse(s['repos']['30'].get('apps'))
        self.assertNotIn(a['full_name'],f.calls[1])

    def test_historical_probe_reserve_does_not_evict_normal_queue(self):
        s=bot.randata()
        s['githubDocs']={'tracks':{k:{'completeThrough':str(DAY)} for k in gd.CHANNELS}}
        names=[f'owner/app{i}' for i in range(26)]
        queue={n:{'name':n,'signals':['merged_pr'], 'historical':i>=13} for i,n in enumerate(names)}
        s['githubDocs']['queue']=queue
        f=Fake(repos={n:repo(n,i+50) for i,n in enumerate(names)})
        r=gd.run(f,s,DAY,bot.register)
        seen={v['repo']['name'] for v in s['repos'].values()}
        self.assertEqual(r['repoProbes'],12)
        self.assertEqual(seen,set(names[:6]+names[13:19]))
        self.assertEqual(len(s['githubDocs']['queue']),14)
