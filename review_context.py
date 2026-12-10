"""Gather and label published context without treating it as scan evidence."""
import json
import re

DISCOVERY_TOPICS={'shizuku','shizucorefetch','shizuku-android'}
MENTION=re.compile(r'(?i)\bshizuku\b|شيزوكو')
GROUP_REV=3
_MATCHED_ALIAS=('package_name','packageName','applicationId')
_FIELDS=('shizuku_usage','shizukuUsage','how_shizuku_is_used')


def topics(values):
    if not isinstance(values,list):
        return []
    return sorted({v for v in values if isinstance(v,str) and v in DISCOVERY_TOPICS})


def clean(value,limit=280):
    if not isinstance(value,str):
        return ''
    value=re.sub(r'<[^>]+>|\x00','',value[:3000])
    value=re.sub(r'\[([^\]]+)\]\(https?://[^)]*\)',r'\1',value)
    return ' '.join(value.replace('**','').split())[:limit]


def matching_notes(raw,packages):
    """An explicit usage field is a developer statement only for the exact APK ID."""
    try:
        docs=json.loads(raw or '{}')
    except (ValueError,RecursionError):
        return {}
    notes={}
    for item in docs if isinstance(docs,list) else [docs]:
        if not isinstance(item,dict):
            continue
        matches=[item[k] for k in _MATCHED_ALIAS if k in item]
        if not matches or not isinstance(matches[0],str) or matches[0] not in packages or not all(p==matches[0] for p in matches):
            continue
        key=matches[0]
        values={clean(item.get(k)) for k in _FIELDS if clean(item.get(k))}
        text=next(iter(values)) if len(values)==1 else ''
        closed=item.get('open_source') is False
        if key not in notes:
            notes[key]={'developer':text,'publisherClosed':closed,
                        'name':clean(item.get('app_name') or item.get('name') or item.get('title'),100),
                        'icon':item.get('icon_url') or item.get('icon'),
                        'banner':item.get('banner_url') or item.get('banner'),
                        'shortDescription':clean(item.get('short_description') or item.get('summary'))}
        else:
            prior=notes[key]
            if prior['developer']!=text:
                prior['developer']=''
            prior['publisherClosed']=prior['publisherClosed'] and closed
            for field in ('name','icon','banner','shortDescription'):
                prior[field]=None
    return notes


def description(value):
    text=clean(value)
    return text if MENTION.search(text) else ''


def readme_excerpt(raw):
    if not isinstance(raw,str):
        return ''
    body=re.sub(r'<!--.*?-->|(?ms:^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*)','',raw[:120000],flags=re.S)
    candidates=[]
    for line in body.splitlines()[:700]:
        stripped=line.strip()
        if not MENTION.search(stripped):
            continue
        if stripped.startswith('|'):
            cells=[c.strip() for c in stripped.strip('|').split('|')]
            if len(cells)<2:
                continue
            detail=next((c for c in cells[1:] if MENTION.search(c)),'')
            stripped=f'{clean(cells[0],80)}: {detail}' if detail else ''
        elif stripped.startswith(('#','>','[','!','<')):
            continue
        cleaned=description(stripped.lstrip('-* '))
        if (len(cleaned)>=36 and re.search(
            r'(?i)\b(?:use[sd]?|using|through|via|allows?|enable[sd]?|supports?|optional|requires?|provides?)\b|كيستعمل|يستخدم|اختياري',
            cleaned)):
            candidates.append(cleaned)
    return ' '.join(candidates[0].split()[:24]) if candidates else ''


def cache_key(row):
    repo=row['repo']
    refs=sorted({e['releaseTag'] for e in eligible_entries(row) if isinstance(e.get('releaseTag'),str)})
    return [GROUP_REV,repo['name'],repo['branch'],repo.get('pushed'),refs,row.get('sourceSha')]


def eligible_entries(row):
    return [e for e in row.get('reviews',[])
            if isinstance(e.get('package'),str) and
            ((e.get('evidence',{}).get('dexCalls') and e['evidence'].get('dexComplete') is True)
             or e.get('evidence',{}).get('sourceBinding')=='matched_release_application_id_fallback')]
