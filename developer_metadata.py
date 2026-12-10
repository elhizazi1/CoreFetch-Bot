"""Publish only explicitly declared developer contact fields from a matched manifest."""
import re
from urllib.parse import urlsplit

SOCIALS = {
    'facebook': ('facebook.com', 'facebook.com/'),
    'instagram': ('instagram.com', 'instagram.com/'),
    'x': ('x.com', 'x.com/'),
    'twitter': ('twitter.com', 'twitter.com/'),
    'youtube': ('youtube.com', 'youtube.com/@'),
    'github': ('github.com', 'github.com/'),
    'telegram': ('t.me', 't.me/'),
}
EMAIL = re.compile(r"[A-Za-z0-9._+\-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")

def https_url(value):
    if not isinstance(value,str) or len(value)>1024 or any(c.isspace() or ord(c)<32 or c=='\\' for c in value):
        return ''
    try:
        url=urlsplit(value)
        if url.scheme=='https' and url.hostname and url.port in (None,443) and url.username is None and url.password is None:
            return value
    except ValueError:
        pass
    return ''

def developer_profile(data):
    if not isinstance(data,dict):return {}
    out={}
    name=data.get('name')
    if isinstance(name,str) and name.strip():
        out['name']=' '.join(name.split())[:100]
    for key in ('banner_url','account_url','website','portfolio','donate_url'):
        if value:=https_url(data.get(key)):
            out[key]=value
    email=data.get('email')
    if isinstance(email,str) and len(email)<=254 and EMAIL.fullmatch(email):
        out['email']=email
    socials={}
    declared=data.get('socials')
    if isinstance(declared,dict):
        for key,(host,prefix) in SOCIALS.items():
            value=declared.get(key)
            if isinstance(value,str) and re.fullmatch(r'@?[A-Za-z0-9_.-]{1,60}',value) and value.lstrip('@') not in ('.','..'):
                value='https://'+prefix+value.lstrip('@')
            value=https_url(value)
            domains={host,'www.'+host}
            if key=='facebook':domains.update(('fb.com','www.fb.com','m.facebook.com'))
            if key in ('x','twitter'):domains.update(('x.com','www.x.com','twitter.com','www.twitter.com'))
            if value and urlsplit(value).hostname in domains:
                socials[key]=value
    if socials:out['socials']=socials
    return out
