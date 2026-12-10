"""Publish the shared details shell and preserve the catalog's pending listings."""
from pathlib import Path
import datetime as dt
import json
import re
from urllib.parse import urlsplit

PENDING = re.compile(r'(<script type="application/json" id="cfPendingData">)([^<]*(?:<(?!/script>)[^<]*)*)(</script>)')
ASSETS = ("store.css", "bootstrap.js", "store.js", "ar.json", "en.json", "zh.json", "corefetch-icon.png", "corefetch-social.png", "robots.txt", "sitemap.xml")


_RELEASE_REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')

def release_index(data):
    compact = {}
    metrics = {}
    signed_baseline = {}
    for app in data.get("apps", []):
        repo = app.get("repository")
        tag = app.get("releaseTag")
        url = app.get("releaseUrl") or ""
        if app.get("shizukuRole") not in ("mandatory", "optional", "secondary"):
            continue
        if app.get("distribution") in ("fdroid","izzy","google_play"):
            continue
        if not isinstance(repo,str) or not _RELEASE_REPO.fullmatch(repo) or repo.rsplit("/",1)[1] in (".",".."):
            continue
        try:
            source = urlsplit(url)
        except (TypeError, ValueError):
            continue
        if source.scheme != "https" or source.netloc.lower() != "github.com" or not source.path.casefold().startswith("/"+repo.casefold()+"/releases/"):
            continue
        if not isinstance(tag,str) or not 0 < len(tag) <= 120:
            continue
        try:
            date = dt.datetime.fromisoformat(app["publishedAt"])
            if date.tzinfo is None:
                continue
        except (KeyError,TypeError,ValueError):
            continue
        key = repo.casefold()
        signed_baseline[key] = signed_baseline.get(key, True) and bool((app.get("apk") or {}).get("signerSha256Set"))
        if key not in compact or date > compact[key][1]:
            compact[key] = (repo,date,tag)
        traffic=app.get("apk",{}).get("downloadCount")
        stars=app.get("githubStars")
        old_downloads,old_stars=metrics.get(key,(0,0))
        metrics[key]=(max(old_downloads,traffic) if type(traffic) is int else old_downloads,
                      max(old_stars,stars) if type(stars) is int else old_stars)
    rankings=[]
    for metric in (0,1):
        rankings.append(sorted((k for k in compact if metrics[k][metric]>0),
                               key=lambda k:(-metrics[k][metric],k))[:16])
    priority=list(dict.fromkeys(k for pair in zip(*[r+[""]*(16-len(r)) for r in rankings]) for k in pair if k))
    def pack(keys):
        return [[repo, int(date.timestamp()), tag, signed_baseline[key]]
                for key in keys for repo,date,tag in (compact[key],)]
    preferred=set(priority)
    return {"priority":pack(priority),"regular":pack(k for k in sorted(compact) if k not in preferred)}


def publish_ui(dest):
    dest = Path(dest)
    here = Path(__file__).resolve().parent
    published = (dest / "index.html").read_text(encoding="utf-8")
    payload = PENDING.search(published)
    pending = payload[2] if payload else ""
    for name in ("index.html", "details.html"):
        template = (here / name).read_text(encoding="utf-8")
        html, count = PENDING.subn(lambda m: m[1] + pending + m[3], template, count=1)
        if count != 1:
            raise ValueError(f"Missing pending-data slot: {name}")
        (dest / name).write_text(html, encoding="utf-8")
    index = release_index(json.loads((dest / "catalog.json").read_text(encoding="utf-8")))
    (dest / "release-watch.json").write_text(json.dumps(index,ensure_ascii=True,separators=(",",":")),encoding="utf-8")
    for name in ASSETS:
        (dest / name).write_bytes((here / name).read_bytes())


if __name__ == "__main__":
    import sys
    publish_ui(sys.argv[1])
