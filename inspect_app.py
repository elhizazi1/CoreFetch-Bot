"""Static-only inspection. Run as a bounded subprocess with no GitHub token."""
from apk_artwork import icon_from_apk, standalone_icon
from artwork import ARTWORK_REV
from manifest_permissions import from_manifest, copy_manifest_fields, sdk_from_manifest
import json
import re
import sys
import zipfile
import resource
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

PKG = re.compile(r'[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+\Z')
NS = '{http://schemas.android.com/apk/res/android}'
PERM = 'moe.shizuku.manager.permission.API_V23'
PROVIDER = 'rikka.shizuku.ShizukuProvider'
CALL = re.compile(r'L(?:rikka/shizuku|moe/shizuku/api)/[^;]+;\s*->\s*(requestPermission|newProcess|bindUserService|transactRemote)\(')
SOURCE_CALL = re.compile(r'\b(?:Shizuku\s*\.\s*(?:requestPermission|newProcess|bindUserService)|ShizukuBinderWrapper)\s*\(')
ALT = {
    'root': r'\b(?:Shell\s*\.\s*(?:cmd|su)|RootShell\s*\.\s*getShell|RootService\s*\.\s*bind)\s*\(',
    'dhizuku': r'\bDhizuku\s*\.\s*(?:requestPermission|binderWrapper)\s*\(',
    'adb': r'\b(?:AbsAdbConnectionManager|AdbConnection)\s*\.\s*(?:connect|open)\s*\(',
}
SKIP = {'test','tests','androidtest','sample','samples','demo','example','examples','build','debug','benchmark','testfixtures','desktopmain','jvmmain','webmain','wasmjsmain','jsmain','iosmain','adbmain'}
CAP = 48 * 1024**2

def android_signals(xml):
    providers = [e for e in xml.iter('provider') if e.get(NS+'name') == PROVIDER and e.get(NS+'enabled') != 'false']
    perms = [e for tag in ('uses-permission','uses-permission-sdk-23') for e in xml.findall(tag) if e.get(NS+'name') == PERM]
    return (['ShizukuProvider'] if providers else []) + (['Shizuku legacy permission'] if perms else [])

# This is only a tentative match: the build can override the property.
# Require the released APK to independently report this exact application ID.
FALLBACK_APP_ID = re.compile(
    r"""(?m)^\s*applicationId\s*=\s*[A-Za-z_]\w*\.getProperty\s*\(\s*["']app\.applicationId["']\s*\)\s*\?:\s*["']([A-Za-z0-9_.]+)["']\s*;?\s*$"""
)


def source(path):
    result = {'modules': {}, 'metadata_paths': [], 'icon_paths': []}
    modules = result['modules']
    with zipfile.ZipFile(path) as z:
        total = 0
        for item in z.infolist():
            p = PurePosixPath(item.filename)
            if len(p.parts) < 2 or item.is_dir():
                continue
            rel = PurePosixPath(*p.parts[1:])
            if rel.is_absolute() or '..' in rel.parts or set(x.lower() for x in rel.parts[:-1]) & SKIP:
                continue
            if ('fastlane/metadata/android/' in str(rel) or str(rel).startswith('metadata/')) and len(result['metadata_paths']) < 1000:
                result['metadata_paths'].append(str(rel))
            if rel.suffix.lower() in {'.png','.webp','.jpg','.jpeg','.svg'}:
                if re.search(r'(launcher|icon|logo|banner|featureGraphic)', rel.stem, re.I):
                    if len(result['icon_paths']) < 250:
                        result['icon_paths'].append(str(rel))
                continue
            if rel.name not in {'build.gradle','build.gradle.kts','AndroidManifest.xml'} and rel.suffix not in {'.kt','.java'}:
                continue
            if item.file_size > 1_000_000 or total + item.file_size > CAP:
                result['truncated'] = True
                continue
            total += item.file_size
            raw = z.read(item).decode('utf-8','replace')
            if rel.name.startswith('build.gradle'):
                prefix = str(rel.parent)
            elif 'src' in rel.parts:
                prefix = str(PurePosixPath(*rel.parts[:rel.parts.index('src')]))
            else:
                prefix = str(rel.parent)
            mod = modules.setdefault(prefix, {'ids': [], 'code': [], 'manifest': [], 'calls': [], 'alts': {}})
            if rel.name.startswith('build.gradle'):
                clean = re.sub(r'/\*[\s\S]*?\*/|(?m:^[ \t]*//[^\n]*)', '', raw)
                ids = re.findall(r"""\bapplicationId\s*(?:=\s*)?["']([\w.]+)["']""",clean)
                mod['ids'] = sorted(set(mod['ids']+ [v for v in ids if PKG.fullmatch(v)]))
                mod['fallbackIds'] = sorted({v for v in FALLBACK_APP_ID.findall(clean) if PKG.fullmatch(v)})
                mod['deps'] = re.findall(r'''(?i)\b(?:implementation|api|runtimeOnly)\s*\(\s*project\s*\(\s*["'](:[\w:-]+)["']''',raw)[:60]
            elif rel.name == 'AndroidManifest.xml':
                try:
                    mod['manifest'] += android_signals(ET.fromstring(raw))
                    mod['android'] = True
                except ET.ParseError:
                    pass
            else:
                if len(mod['code']) < 4:
                    mod['code'].append(str(rel))
                # Remove block comments and full-line comments before checking code.
                clean = re.sub(r'/\*[\s\S]*?\*/|(?m:^\s*//[^\n]*)','',raw)
                if SOURCE_CALL.search(clean) and re.search(r'(?:import\s+(?:rikka\.shizuku|moe\.shizuku)|rikka\.shizuku\.)',clean):
                    if len(mod['calls']) < 12:
                        mod['calls'].append(str(rel))
                for name, pattern in ALT.items():
                    if re.search(pattern,clean) and len(mod['alts'].get(name,[])) < 8:
                        mod['alts'].setdefault(name,[]).append(str(rel))
    return result

# Match a release's code structure without relying on obfuscatable method names.
DEX_EVIDENCE_REV = 1
_SHIZUKU_DESCRIPTOR = '"moe.shizuku.server.IShizukuService"'
_METHOD_REF = re.compile(r"L[^;\s]+;->[^(\s]+\(.*")
_PERMISSION_TEXT = re.compile(r"\bshizuku\b.*\b(?:permission|authorization|access)\b", re.I)


def obfuscated_shizuku_calls(proxies, callers):
    return sorted({where for owner, where, targets in callers
                   if any(target in proxies and not target.startswith(owner+"->")
                          for target in targets)})[:12]


def apk(path):
    from androguard.core.apk import APK
    from androguard.core.dex import DEX
    from loguru import logger
    logger.disable('androguard')
    with zipfile.ZipFile(path) as z:
        if len(z.infolist()) > 30000 or sum(x.file_size for x in z.infolist()) > 700 * 1024**2:
            return {'error':'APK expanded size exceeds safety limit'}
    app = APK(path, skip_analysis=False)
    root = app.get_android_manifest_xml()
    if root is None or not PKG.fullmatch(app.get_package() or ''):
        return {'error':'Unable to read APK manifest / application ID'}
    info = {
        'package':app.get_package(), 'versionCode':app.get_androidversion_code(),
        'versionName':app.get_androidversion_name(),
        'debuggable':any(e.get(NS+'debuggable','').lower() in {'true','1','0xffffffff'} for e in root.findall('application')),
        'split':bool(root.get('split')), 'testOnly':any(e.get(NS+'testOnly','').lower() in {'true','1','0xffffffff'} for e in root.findall('application')),
        'manifest':android_signals(root), 'calls':[], 'alts':{}, 'dexComplete':True,
    }
    copy_manifest_fields(info, {'manifestPermissions': from_manifest(root), **sdk_from_manifest(root)})
    if info['debuggable'] or info['split'] or info['testOnly']:
        return info
    # Binder client stubs can be bundled but unused. Require a call from a
    # distinct code path with Android context and independent permission UI text.
    proxy_methods=set()
    sdk_callers=[]
    try_obfuscated='ShizukuProvider' in info['manifest']
    for payload in app.get_all_dex():
        if len(payload)>CAP:
            info['dexComplete']=False
            continue
        try:
            for cls in DEX(payload).get_classes():
                owner=cls.get_name()
                if owner.startswith(('Lrikka/shizuku/','Lmoe/shizuku/api/','Landroidx/','Lkotlin/','Lcom/topjohnwu/superuser/','Lrikka/dhizuku/')):
                    continue
                for method in cls.get_methods():
                    if not method.get_code():
                        continue
                    where=owner+'->'+method.get_name()
                    descriptor=method.get_descriptor()
                    contextual='Landroid/content/Context;' in descriptor or 'Landroid/app/Activity;' in descriptor
                    identify=try_obfuscated and not info['calls']
                    token=parcel=binder=permission=False
                    invoked=[]
                    for ins in method.get_instructions():
                        name=ins.get_name()
                        if identify and name in ('const-string','const-string/jumbo'):
                            literal=ins.get_output().split(', ',1)[-1]
                            token=token or literal==_SHIZUKU_DESCRIPTOR
                            if contextual:
                                permission=permission or bool(_PERMISSION_TEXT.search(literal))
                        if not name.startswith('invoke-'):
                            continue
                        output=ins.get_output()
                        if identify:
                            parcel=parcel or 'Landroid/os/Parcel;->writeInterfaceToken(' in output
                            binder=binder or 'Landroid/os/IBinder;->transact(' in output
                            if contextual and len(invoked)<160 and (target:=_METHOD_REF.search(output)):
                                invoked.append(''.join(target[0].split()))
                        if (CALL.search(output) or re.search(r'Lrikka/shizuku/ShizukuBinderWrapper;\s*->\s*<init>\(',output)) and where not in info['calls'] and len(info['calls'])<12:
                            info['calls'].append(where)
                        targets={
                            'root':r'Lcom/topjohnwu/superuser/(?:Shell|ipc/RootService);\s*->\s*(?:cmd|su|bind)\(',
                            'dhizuku':r'L[^;]*/[Dd]hizuku;\s*->\s*(?:requestPermission|binderWrapper)\(',
                            'adb':r'L[^;]*/(?:AdbConnection|AbsAdbConnectionManager);\s*->\s*(?:connect|open)\(',
                        }
                        for key,pattern in targets.items():
                            if key not in info['alts'] and re.search(pattern,output):
                                info['alts'][key]=[where]
                    if identify and token and parcel and binder and len(proxy_methods)<256:
                        proxy_methods.add(''.join((where+descriptor).split()))
                    if identify and contextual and permission and invoked and len(sdk_callers)<512:
                        sdk_callers.append((owner,where,invoked))
        except Exception:
            info['dexComplete']=False
    if try_obfuscated and info['dexComplete'] and not info['calls']:
        info['obfuscatedCalls']=obfuscated_shizuku_calls(proxy_methods,sdk_callers)
    info['dexEvidenceRev']=DEX_EVIDENCE_REV
    # Artwork is optional. Its parser must never affect catalog eligibility.
    try:
        info['embeddedIcon']=icon_from_apk(path,app)
    except Exception:
        info['embeddedIcon']=None
    info['artworkRev']=ARTWORK_REV
    return info

def provider(path, permissions_only=False):
    # Read a manifest and launcher artwork only, without running any code.
    from androguard.core.apk import APK
    from loguru import logger
    logger.disable('androguard')
    with zipfile.ZipFile(path) as z:
        if len(z.infolist())>30000 or sum(x.file_size for x in z.infolist())>700*1024**2:
            return {'error':'APK expanded size exceeds safety limit'}
    app=APK(path,skip_analysis=False)
    root=app.get_android_manifest_xml()
    package=app.get_package() or ''
    if root is None or not PKG.fullmatch(package):
        return {'error':'Unable to read provider manifest'}
    info={'package':package,'versionName':app.get_androidversion_name(),'versionCode':app.get_androidversion_code(),
          'split':bool(root.get('split'))}
    for flag in ('debuggable','testOnly'):
        info[flag]=any(e.get(NS+flag,'').lower() in {'true','1','0xffffffff'} for e in root.findall('application'))
    copy_manifest_fields(info, {'manifestPermissions': from_manifest(root), **sdk_from_manifest(root)})
    if permissions_only:
        return info
    try:info['embeddedIcon']=icon_from_apk(path,app)
    except Exception:info['embeddedIcon']=None
    return info


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS,(1800*1024**2,1800*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU,(105,110))
    try:
        print(json.dumps({'apk':apk,'source':source,'icon':standalone_icon,'provider':provider,'permissions':lambda p:provider(p, permissions_only=True)}[sys.argv[1]](sys.argv[2])))
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__ + ': ' + str(exc)[:200]}))
