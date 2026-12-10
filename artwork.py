"""Shared public icon checks. Only the APK inspector creates embedded artwork."""
import base64
import binascii
import re
from urllib.parse import urlsplit

BADGE_HOSTS = {'img.shields.io','shields.io','badgen.net','badge.fury.io','img.badgesize.io','flat.badgen.net'}
MAX_ICON_BYTES = 12_288
ARTWORK_REV = 3
_DATA_PREFIX = 'data:image/webp;base64,'


def web_art(value):
    if not isinstance(value,str) or not value or len(value)>2048 or any(c.isspace() for c in value):
        return None
    try:
        p=urlsplit(value)
        if p.scheme!='https' or not p.hostname or p.username is not None or p.password is not None:
            return None
        host=p.hostname.lower().rstrip('.')
        if host in BADGE_HOSTS or host.endswith(('.shields.io','.badgen.net','.badge.fury.io')):
            return None
        if re.search(r'(?:^|/)badge(?:[./_-]|$)',p.path,re.I):
            return None
        return value
    except ValueError:
        return None


def embedded_icon(value):
    if not isinstance(value,str) or len(value)>len(_DATA_PREFIX)+4*((MAX_ICON_BYTES+2)//3) or not value.startswith(_DATA_PREFIX):
        return None
    try:
        raw=base64.b64decode(value[len(_DATA_PREFIX):],validate=True)
    except (ValueError,binascii.Error):
        return None
    if (20<=len(raw)<=MAX_ICON_BYTES and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP'
            and int.from_bytes(raw[4:8],'little')+8==len(raw)
            and raw[12:16] in (b'VP8 ',b'VP8L',b'VP8X')):
        return value
    return None
