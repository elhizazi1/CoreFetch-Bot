"""Render a separate storefront section from positive APK scan evidence."""
import json
import re
from urllib.parse import unquote, urlsplit
from catalog_metrics import copy_count
from artwork import web_art, embedded_icon
from experimental_releases import exact_github, signed_release_asset, safe_tag

PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
REASON = "Static evidence or role needs review"


def github_release(value, repo, tag):
    if not isinstance(value, str) or any(ord(c) < 33 or c == chr(92) for c in value):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (url.scheme != "https" or url.netloc.lower() != "github.com"
            or url.query or url.fragment or not isinstance(tag, str) or not tag
            or len(tag) > 256 or any(c in ("", ".", "..") for c in tag.split("/"))):
        return None
    prefix = f"/{repo}/releases/tag/"
    path = unquote(url.path)
    if path[:len(prefix)].lower() == prefix.lower() and path[len(prefix):] == tag:
        return value
    return None


def pending_rows(review, published):
    """Never include manifest-only detections, rejected APKs, or listed packages."""
    groups = {}
    repos = review.get("repositories", []) if isinstance(review, dict) else []
    if not isinstance(repos, list):
        return []
    for group in repos:
        if not isinstance(group, dict):
            continue
        repo = group.get("repository")
        if not isinstance(repo, str) or not REPO.fullmatch(repo) or repo.split("/")[-1] in (".", ".."):
            continue
        entries = group.get("entries")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("reason") != REASON:
                continue
            package = entry.get("package")
            asset = entry.get("asset")
            evidence = entry.get("evidence")
            if (not isinstance(package, str) or not PACKAGE.fullmatch(package) or package in published
                    or not isinstance(asset, str) or not asset.lower().endswith(".apk")
                    or not isinstance(evidence, dict)):
                continue
            calls = evidence.get("dexCalls")
            proven_dex = evidence.get("dexComplete") is True and isinstance(calls, list) and any(
                isinstance(call, str) and call.startswith("L") and ";->" in call for call in calls)
            proven_source = (evidence.get("sourceBinding") == "matched_release_application_id_fallback"
                             and bool(evidence.get("sourceCalls")) and "ShizukuProvider" in (evidence.get("apkManifest") or []))
            if not (proven_dex or proven_source):
                continue
            tag = entry.get("releaseTag")
            link = github_release(entry.get("releaseUrl"), repo, tag)
            if link:
                groups.setdefault(package, {})[(repo, tag)] = link
    return sorted(groups.items(), key=lambda item: (min(item[1])[0].split("/")[-1].casefold(), item[0]))


def notes_by_release(review):
    # Read only public, allowlisted fields, never raw Scanner/Dex method identifiers.
    out={}
    if not isinstance(review,dict) or not isinstance(review.get('repositories'),list):
        return out
    for group in review['repositories']:
        if not isinstance(group,dict) or not isinstance(group.get('entries'),list):
            continue
        repo=group.get('repository')
        if not isinstance(repo,str):
            continue
        for entry in group['entries']:
            if not isinstance(entry,dict):
                continue
            package,tag=entry.get('package'),entry.get('releaseTag')
            if not isinstance(package,str) or not isinstance(tag,str):
                continue
            ev=entry.get('evidence')
            n=entry.get('usageNotes')
            if not isinstance(ev,dict) or entry.get('reason')!=REASON:
                continue
            if not isinstance(n,dict):
                n={}
            k=(repo,tag,package)
            scan=set(out.get(k,{}).get('scan',[]))
            if ev.get('dexComplete') is True and ev.get('dexCalls'):
                scan.add('APK')
            if ev.get('sourceBinding')=='matched_release_application_id_fallback' and ev.get('sourceCalls'):
                scan.add('سورس الإصدار')
            if not scan:
                continue
            out[k]={**n,'scan':sorted(scan)}
    return out


def pending_payload(review,published):
    """Project pending review evidence into the same frontend card schema."""
    rows=pending_rows(review,published)
    if not rows:
        return []
    notes=notes_by_release(review)
    entries={}
    for group in review.get('repositories',[]):
        if not isinstance(group,dict) or not isinstance(group.get('repository'),str):
            continue
        for e in group.get('entries',[]) if isinstance(group.get('entries'),list) else []:
            if (not isinstance(e,dict) or not isinstance(e.get('package'),str)
                    or not isinstance(e.get('releaseTag'),str) or not isinstance(e.get('evidence'),dict)
                    or e.get('reason')!=REASON):
                continue
            k=(group['repository'],e['releaseTag'],e['package'])
            if k not in notes:
                continue
            prior=entries.get(k)
            def quality(item):
                raw=item.get('storeCard')
                return (bool(signed_release_asset(k[0],k[1],item.get('verifiedApk'))),
                        bool(isinstance(raw,dict) and raw.get('embeddedIcon')))
            if prior is None or quality(e)>quality(prior):
                entries[k]=e
    out=[]
    for package,releases in rows:
        def priority(release):
            entry=entries.get((*release,package),{})
            stored=entry.get('storeCard')
            return (not bool(signed_release_asset(*release,entry.get('verifiedApk'))),
                    not bool(isinstance(stored,dict) and (stored.get('icon') or stored.get('embeddedIcon'))),release)
        repo,tag=min(releases,key=priority)
        entry=entries.get((repo,tag,package),{})
        raw=entry.get('storeCard')
        raw=raw if isinstance(raw,dict) else {}
        note=notes.get((repo,tag,package),{})
        app={'package':package,'repository':repo,'name':repo.split('/')[-1].replace('-',' ').replace('_',' '),
             'releaseTag':tag,'version':tag,'releaseUrl':releases[(repo,tag)],'shizukuRole':'unclassified','pendingReview':True}
        copy_count(app,'githubStars',entry.get('githubStars'))
        for key,max_len in (('name',100),('shortDescription',280),('version',100),('versionName',100),('license',100),('sourceType',50),('category',100),('longDescription',6000)):
            val=raw.get(key)
            if isinstance(val,str) and val.strip():
                app[key]=val[:max_len]
        if not app.get('shortDescription') and isinstance(note.get('description'),str):
            app['shortDescription']=note['description'][:280]
        for key in ('icon','banner'):
            if art:=web_art(raw.get(key)):
                app[key]=art
        if art:=embedded_icon(raw.get('embeddedIcon')):
            app['embeddedIcon']=art
        if isinstance(raw.get('screenshots'),list):
            app['screenshots']=[v for x in raw['screenshots'][:12] if (v:=web_art(x))]
        if type(raw.get('versionCode')) in (str,int):
            app['versionCode']=raw['versionCode']
        apk=raw.get('apk')
        if isinstance(apk,dict):
            app['apk']={k:apk[k] for k in ('name','size') if type(apk.get(k)) in (int,str)}
        if entry.get('publisherMetadataMatched') is True:
            app['publisherMetadataMatched']=True
        if verified:=signed_release_asset(repo,tag,entry.get('verifiedApk')):
            app['apk']=verified
        app['usageNotes']={k:note[k][:280] for k in ('developer','community','readme','description','readmeCommit','sourceStatus')
                           if isinstance(note.get(k),str) and note[k]}
        app['usageNotes']['publisherClosed']=note.get('publisherClosed') is True
        app['usageNotes']['scan']=[x for x in note.get('scan',[]) if x in ('APK','سورس الإصدار')]
        topics=note.get('topics')
        app['usageNotes']['topics']=[x for x in topics if x in ('shizuku','shizucorefetch','shizuku-android')] if isinstance(topics,list) else []
        app['otherReviewReleases']=[{'label':r+' · '+t,'url':url} for (r,t),url in sorted(releases.items()) if (r,t)!=(repo,tag)]
        out.append(app)
    return out


def beta_payload(review):
    source=review.get('betaBuilds') if isinstance(review,dict) else None
    out={}
    for a in source if isinstance(source,list) else []:
        if not isinstance(a,dict) or a.get('betaRelease') is not True:continue
        repo,pkg,tag=a.get('repository'),a.get('package'),a.get('releaseTag')
        if (not isinstance(repo,str) or not REPO.fullmatch(repo) or repo.split('/')[-1] in ('.','..')
              or not isinstance(pkg,str) or not PACKAGE.fullmatch(pkg) or not safe_tag(tag)):
            continue
        if not exact_github(a.get('releaseUrl'),repo,'releases/tag/'+tag):continue
        if not (apk:=signed_release_asset(repo,tag,a.get('apk'),beta=True)):continue
        x={'package':pkg,'repository':repo,'releaseTag':tag,'releaseUrl':a['releaseUrl'],
           'betaRelease':True,'apk':apk,'shizukuRole':'unclassified','sourceType':'source_unverified'}
        copy_count(x,'githubStars',a.get('githubStars'))
        for k,n in (('name',100),('shortDescription',280),('longDescription',3200),('versionName',100),('publishedAt',40)):
            if isinstance(a.get(k),str):x[k]=a[k][:n]
        if not x.get('name'):x['name']=repo.split('/')[-1]
        if type(a.get('versionCode')) in (str,int):x['versionCode']=a['versionCode']
        if v:=embedded_icon(a.get('embeddedIcon')):x['embeddedIcon']=v
        for k in ('icon','banner'):
            if v:=web_art(a.get(k)):x[k]=v
        for k in ('publisherMetadataMatched','awaitingStable'):
            if a.get(k) is True:x[k]=True
        out.setdefault((repo.casefold(),pkg),x)
    return list(out.values())[:100]


def publisher_status_payload(review, published, pending, beta):
    """Show publisher-declared entries without granting APK or verified status."""
    seen=set(published)|{x['package'] for x in pending}
    beta_keys={(x['repository'].casefold(),x['package']) for x in beta}
    out={}
    groups=review.get('repositories') if isinstance(review,dict) else None
    for g in groups if isinstance(groups,list) else []:
        if not isinstance(g,dict) or g.get('releaseAvailability')!='prerelease_only':
            continue
        repo=g.get('repository')
        if not isinstance(repo,str) or not REPO.fullmatch(repo) or repo.split('/')[-1] in ('.','..'):
            continue
        packages=g.get('publisherStableNotice')
        cards=g.get('publisherCards')
        for pkg in packages[:20] if isinstance(packages,list) else []:
            if not isinstance(pkg,str) or not PACKAGE.fullmatch(pkg) or pkg in seen:
                continue
            key=(repo.casefold(),pkg)
            if key in beta_keys:
                continue
            card=cards.get(pkg) if isinstance(cards,dict) else None
            card=card if isinstance(card,dict) else {}
            x={'package':pkg,'repository':repo,'name':repo.split('/')[-1].replace('_',' '),
               'publisherMetadataDeclared':True,'awaitingStable':True,'statusOnly':True,
               'sourceType':'source_unverified','shizukuRole':'unclassified'}
            for k,limit in (('name',100),('shortDescription',280),('longDescription',3200)):
                if isinstance(v:=card.get(k),str) and v.strip():x[k]=v[:limit]
            for k in ('icon','banner'):
                if v:=web_art(card.get(k)):x[k]=v
            out.setdefault(key,x)
    return sorted(out.values(),key=lambda a:(a['name'].casefold(),a['package']))[:30]


def add_pending_section(page, review_path, public, generated_at=None):
    if not review_path.is_file():
        return page
    try:
        review=json.loads(review_path.read_text(encoding='utf-8'))
    except (OSError,UnicodeError,json.JSONDecodeError):
        return page
    published={x['package'] for x in public}
    pending=pending_payload(review,published)
    beta=beta_payload(review)
    safe=json.dumps({'generatedAt':generated_at,'apps':pending,'betaApps':beta,
                     'statusApps':publisher_status_payload(review,published,pending,beta)},
                    ensure_ascii=False,separators=(',',':')).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    marker='<script type="application/json" id="cfPendingData"></script>'
    return page.replace(marker,marker.replace('</script>',safe+'</script>'),1)
