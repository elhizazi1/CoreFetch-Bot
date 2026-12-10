"""Verify APK signing without launching the APK."""
import os
import re
import shutil
import subprocess
from pathlib import Path

# Android Build Tools 35 prints "Signer #1 certificate ...". Build Tools
# 37 prefixes the signing scheme, e.g. "V2 Signer: certificate ...".
VERIFIER_REV=2
_CERT=re.compile(r"^(?:Signer #\d+|V[1-4](?:\.\d+)? Signer(?: [#]?\d+)?):?[ \t]+"
                 r"certificate SHA-256 digest:[ \t]*([0-9a-f]{64})[ \t\r]*$",re.I|re.M)

def collect_signers(output):
    return sorted({m.lower() for m in _CERT.findall(output or "")})

def command():
    explicit=os.environ.get("COREFETCH_APKSIGNER")
    if explicit:
        return ["java","-jar",explicit] if explicit.endswith(".jar") else [explicit]
    sdk=os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        dirs=[p for p in (Path(sdk)/"build-tools").glob("*") if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",p.name)]
        for p in sorted(dirs,key=lambda v:tuple(map(int,v.name.split("."))),reverse=True):
            jar=p/"lib/apksigner.jar"
            if jar.is_file():return ["java","-jar",str(jar)]
    if executable:=shutil.which("apksigner"):
        return [executable]
    return []

def verify_signers(path):
    if os.environ.get("COREFETCH_VERIFY_APK_SIGNATURE")=="0":
        return {"status":"unavailable"}
    argv=command()
    if not argv:
        return {"status":"unavailable"}
    try:
        proc=subprocess.run([*argv,"verify","--print-certs",str(path)],capture_output=True,
                            text=True,encoding="utf-8",errors="replace",timeout=25,check=False,
                            env={k:v for k,v in os.environ.items() if k in ("PATH","JAVA_HOME","LANG","HOME")})
    except (OSError,subprocess.TimeoutExpired):
        return {"status":"unavailable"}
    if proc.returncode != 0:
        return {"status":"invalid"}
    certs=collect_signers(proc.stdout)
    if not certs:
        return {"status":"unavailable"}
    return {"status":"verified","signerSha256Set":certs}

def verified_signers(asset):
    if not isinstance(asset,dict) or asset.get("signatureStatus")!="verified":
        return ()
    certs=asset.get("signerSha256Set")
    if not isinstance(certs,list) or not certs or len(certs)>12 or any(
            not isinstance(c,str) or not re.fullmatch("[0-9a-f]{64}",c) for c in certs):
        return ()
    return tuple(sorted(set(certs)))



def signing_fields(binary):
    if binary.get("status") not in ("verified","unavailable"):
        return {}
    fs={"signatureStatus":binary["status"]}
    if binary["status"]=="verified":
        fs["signerSha256Set"]=binary["signerSha256Set"]
    return fs

def signer_relation(first,other):
    a,b=verified_signers(first),verified_signers(other)
    if not a or not b:
        return "unknown"
    return "same_current_signers" if a==b else "different_signers"

def keep_unchanged_binary(row,marker):
    existing={str(m[2]):m for m in row.get("workMarker",[]) if isinstance(m,list) and len(m)>=3}
    return {str(m[2]):row["binaryCache"][str(m[2])] for m in marker
            if existing.get(str(m[2]))==m and str(m[2]) in row.get("binaryCache",{})
            and not row["binaryCache"][str(m[2])].get("error")}


def distribution_choices(apps,verified_rows):
    """Alternates are clickable as separate downloads, never automatic upgrades."""
    copies=[]
    by={}
    for source,rows in verified_rows.items():
        for a in rows:
            repo=a.get("repository")
            if isinstance(repo,str) and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+",repo):
                by.setdefault((a["package"],repo.casefold()),[]).append((source,a))
    for a in apps:
        current=a.get("distribution","github")
        repo=a.get("repository") or ""
        alts=[]
        for source,other in by.get((a["package"],repo.casefold()),[]):
            if source==current:continue
            asset=other.get("apk") or {}
            cert=asset.get("signerSha256")
            if not isinstance(cert,str) or not re.fullmatch("[0-9a-f]{64}",cert):continue
            fields={"signatureStatus":"verified","signerSha256Set":[cert]}
            main=a.get("apk") or {}
            if current in ("fdroid","izzy") and isinstance(main.get("signerSha256"),str):
                main={**main,"signatureStatus":"verified","signerSha256Set":[main["signerSha256"]]}
            alts.append({"distribution":source,"releaseUrl":other.get("releaseUrl"),"versionName":other.get("versionName"),
                         "versionCode":other.get("versionCode"),"apk":{**asset,**fields},
                         "signerRelation":signer_relation(main,fields)})
        copies.append({**a,"otherDistributions":alts} if alts else a)
    return copies


def without_unsafe_downloads(row,unsafe):
    apk=row.get("apk") or {}
    variants=row.get("variants") or []
    kept=[v for v in variants if v.get("download") not in unsafe]
    if apk.get("download") in unsafe:
        # Preserve signer continuity privately, but never the changed link.
        return {**row,"apk":{k:apk[k] for k in ("signatureStatus","signerSha256Set") if k in apk},
                "variants":kept,"downloadReview":True}
    return {**row,"variants":kept} if len(kept)!=len(variants) else row
