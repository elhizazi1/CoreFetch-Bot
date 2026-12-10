"""Run the selected trusted scanner and record the exact bounded dispatch plan."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from discovery_batch import names
from fast_release import batch_targets


def main():
    stage, baseline=sys.argv[1:]
    source=os.environ.get('CF_SOURCE')
    raw_releases=os.environ.get('CF_RELEASES','')
    raw_discovery=os.environ.get('CF_DISCOVERY','')
    if source=='cloudflare-fast-release' and raw_releases and not raw_discovery:
        kind='release'
        repos=tuple(slug+('@'+sha if sha else '') for slug,sha in batch_targets(raw_releases))
        args=['fast_release.py','--workspace',stage,'--repo',','.join(repos)]
    elif source=='cloudflare-discovery' and raw_discovery and not raw_releases:
        kind='discovery'
        repos=names(raw_discovery)
        args=['discovery_batch.py','--workspace',stage,'--repos',','.join(repos),'--published',baseline]
    else:
        return 1
    (Path(stage)/'plan.json').write_text(json.dumps({'kind':kind,'repos':list(repos)}))
    safe={'PATH','LANG','LC_ALL','HOME','GH_TOKEN','COREFETCH_REQUIRE_APK_SIGNATURE',
          'VIRTUAL_ENV','JAVA_HOME','ANDROID_HOME','ANDROID_SDK_ROOT'}
    env={k:v for k,v in os.environ.items() if k in safe}
    return subprocess.run([sys.executable,str(ROOT/args[0]),*args[1:]],env=env,check=False,timeout=1050).returncode


if __name__=='__main__':
    raise SystemExit(main())
