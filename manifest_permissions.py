"""Public, bounded declaration records for a single APK. Missing is not empty."""
import re

NS = '{http://schemas.android.com/apk/res/android}'
NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:[.][A-Za-z0-9_]+){1,24}\Z')
MAX = 256


def sanitize(value):
    if not isinstance(value, list) or len(value) > MAX:
        return None
    result = set()
    for item in value:
        if not isinstance(item, dict):
            return None
        name = item.get('name')
        lo, hi = item.get('minSdk', 0), item.get('maxSdk', 0)
        if not isinstance(name, str) or len(name) > 255 or not NAME.fullmatch(name):
            return None
        if type(lo) is not int or lo not in (0, 23) or type(hi) is not int or not 0 <= hi <= 65535:
            return None
        result.add((name, lo, hi))
    return [dict(name=name, **({'minSdk': lo} if lo else {}), **({'maxSdk': hi} if hi else {}))
            for name, lo, hi in sorted(result)]


def from_manifest(root):
    result = []
    for child in root:
        if child.tag not in ('uses-permission', 'uses-permission-sdk-23', 'uses-permission-sdk-m'):
            continue
        cap = child.get(NS + 'maxSdkVersion')
        try:
            cap = int(cap, 16 if cap.lower().startswith('0x') else 10) if cap else 0
        except ValueError:
            return None
        result.append({'name': child.get(NS + 'name'), 'minSdk': 23 if child.tag != 'uses-permission' else 0, 'maxSdk': cap})
    return sanitize(result)


def copy_permissions(target, source):
    value = sanitize(source.get('manifestPermissions'))
    if value is not None:
        target['manifestPermissions'] = value


def sdk_levels(data):
    """Only explicit, bounded platform API levels; no inferred or preview values."""
    out = {k: data[k] for k in ('minSdkVersion', 'targetSdkVersion')
           if type(data.get(k)) is int and 1 <= data[k] <= 65535}
    if out.get('minSdkVersion', 0) > out.get('targetSdkVersion', 65535):
        return {}
    return out


def sdk_from_manifest(root):
    nodes = root.findall('uses-sdk')
    if len(nodes) != 1:
        return {}
    attrs = {}
    for key in ('minSdkVersion', 'targetSdkVersion'):
        value = nodes[0].get(NS + key, '')
        if re.fullmatch(r'(?:[0-9]{1,5}|0[xX][0-9a-fA-F]{1,8})', value):
            attrs[key] = int(value, 16 if value.lower().startswith('0x') else 10)
    return sdk_levels(attrs)


def copy_manifest_fields(target, source):
    copy_permissions(target, source)
    target.update(sdk_levels(source))
