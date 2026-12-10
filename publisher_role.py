"""Read explicit publisher role declarations; never establish usage from metadata."""
import json
import re
from usage_scope import CORE_NOT_NEEDED, publisher_scope

ROLES = frozenset({'mandatory', 'optional', 'secondary'})
_PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+')
# Deliberately narrow legacy format: a positive statement in a dedicated bullet,
# plus an explicit false mandatory flag. Arbitrary README prose is not evidence.
_OPTIONAL_BULLET = re.compile(
    r'(?im)^[ \t]*[-*][ \t]+Optional integrations:[ \t]+Shizuku'
    r'(?:[ \t]+and[ \t]+(?:Dhizuku|Root|ADB))?[ \t]+'
    r'(?:can provide|provide|enable|add)[ \t]+(?:additional|extra)[ \t]+(?:capabilities|features)\b')


def legacy_optional_text(doc):
    if doc.get('requires_shizuku') is not False:
        return ''
    for field in ('detailed_description', 'long_description', 'full_description'):
        notes=doc.get(field)
        if not isinstance(notes,str):
            continue
        notes=re.sub(r'<!--.*?-->|(?ms:^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*)','',notes[:24000],flags=re.S)
        notes=notes.replace('**','').replace('__','')
        if _OPTIONAL_BULLET.search(notes):
            return notes
    return ''


def declared_profiles(raw):
    if not raw:
        return {}
    try:
        data=json.loads(raw)
    except (json.JSONDecodeError,RecursionError):
        return {}
    entries=data if isinstance(data,list) else [data]
    outcomes={}
    for doc in entries:
        if not isinstance(doc,dict):
            continue
        packages=[doc[k] for k in ('package_name','packageName','applicationId') if k in doc]
        if not packages or not all(isinstance(v,str) and v==packages[0] for v in packages) or not _PACKAGE.fullmatch(packages[0]):
            continue
        labels=[doc[k] for k in ('shizuku_role','shizukuRole') if k in doc]
        role=None
        profile=publisher_scope(doc.get('shizuku_usage_profile'))
        if labels:
            if all(isinstance(v,str) and v==labels[0] and v in ROLES for v in labels):
                role=labels[0]
        elif 'shizuku_usage_profile' not in doc and (notes:=legacy_optional_text(doc)):
            role='optional'
            if CORE_NOT_NEEDED.search(notes):
                role='secondary'
                profile={'role':role,'scope':'additional_feature','feature':'','alternatives':[]}
        if 'shizuku_usage_profile' in doc:
            if not profile or (labels and role!=profile['role']):
                role=None
            else:
                role=profile['role']
        flag=doc.get('requires_shizuku')
        if (flag is True and role in {'optional','secondary'}) or (flag is False and role=='mandatory'):
            role=None
        outcome=json.dumps(profile or {'role':role},sort_keys=True) if role else None
        outcomes.setdefault(packages[0], set()).add(outcome)
    return {pkg:json.loads(next(iter(v))) for pkg,v in outcomes.items() if len(v)==1 and None not in v}


def declared_roles(raw):
    return {pkg:profile['role'] for pkg,profile in declared_profiles(raw).items()}


def proven_usage(evidence):
    return bool((evidence.get('dexComplete') is True and evidence.get('dexCalls'))
                or (evidence.get('sourceCalls') and
                    (evidence.get('sourceManifest') or evidence.get('apkManifest'))))
