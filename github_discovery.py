"""Bounded first-party GitHub discovery. Results are hints, never publication evidence."""
import datetime as dt
import re
from urllib.parse import urlencode, urlsplit

REPO=re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')
D=dt.timedelta
PAGE=30
MAX_QUEUE=360
EXACT_WORD=re.compile(r'(?<![A-Za-z0-9_])shizuku(?![A-Za-z0-9_])',re.I)
CHANNELS=('readme','merged_pr')
BACKFILL_DAYS=28
BACKFILL_PROBES=6

def repository_name(value):
    if isinstance(value,str) and REPO.fullmatch(value) and value.rsplit('/',1)[-1] not in ('.','..'):
        return value

def search_path(channel,job):
    span=job['start']+'..'+job['end']
    if channel=='readme':
        e='repositories'
        q='shizuku apk in:readme fork:false archived:false pushed:'+span
    else:
        e='issues'
        q='shizuku in:title is:pr is:merged is:public merged:'+span
    return '/search/'+e+'?'+urlencode({'q':q,'sort':'updated','order':'desc','per_page':PAGE,'page':job['page']})

def match_name(item,channel):
    if not isinstance(item,dict):return None
    if channel=='readme':
        if item.get('private') or item.get('fork') or item.get('archived'):return None
        return repository_name(item.get('full_name'))
    if not isinstance(item.get('pull_request'),dict) or item.get('state')!='closed':
        return None
    if not isinstance(item.get('title'),str) or not EXACT_WORD.search(item['title']):
        return None
    # Never follow raw result URLs; only construct requests against GitHub's known /repos endpoint.
    try:p=urlsplit(item.get('repository_url',''))
    except (TypeError,ValueError):return None
    if p.scheme!='https' or p.netloc!='api.github.com' or p.query or p.fragment or not p.path.startswith('/repos/'):
        return None
    return repository_name(p.path[7:])

def _finish_window(track):
    if not track['jobs']:
        track['completeThrough']=track['target']

def _start_window(track,today):
    if track.get('jobs'):return
    if track.get('completeThrough')==today.isoformat():return
    def j(a,b):return dict(start=str(a),end=str(b),page=1)
    if through:=track.get('completeThrough'):
        start=max(today-D(days=180),dt.date.fromisoformat(through)-D(days=3))
        if start>today:return
        jobs=[j(start,today)]
    else:
        # Newest candidates can reach the scanner now; older adopted projects backfill over runs.
        jobs=[j(today-D(days=6),today),j(today-D(days=29),today-D(days=7)),
              j(today-D(days=180),today-D(days=30))]
    track.update(target=today.isoformat(),jobs=jobs)

def run(api,store,today,register,soft_error=(OSError,ValueError),max_probes=12):
    d=store.setdefault('githubDocs',{})
    tracks=d.setdefault('tracks',{})
    todo=d.setdefault('queue',{})
    cooldown={k:v for k,v in d.get('skipped',{}).items() if v>=str(today-D(days=21))}
    d['skipped']=cooldown
    known={r['repo']['name'].casefold() for r in store['repos'].values() if r.get('repo',{}).get('name')}
    for k in list(todo):
        if k in known:todo.pop(k)
    metrics={'status':'ok','candidates':0,'enrolled':0,'searchRequests':0,'repoProbes':0,'errors':0}
    def scan_page(channel,track,index,backfill=False):
        if not track['jobs'] or len(todo)>MAX_QUEUE-PAGE:return
        j=track['jobs'][index]
        try:
            metrics['searchRequests']+=1
            if backfill:metrics['historicalSearchRequests']+=1
            res,_=api.get(search_path(channel,j))
        except soft_error:
            metrics['errors']+=1; return
        if not isinstance(res,dict) or res.get('incomplete_results') or not isinstance(res.get('items'),list) or not isinstance(res.get('total_count'),int):
            metrics['errors']+=1;return
        n=res['total_count']
        a,b=map(dt.date.fromisoformat,(j['start'],j['end']))
        if n>1000 and a<b:
            mid=a+(b-a)//2
            low=dict(start=str(a),end=str(mid),page=1)
            high=dict(start=str(mid+D(days=1)),end=str(b),page=1)
            track['jobs'][index:index+1]=[low,high] if backfill else [high,low]
            return
        if n>1000:
            note='Documentation search cap: '+channel+' '+str(a)
            if note not in store['coverageWarnings']:store['coverageWarnings'].append(note)
        for item in res['items'][:PAGE]:
            name=match_name(item,channel)
            if not name:continue
            k=name.casefold()
            if k in known or k in cooldown:continue
            if k not in todo:
                todo[k]={'name':name,'signals':[]};metrics['candidates']+=1
                if backfill:metrics['historicalCandidates']+=1
            if backfill:todo[k]['historical']=True
            if channel not in todo[k]['signals']:todo[k]['signals'].append(channel)
        if j['page']*PAGE>=min(1000,n) or len(res['items'])<PAGE:
            track['jobs'].pop(index);_finish_window(track)
        else:j['page']+=1

    metrics.update(historicalSearchRequests=0,historicalCandidates=0)
    for channel in CHANNELS:
        track=tracks.setdefault(channel,{})
        resuming=bool(track.get('jobs'))
        _start_window(track,today)
        if not track.get('jobs'):continue
        scan_page(channel,track,0)
        # A single extra merged-PR page per run makes older projects visible without
        # starving recent searches, changing the schedule, or resetting state.
        jobs=track['jobs']
        if (channel!='merged_pr' or not resuming or track.get('completeThrough')
            or len(jobs)<2 or len(todo)>MAX_QUEUE-PAGE):continue
        i=min(range(1,len(jobs)),key=lambda k:jobs[k]['start'])
        j=jobs[i]
        a,b=map(dt.date.fromisoformat,(j['start'],j['end']))
        if a>today-D(days=30):continue
        # Only split an unstarted range; preserve any saved page cursor.
        edge=a+D(days=BACKFILL_DAYS-1)
        if j['page']==1 and b>edge:
            jobs[i:i+1]=[dict(start=str(a),end=str(edge),page=1),
                         dict(start=str(edge+D(days=1)),end=str(b),page=1)]
        scan_page(channel,track,i,backfill=True)
    # Reserve at most half the old metadata budget for historical leads. Keep
    # FIFO ordering within both groups and retain the original overall probe cap.
    rows=list(todo.items())
    historical=[(k,h) for k,h in rows if h.get('historical')][:min(BACKFILL_PROBES,(max_probes+1)//2)]
    priority={k for k,_ in historical}
    for k,hint in (historical+[(k,h) for k,h in rows if k not in priority])[:max_probes]:
        if k in known:todo.pop(k);continue
        try:
            metrics['repoProbes']+=1
            repo,_=api.get('/repos/'+hint['name'])
        except soft_error:
            metrics['errors']+=1
            todo[k]=todo.pop(k)  # transient failures move back, never get dropped
            continue
        canonical=repository_name(repo.get('full_name')) if isinstance(repo,dict) else None
        if not canonical or repo.get('private') is not False or repo.get('fork') or repo.get('archived') or repo.get('disabled') or type(repo.get('id')) is not int:
            todo.pop(k); cooldown[k]=str(today);continue
        if str(repo['id']) not in store['repos']:
            register(store,repo)
            if row:=store['repos'].get(str(repo['id'])):
                row['docDiscoveryOnly']=True
                row['docDiscoverySignals']=hint['signals']
                metrics['enrolled']+=1
        known.add(k);known.add(canonical.casefold());todo.pop(k)
    if len(cooldown)>1000:
        latest=sorted(cooldown,key=cooldown.get,reverse=True)[:1000]
        d['skipped']={k:cooldown[k] for k in latest}
    metrics.update(queue=len(todo),status='partial' if metrics['errors'] else 'ok',
                   searchPending=sum(len(t.get('jobs',[])) for t in tracks.values()))
    return metrics
