"""Keep app-wide dependency separate from the engine used by a specific feature."""
import re

ENGINES={'root','adb','dhizuku','accessibility','standard'}
CORE_NOT_NEEDED=re.compile(r'(?i)\bdoes not require Shizuku for (?:its |the )?(?:basic|core|main)\s+\w+')


def text(value,limit=100):
    if not isinstance(value,str):
        return ''
    return ' '.join(re.sub(r'<[^>]+>|[\x00-\x1f]',' ',value[:500]).replace('**','').split())[:limit]


def publisher_scope(data):
    if not isinstance(data,dict):
        return {}
    scope=data.get('scope')
    feature=text(data.get('feature'))
    raw=data.get('same_feature_alternatives',[])
    if scope not in ('core','additional_feature') or not feature or not isinstance(raw,list):
        return {}
    if not all(isinstance(x,str) and x.strip().lower() in ENGINES for x in raw):
        return {}
    usable=sorted({x.strip().lower() for x in raw})
    if scope=='core':
        required=data.get('required')
        if not (required is True and not usable or required is False and usable):
            return {}
        role='mandatory' if required else 'optional'
    else:
        if data.get('core_works_without_shizuku') is not True:
            return {}
        role='secondary'
    return {'role':role,'scope':scope,'feature':feature,'alternatives':usable}


def addon_feature(readme):
    """Recognize an Android-only use in one documented disabled-by-default add-on."""
    if not isinstance(readme,str):
        return ''
    raw=re.sub(r'<!--.*?-->|(?ms:^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*)','',readme[:120000],flags=re.S)
    m=re.search(r'(?im)^##[ \t]+Add[- ]ons[ \t]*$',raw)
    if not m:
        return ''
    next_heading=re.search(r'(?m)^#{1,2}[ \t]',raw[m.end():])
    end=m.end()+next_heading.start() if next_heading else len(raw)
    block=raw[m.end():end]
    if not re.search(r'(?i)\b(?:each add-on is off until you turn it on|add-ons are (?:off|disabled) by default)\b',block):
        return ''
    if re.search(r'(?i)\bShizuku\b',raw[:m.start()]+raw[end:]):
        return ''
    android=None
    results=[]
    for line in block.splitlines():
        if not line.strip().startswith('|'):
            if re.search(r'(?i)\bShizuku\b',line):
                return ''
            android=None
            continue
        cells=[text(c.strip()) for c in line.strip().strip('|').split('|')]
        if cells and cells[0].lower()=='add-on':
            android=next((i for i,c in enumerate(cells) if c.lower()=='android'),None)
        elif re.search(r'(?i)\bShizuku\b',line):
            if (android is None or android>=len(cells) or not cells[0]
                    or not re.match(r'(?i)^(?:through (?:the )?|via |uses |requires )\[?Shizuku\b',cells[android])
                    or re.search(r'(?i)\bShizuku\b',' '.join(c for i,c in enumerate(cells) if i!=android))):
                return ''
            results.append(cells[0])
    return results[0] if len(results)==1 else ''
