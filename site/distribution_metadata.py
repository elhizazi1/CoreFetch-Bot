"""First-party-reviewed links, independent of untrusted catalog metadata."""
import json
import re
from pathlib import Path
from artwork import embedded_icon
from apk_signatures import verified_signers
from provider_scan import path_matches, TAG, NO_BUILD, PORTER, PORTER_PACKAGE, porter_rc_asset
from urllib.parse import unquote, urlsplit

PACKAGE=re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
# Source records are reviewed by package AND original project, not inferred from strings.
PLAY_LINKS={
    ("com.merxury.blocker","lihenggui/blocker"): ("com.merxury.blocker","نسخة Google Play"),
}
# No direct APK is manufactured for Play-only records. These publisher guides
# document both Shizuku and the separate DPM mode for App Ops.
PLAY_ONLY=(
    {
        "package":"rikka.appops", "name":"App Ops", "author":"Xingchen & Rikka",
        "shortDescription":"إدارة أذونات التطبيقات. يدعم وضع Shizuku، ويوثّق المطوّر أيضًا وضع إدارة الجهاز.",
        "storeCopy":{"shortDescription":"appOpsSummary"},
        "shizukuRole":"optional", "roleSource":"release_docs",
        "sourceType":"no_source_found", "distribution":"google_play",
        "apk":{}, "variants":[],
        "evidenceUrl":"https://appops.rikka.app/guide/working_mode/shizuku/",
    },
)
# Same-package builds from different publishers must never be joined by package.
# Only scanner-verified APK links are reused for forks, and only from their repo.
PROVIDER_SPECS=(
    ("RikkaApps/Shizuku","moe.shizuku.privileged.api","Shizuku","official",
     "الإصدار الرسمي من RikkaApps. الفروع ليست تحديثات رسمية له، حتى إذا تشاركت معرّف الحزمة."),
    ("HmnDev-Tech/shevery","com.hamondev.shevery","Shevery","fork",
     "له حزمة مستقلة. قد يتطلب توافق بعض التطبيقات القديمة إعدادًا إضافيًا؛ راجع توثيق المطوّر."),
    ("qianyumeng0228/ShizukuX","xyz.shizuku.extra.api","ShizukuX Standard","fork",
     "هذا إصدار Standard بحزمة مستقلة، وليس Drop-In. قد تحتاج بعض التطبيقات القديمة إلى مكوّن توافق."),
    ("cr1437/Shizako","com.churan.shizako","Shizako","fork",
     "يصرّح هذا الفرع بدعم تطبيقات Shizuku SDK. يختلف التوافق الفعلي بحسب التطبيق والجهاز."),
    ("rushiranpise/Shizuku-Next","moe.shizuku.privileged.api","Shizuku-Next","fork",
     "يستخدم معرّف الحزمة الرسمي بتوقيع مختلف. ليس تحديثًا رسميًا ولا يُثبَّت إلى جانبه بالحزمة نفسها."),
    ("roro2239/Stellar","roro.stellar.manager","Stellar","fork",
     "له حزمة مستقلة وطبقة توافق مع Shizuku، لكن ذلك لا يضمن عمل كل التطبيقات."),
    ("thejaustin/ShizukuPlus","af.shizuku.plus.api","Shizuku+ Standard","fork",
     "هذا إصدار Standard بحزمة مستقلة، وليس Drop-In. تحقّق من توافق التطبيق الذي تريد استخدامه."),
    ("d4rken-org/porter","eu.darken.porter","Porter","fork",
     "الإصدار الذي خضع للمراجعة مرشّح (RC). قد تحتاج التطبيقات التي تدعم Shizuku فقط إلى مكوّن توافق منفصل."),
    ("xeonleonreal/Xhizuku","xeonleon.xhizuku","Xhizuku","fork",
     "له حزمة مستقلة. تحقّق من توافق التطبيقات والجهاز مع الإصدار المستخدم."),
)
# References pinned to first-party release pages after inspecting the standard
# APK package IDs. Never fabricate direct downloads for rows outside the scanner.
REVIEWED_PROVIDER_TAGS={
    ("moe.shizuku.privileged.api","rikkaapps/shizuku"):"v13.6.0",
    ("moe.shizuku.privileged.api","rushiranpise/shizuku-next"):"v14.0.42-next",
    ("roro.stellar.manager","roro2239/stellar"):"v1.1(101000)",
    ("af.shizuku.plus.api","thejaustin/shizukuplus"):"v13.6.0.r2551",
    ("eu.darken.porter","d4rken-org/porter"):"v0.8.2-rc0",
    ("xeonleon.xhizuku","xeonleonreal/xhizuku"):"v4.0.0",
}
def identity(row):
    return (str(row.get("package") or ""),str(row.get("repository") or "").casefold())

def play_link(package,label):
    if not isinstance(package,str) or not PACKAGE.fullmatch(package):
        raise ValueError("Invalid reviewed Android package")
    return {"package":package,"label":label,
            "url":"https://play.google.com/store/apps/details?id="+package}

def add_google_play(public, reserved=()):
    occupied={a["package"] for a in public}
    for app in public:
        if info:=PLAY_LINKS.get(identity(app)):
            app["googlePlay"]=play_link(*info)
    for row in PLAY_ONLY:
        if row["package"] not in occupied and row["package"] not in reserved:
            public.append({**row,"googlePlay":play_link(row["package"],"فتح في Google Play")})
            occupied.add(row["package"])

def provider_apk(asset,repo,package):
    if not isinstance(asset,dict):
        return {}
    u=asset.get("download","")
    if not isinstance(u,str) or not u.casefold().startswith(("https://github.com/"+repo+"/releases/download/").casefold()):
        return {}
    filename=unquote(urlsplit(u).path.rsplit("/",1)[-1])
    if not re.fullmatch(r"[A-Za-z0-9_.+()\-]+\.apk",filename,re.I) or re.search(r"debug|drop[-_.]?in|compat[-_.]?hub|unsigned",filename,re.I):
        return {}
    if package=="xyz.shizuku.extra.api" and not re.fullmatch(r"ShizukuX-v[A-Za-z0-9_.-]+\.apk",filename,re.I):
        return {}
    return dict(asset)

def provider_metadata():
    try:
        with Path(__file__).with_name("provider_metadata.json").open(encoding="utf-8") as f:
            rows=json.load(f)
    except (OSError,ValueError):
        return {}
    return {identity(r):r for r in rows if isinstance(r,dict)} if isinstance(rows,list) else {}


def apply_provider_metadata(row,meta):
    if not meta:return
    for k,limit in (("shortDescription",180),("longDescription",1200),("license",50)):
        val=meta.get(k)
        if isinstance(val,str) and val.strip() and not row.get(k):
            row[k]=val[:limit]
            if k in ("shortDescription","longDescription") and meta.get("copyId"):
                row.setdefault("storeCopy",{})[k]="provider."+meta["copyId"]+(".short" if k=="shortDescription" else ".long")
    publisher=meta.get("publisher")
    if isinstance(publisher,str) and publisher.casefold()==row["repository"].split("/")[0].casefold():
        row["providerPublisher"]=publisher
    if not row.get("icon") and not row.get("embeddedIcon"):
        if icon:=embedded_icon(meta.get("embeddedIcon")):
            row["embeddedIcon"]=icon
    if meta.get("releaseTag")!=row.get("releaseTag"):
        return
    for k in ("versionName","versionCode"):
        if isinstance(meta.get(k),str) and 0<len(meta[k])<=100 and not row.get(k):
            row[k]=meta[k]
    day=meta.get("publishedAt")
    if isinstance(day,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",day) and not row.get("publishedAt"):
        row["publishedAt"]=day
    size=meta.get("assetSize")
    if type(size) is int and 0<size<=350*1024**2:
        row["providerReleaseSize"]=size
    if meta.get("channel") in ("stable","rc"):
        row["providerChannel"]=meta["channel"]


def verified_provider_record(a,repo,package):
    if not isinstance(a,dict) or identity(a)!=(package,repo.casefold()):return {}
    tag=a.get("releaseTag")
    if not isinstance(tag,str) or not TAG.fullmatch(tag):return {}
    if not path_matches(a.get("releaseUrl"),repo,"releases/tag/"+tag):return {}
    asset=provider_apk(a.get("apk"),repo,package)
    name=asset.get("name")
    rc=(package==PORTER_PACKAGE and porter_rc_asset(repo,tag,name) and a.get('providerChannel')=='rc')
    if not isinstance(name,str) or (not rc and (NO_BUILD.search(tag) or NO_BUILD.search(name))) or not path_matches(asset.get("download"),repo,"releases/download/"+tag+"/"+name):
        return {}
    certs=verified_signers(asset)
    if not certs or type(asset.get("size")) is not int or not (0<asset["size"]<=24*1024**2):return {}
    clean={k:a[k] for k in ("releaseTag","releaseUrl","versionName","versionCode","publishedAt")
           if isinstance(a.get(k),str) and len(a[k])<=300}
    if icon:=embedded_icon(a.get("embeddedIcon")):clean["embeddedIcon"]=icon
    if rc:clean["providerChannel"]="rc"
    clean["apk"]={k:asset[k] for k in ("download","name","size")}
    clean["apk"].update(signatureStatus="verified",signerSha256Set=list(certs))
    return clean


def providers_for(public,provider_rows=(),download_holds=()):
    rows={identity(a):a for a in public}
    reviewed=provider_metadata()
    refreshed={identity(a):a for a in provider_rows if isinstance(a,dict)}
    held={identity(a) for a in download_holds if isinstance(a,dict)}
    out=[]
    for repo,package,name,kind,note in PROVIDER_SPECS:
        key=(package,repo.casefold())
        app=rows.get(key)
        reviewed_tag=REVIEWED_PROVIDER_TAGS.get(key)
        scanned=verified_provider_record(refreshed.get(key),repo,package) if key not in held else {}
        if app is None and kind!="official" and not reviewed_tag and not scanned:
            continue
        row={k:app[k] for k in ("version","versionName","versionCode","releaseTag","shortDescription",
             "longDescription","icon","embeddedIcon","banner","screenshots","license","sourceType","publishedAt") if app and k in app}
        apk=provider_apk(app.get("apk"),repo,package) if app and key not in held else {}
        if key==(PORTER_PACKAGE,PORTER.casefold()) and (
                not verified_signers(apk) or NO_BUILD.search(str((app or {}).get("releaseTag") or ''))
                or NO_BUILD.search(str(apk.get("name") or ''))):
            apk={}
        release=app.get("releaseUrl") if apk else None
        if not isinstance(release,str) or not release.casefold().startswith(
                ("https://github.com/"+repo+"/releases/tag/").casefold()):
            release="https://github.com/"+repo+"/releases/"+("tag/"+reviewed_tag if reviewed_tag else "latest")
            if reviewed_tag:row["releaseTag"]=reviewed_tag
        row.update(name=name,repository=repo,package=package,providerKind=kind,
                   providerNote=note,apk=apk,variants=[],releaseUrl=release)
        if kind=="official":
            row.setdefault("sourceType","open_source")
            row.setdefault("license","Apache-2.0")
        if key in held and kind!="official" and app and app.get("apk"):
            row["downloadReview"]=True
        if scanned:
            row.update(scanned)
        meta=reviewed.get(key,{})
        if meta.get("copyId"):
            row.setdefault("storeCopy",{})["providerNote"]="provider."+meta["copyId"]+".note"
        apply_provider_metadata(row,meta)
        out.append(row)
    return out
