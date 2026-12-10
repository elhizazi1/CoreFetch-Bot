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
from fast_release import merge_release, target_repositories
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
    selected=target_repositories(o.repos) if o.kind=='release' else names(o.repos)
    plan=json.loads((o.incoming/'plan.json').read_text())
    if plan!={'kind':o.kind,'repos':list(selected)}:
        raise SystemExit('Dispatch plan does not match checkpoint.')
    allowed={x.casefold() for x in selected}
    public=o.private/'public'
    before=json.loads((public/'catalog.json').read_text())
    candidate=json.loads((o.site/'catalog.json').read_text())
    merged,count=(targeted_release_patch if o.kind=='release' else merge_public)(before,candidate,allowed)
    if not count:
        print('No eligible catalog changes; live catalog left unchanged.')
        return
    old=json.loads((o.private/'state.json').read_text())
    staged=json.loads((o.incoming/'state.json').read_text())
    internal=verified_state(old,staged,allowed,merged,before,o.kind)
    # Write the intended data only, never deployment code. The workflow then does a non-force fast-forward push.
    (o.private/'state.json').write_text(json.dumps(internal,ensure_ascii=False,indent=2)+'\n')
    (public/'catalog.json').write_text(json.dumps(merged,ensure_ascii=False,indent=2)+'\n')
    (public/'release-watch.json').write_text(json.dumps(release_index(merged),ensure_ascii=True,separators=(',',':')))
    (o.private/'output').mkdir(exist_ok=True)
    if isinstance(internal.get('history'),list):
        (o.private/'output'/'runs.json').write_text(json.dumps(internal['history'],ensure_ascii=False,indent=2)+'\n')
    print(f'Applied {count} verified changes; {len(before["apps"])} prior catalog entries retained.')


if __name__=='__main__':
    main()
