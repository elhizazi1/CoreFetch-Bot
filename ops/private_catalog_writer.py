"""Apply a verified batch to exactly the private checkpoint it was scanned against."""
import argparse
import copy
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'site'))

from apk_signatures import verified_signers
from discovery_batch import merge_public, names
from fast_release import batch_targets, DISPLAY_FIELDS, display_patch, merge_release, target_repositories
from publish_details import release_index
from verify_release_delta import app_map, verify

def slug(row):
    return str(row.get('repository','')).casefold()


def targeted_release_patch(before,candidate,allowed):
    incoming=app_map(candidate)
    rows=[]
    count=0
    for row in before['apps']:
        key=(row['package'],row.get('distribution') or 'github')
        new=incoming.get(key)
        if (new is None or key[1]!='github' or slug(row) not in allowed
                or slug(row)!=slug(new) or row.get('releaseTag')==new.get('releaseTag')):
            rows.append(row)
            continue
        try:
            patch=merge_release(row,new)
        except (KeyError,TypeError,ValueError):
            rows.append(row)
            continue
        rows.append(patch)
        count+=int(patch!=row)
    updated={**before,'apps':rows}
    if count:
        updated['generatedAt']=candidate.get('generatedAt') or before.get('generatedAt')
        verify(before,updated,allowed)
    return updated,count


def targeted_metadata_patch(before, candidate, old, staged, targets):
    incoming = app_map(candidate)
    acknowledged = {repo: sha for repo, sha in targets.items()
                    if (staged.get('metadataChecked') or {}).get(repo) == sha
                    }
    updated_state = copy.deepcopy(old)
    proven = {}
    for rid, prior in old['repos'].items():
        repo = str((prior.get('repo') or {}).get('name', '')).casefold()
        if repo not in acknowledged:
            continue
        fresh = staged['repos'].get(rid)
        if (not fresh or fresh.get('repo') != prior.get('repo') or
                {a['package'] for a in prior['apps']} != {a['package'] for a in fresh['apps']}):
            raise ValueError('Metadata target changed repository or membership')
        by_package = {a['package']: a for a in fresh['apps']}
        for index, base in enumerate(prior['apps']):
            new = by_package[base['package']]
            not_display = (base.keys() | new.keys()) - DISPLAY_FIELDS - {'sources'}
            if any(base.get(k) != new.get(k) for k in not_display):
                raise ValueError('Metadata target altered verified release fields')
            for field in DISPLAY_FIELDS:
                if new.get(field) != base.get(field) and field not in display_patch(
                    {k:v for k,v in base.items() if k != 'sources'},
                    {k:v for k,v in new.items() if k != 'sources'}):
                    raise ValueError('Metadata target attempted to erase or publish invalid fields')
            fields = {k for k in DISPLAY_FIELDS if base.get(k) != new.get(k)}
            proven[(base['package'], repo)] = fields
            updated_state['repos'][rid]['apps'][index] = copy.deepcopy(new)
    updated_state.setdefault('metadataChecked', {}).update(acknowledged)
    rows=[]
    total=0
    for orig in before['apps']:
        k=(orig['package'],orig.get('distribution') or 'github')
        new=incoming.get(k,{})
        repo=slug(orig)
        fields=proven.get((orig['package'],repo),set())
        if k[1] != 'github' or not fields or slug(new)!=repo:
            rows.append(orig)
            continue
        patch=display_patch(orig,{k:v for k,v in new.items() if k in fields})
        rows.append({**orig,**patch})
        total+=bool(patch)
    return {**before,'apps':rows},updated_state,total,acknowledged


def verified_state(old,new,allowed,after,prior,kind):
    """Unrelated internal state and archived rows are taken from the current private baseline."""
    before=app_map(prior)
    added=app_map(after)
    changes={key:row for key,row in added.items() if before.get(key)!=row and slug(row) in allowed}
    original=old.get('repos')
    staged=new.get('repos')
    if not isinstance(original,dict) or not isinstance(staged,dict):
        raise ValueError('bad checkpoint structure')
    result={**old,'repos':copy.deepcopy(original)}
    applied=set()
    for rid,row in staged.items():
        n=str((row.get('repo') or {}).get('name','')).casefold()
        if n not in allowed or not str(rid).isdigit():
            continue
        apps=row.get('apps') or []
        selected={app['package']:app for app in apps if (app['package'],'github') in changes}
        if not selected:
            continue
        if any(not verified_signers(app.get('apk')) or slug(app)!=n for app in selected.values()):
            raise ValueError('staged package not eligible')
        existing=result['repos'].get(rid)
        if kind=='release':
            if not existing or str(existing.get('repo',{}).get('name','')).casefold()!=n:
                raise ValueError('missing existing repository')
            for i, previous in enumerate(existing.get('apps',[])):
                newer=selected.get(previous['package'])
                if newer:
                    expected=changes[(previous['package'],'github')]
                    if newer.get('releaseTag')!=expected.get('releaseTag'):
                        raise ValueError('internal/public release mismatch')
                    existing['apps'][i]=merge_release(previous,newer)
                    applied.add((previous['package'],'github'))
        else:
            if existing and existing.get('apps'):
                raise ValueError('discovery would replace an existing repository')
            result['repos'][rid]={**row,'apps':list(selected.values())}
            applied.update((p,'github') for p in selected)
    if applied!=set(changes):
        raise ValueError('private and public updates disagree')
    # Keep all prior history. Accept at most the scanner's single new result record.
    previous_history=old.get('history',[])
    scanned_history=new.get('history',[])
    if (isinstance(previous_history,list) and isinstance(scanned_history,list) and scanned_history
            and scanned_history[:-1]==previous_history[-149:] and isinstance(scanned_history[-1],dict)):
        event=scanned_history[-1]
        if event.get('at')!=after.get('generatedAt'):
            raise ValueError('history and catalog timestamps disagree')
        result['history']=[*previous_history,event]
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--private',type=Path,required=True)
    p.add_argument('--incoming',type=Path,required=True)
    p.add_argument('--site',type=Path,required=True)
    p.add_argument('--base',required=True)
    p.add_argument('--kind',choices=('release','discovery'),required=True)
    p.add_argument('--repos',required=True)
    o=p.parse_args()
    if not re.fullmatch('[a-f0-9]{40}',o.base) or (o.incoming/'base-rev').read_text().strip()!=o.base:
        raise SystemExit('Private checkpoint moved; leaving the live catalog unchanged.')
    targets=batch_targets(o.repos) if o.kind=='release' else ()
    selected=(tuple(slug+('@'+sha if sha else '') for slug,sha in targets)
              if o.kind=='release' else names(o.repos))
    plan=json.loads((o.incoming/'plan.json').read_text())
    if plan!={'kind':o.kind,'repos':list(selected)}:
        raise SystemExit('Dispatch plan does not match checkpoint.')
    allowed=({slug.casefold() for slug,sha in targets if not sha} if o.kind=='release'
             else {x.casefold() for x in selected})
    public=o.private/'public'
    before=json.loads((public/'catalog.json').read_text())
    candidate=json.loads((o.site/'catalog.json').read_text())
    merged,count=(targeted_release_patch if o.kind=='release' else merge_public)(before,candidate,allowed)
    old=json.loads((o.private/'state.json').read_text())
    staged=json.loads((o.incoming/'state.json').read_text())
    internal=verified_state(old,staged,allowed,merged,before,o.kind) if count else old
    acknowledgements={}
    if o.kind=='release' and (meta_targets := {slug.casefold():sha for slug,sha in targets if sha}):
        merged, internal, new_count, acknowledgements = targeted_metadata_patch(
            merged,candidate,internal,staged,meta_targets)
        count += new_count
        if new_count:
            merged['generatedAt']=candidate['generatedAt']
    if not count and not acknowledgements:
        print('No eligible catalog changes; live catalog left unchanged.')
        return
    (o.private/'state.json').write_text(json.dumps(internal,ensure_ascii=False,indent=2)+'\n')
    if count:
        (public/'catalog.json').write_text(json.dumps(merged,ensure_ascii=False,indent=2)+'\n')
    index=release_index(merged)
    allowed_keys={row[0].casefold() for row in index['priority']+index['regular']}
    index['metadataChecked']={repo:sha for repo,sha in (internal.get('metadataChecked') or {}).items()
                              if repo in allowed_keys and re.fullmatch('[a-f0-9]{40}',sha)}
    (public/'release-watch.json').write_text(json.dumps(index,ensure_ascii=True,separators=(',',':')))
    (o.private/'output').mkdir(exist_ok=True)
    if isinstance(internal.get('history'),list):
        (o.private/'output'/'runs.json').write_text(json.dumps(internal['history'],ensure_ascii=False,indent=2)+'\n')
    if count:
        print(f'Applied {count} verified changes; {len(before["apps"])} prior catalog entries retained.')
    else:
        print('No eligible catalog changes; live catalog left unchanged.')


if __name__=='__main__':
    main()
