"""Create only the public CoreFetch site files; the bot's state stays private."""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from catalog_metrics import copy_count, release_asset_key
from artwork import web_art, embedded_icon
from usage_scope import ENGINES
from pending_roles import add_pending_section, pending_rows
from publish_details import publish_ui
from distribution_metadata import add_google_play, providers_for
from apk_signatures import verified_signers, signer_relation
from developer_metadata import developer_profile
from manifest_permissions import copy_manifest_fields

PUBLIC_TEXT = {
    "package", "name", "repository", "releaseTag", "version", "versionName",
    "sourceType", "shizukuRole", "license", "category", "publishedAt",
    "shortDescription", "longDescription", "changelog",
}
DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}

def secure_url(value, download=False):
    if not isinstance(value,str) or any(c.isspace() for c in value):
        return None
    try:
        p=urlsplit(value)
    except ValueError:
        return None
    if p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None:
        return None
    if download and p.netloc.lower() not in DOWNLOAD_HOSTS:
        return None
    return value

def distribution_url(value,package,download=False,source='fdroid'):
    if source not in ('fdroid','izzy'):
        return None
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+',package) or not secure_url(value):
        return None
    p=urlsplit(value)
    host='apt.izzysoft.de' if source=='izzy' else 'f-droid.org'
    if p.netloc!=host or p.query or p.fragment:
        return None
    prefix='/fdroid/repo/' if source=='izzy' else '/repo/'
    details='/fdroid/index/apk/' if source=='izzy' else '/packages/'
    pattern=prefix+re.escape(package)+r'_[0-9]+\.apk' if download else details+re.escape(package)+('' if source=='izzy' else '/')
    return value if re.fullmatch(pattern,p.path) else None


def fdroid_url(value,package,download=False):
    return distribution_url(value,package,download)


def asset(raw,package=None,source='fdroid',repo=None,tag=None):
    if not isinstance(raw,dict):
        return {}
    a={key:raw[key] for key in ("name","size","versionCode","versionName") if type(raw.get(key)) in (int,str)}
    if url:=(distribution_url(raw.get("download"),package,True,source) if package else secure_url(raw.get("download"),True)):
        a["download"]=url
        copy_manifest_fields(a,raw)
        if not package and release_asset_key(repo,tag,a.get("name"),url):
            copy_count(a,"downloadCount",raw.get("downloadCount"))
        if package:
            for field in ('sha256','signerSha256'):
                if isinstance(raw.get(field),str) and re.fullmatch('[0-9a-f]{64}',raw[field]):
                    a[field]=raw[field]
        certs=verified_signers(raw)
        if not certs and package and a.get("signerSha256"):
            certs=(a["signerSha256"],)
        if certs:
            a["signatureStatus"]="verified"
            a["signerSha256Set"]=list(certs)
    return a

def build(source, dest):
    data=json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data,dict) or not isinstance(data.get("apps"),list):
        raise ValueError("Expected bot-generated catalog.json with an apps array")
    public=[]
    for row in data["apps"]:
        if not isinstance(row,dict) or not isinstance(row.get("package"),str) or not row["package"].strip():
            raise ValueError("Catalog contains a row without a package")
        app={k:v for k,v in row.items() if k in PUBLIC_TEXT and (isinstance(v,str) or v is None)}
        if type(row.get("versionCode")) in (str,int):
            app["versionCode"]=row["versionCode"]
        for key in ("icon","banner"):
            if key=="icon" and row.get("iconSourceRejected") is True:
                continue
            if value:=web_art(row.get(key)):
                app[key]=value
        distribution=row.get("distribution")
        external=distribution in ("fdroid","izzy")
        pkg=row["package"] if external else None
        if external:app["distribution"]=distribution
        if value:=(distribution_url(row.get("releaseUrl"),pkg,source=distribution) if external else secure_url(row.get("releaseUrl"),True)):
            app["releaseUrl"]=value
        if value:=embedded_icon(row.get("embeddedIcon")):
            app["embeddedIcon"]=value
        if isinstance(row.get("screenshots"),list):
            app["screenshots"]=[v for x in row["screenshots"][:20] if (v:=secure_url(x))]
        if row.get("downloadReview") is True and not (row.get("apk") or {}).get("download"):
            app["downloadReview"]=True
        if row.get("publisherMetadataMatched") is True:
            app["publisherMetadataMatched"]=True
            if profile:=developer_profile(row.get("developerProfile")):
                app["developerProfile"]=profile
            if isinstance(details:=row.get('publisherDetails'),dict):
                localized={}
                for k,item in list(details.items())[:23]:
                    if not isinstance(k,str) or not re.fullmatch(r'(?:[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,3}|default)',k) or not isinstance(item,dict):
                        continue
                    clean={key:item[key][:limit] for key,limit in (
                        ('detailed_description',6000),('developer_message',1000),('developer_name',100),('category',100)
                    ) if isinstance(item.get(key),str) and item[key].strip()}
                    for key in ('banner_url','icon_url','app_website'):
                        if url:=secure_url(item.get(key)):clean[key]=url
                    if clean:localized[k]=clean
                if localized:app['publisherDetails']=localized
        if row.get("roleSource") in ("publisher","release_docs") or (external and row.get("roleSource")==distribution+"_docs"):
            app["roleSource"]=row["roleSource"]
        scope=row.get("shizukuUsageScope")
        if isinstance(scope,dict) and scope.get("scope") in ("core","additional_feature"):
            out_scope={"scope":scope["scope"]}
            if isinstance(scope.get("feature"),str) and scope["feature"]:
                out_scope["feature"]=scope["feature"][:100]
            if isinstance(scope.get("alternatives"),list):
                out_scope["alternatives"]=[x for x in scope["alternatives"] if isinstance(x,str) and x in ENGINES][:8]
            if isinstance(scope.get("sourceCommit"),str) and re.fullmatch('[a-f0-9]{40}',scope["sourceCommit"]):
                out_scope["sourceCommit"]=scope["sourceCommit"]
            app["shizukuUsageScope"]=out_scope
        repo,tag=app.get("repository"),app.get("releaseTag")
        if isinstance(repo,str) and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+",repo) and not external:
            copy_count(app,"githubStars",row.get("githubStars"))
        app["apk"]=asset(row.get("apk"),pkg,distribution,repo,tag)
        if isinstance(row.get("variants"),list):
            app["variants"]=[a for v in row["variants"][:40] if (a:=asset(v,pkg,distribution,repo,tag)).get("download")]
        alts=[]
        if isinstance(row.get("otherDistributions"),list):
            for x in row["otherDistributions"][:2]:
                if not isinstance(x,dict) or x.get("distribution") not in ("fdroid","izzy") or x.get("distribution")==distribution:
                    continue
                channel=x["distribution"]
                other=asset(x.get("apk"),row["package"],channel)
                if not (other.get("download") and verified_signers(other)):
                    continue
                o={"distribution":channel,"apk":other,
                   "signerRelation":signer_relation(app["apk"],other)}
                if v:=distribution_url(x.get("releaseUrl"),row["package"],source=channel):
                    o["releaseUrl"]=v
                if isinstance(x.get("versionName"),str):o["versionName"]=x["versionName"][:100]
                if type(x.get("versionCode")) in (str,int):o["versionCode"]=x["versionCode"]
                alts.append(o)
        if alts:app["otherDistributions"]=alts
        public.append(app)
    # A confirmed direct APK, or an already pending APK, takes precedence
    # over a Play-only fallback. Existing published metadata stays unchanged.
    review_path=source.with_name("review.json")
    reserved=set()
    if review_path.is_file():
        try:
            reserved={p for p,_ in pending_rows(json.loads(review_path.read_text(encoding="utf-8")),
                                                {app["package"] for app in public})}
        except (OSError,ValueError):
            pass
    add_google_play(public,reserved)
    provider_rows=data.get("verifiedProviders")
    provider_holds=data.get("providerDownloadHolds")
    providers=providers_for(public,provider_rows if isinstance(provider_rows,list) else [],
                            provider_holds if isinstance(provider_holds,list) else [])
    dest.mkdir(parents=True,exist_ok=True)
    if any(dest.iterdir()):
        raise ValueError("Public build target must be empty")
    dest.joinpath("catalog.json").write_text(json.dumps(
        {"schemaVersion":1,"generatedAt":data.get("generatedAt") if isinstance(data.get("generatedAt"),str) else None,"apps":public,"providers":providers},
        ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    page=Path(__file__).with_name("index.html").read_text(encoding="utf-8")
    page=add_pending_section(page,source.with_name("review.json"),public,data.get('generatedAt'))
    (dest/"index.html").write_text(page,encoding="utf-8")
    publish_ui(dest)
    print(f"CoreFetch public build: {len(public)} apps")

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--catalog",type=Path,required=True)
    cli.add_argument("--destination",type=Path,required=True)
    a=cli.parse_args()
    build(a.catalog,a.destination)
