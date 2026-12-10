# CoreFetch Bot

[Browse the CoreFetch catalog](https://corefetch.siwane.xyz/) · [Suggest an app or report a listing issue](https://github.com/elhizazi1/CoreFetch-Community/issues)

CoreFetch helps Android users find apps that work with Shizuku. This repository contains the bot that discovers, verifies, and catalogs those apps. It is not the Android app, the community submission queue, or the live catalog itself.

## What the bot checks

1. **Discovery.** Public GitHub repository topics, release and documentation hints, and community submissions can identify candidates. The scanner can also read signed F-Droid and IzzyOnDroid indexes. Discovery is not an exhaustive search and does not qualify an app for publication.
2. **Artifact verification.** For an eligible APK, the scanner checks the package, version, and artifact identity against the release and any existing listing. It checks the expected signer for updates and does not treat a different signing certificate as a compatible update. Candidate APKs are inspected as data, not installed or executed.
3. **Shizuku integration.** Evidence from the app distinguishes required, optional, and secondary use. A documentation mention or bundled SDK alone is not enough. Cases where the evidence is inconclusive stay under review. These checks are not a security audit or a guarantee of runtime behavior.
4. **Catalog output.** Reviewed catalog records and their public metadata feed the storefront. Public source or publisher badges indicate their documented scope; they do not establish that packages from different stores are interchangeable.

To suggest an app, share its public repository, stable release, Android package ID, and evidence of how it uses Shizuku in [CoreFetch Community](https://github.com/elhizazi1/CoreFetch-Community/issues). Do not attach APKs, credentials, or private information.

## Scheduling design

These are configuration targets for a deployment, not a claim about the live service or an instruction to enable deployment from this repository.

| Job | Target cadence | Behavior |
| --- | --- | --- |
| New-app discovery | Hourly | Queues lightweight discovery hints without full APK checks or publication. |
| New-app verification | 10:00 and 18:00, `Africa/Casablanca` | Processes an eligible batch when there is work, then publishes only accepted changes. |
| Existing GitHub release detection | Every five minutes | Checks cataloged repositories and queues new or changed releases. |
| Release-verification runner | At most one launch per 15 minutes | Runs only when accepted candidates are waiting. Queue eligibility is not publication approval. |

## Develop and test locally

Use Python 3.12 and Node.js 24. From the repository root:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -q
node --test tests/*.test.cjs cloudflare/scheduler/*.test.mjs
```

Android build tools are needed for local checks that verify real APK signatures. Keep artifacts pending when required checks cannot run. Use synthetic or redistributable fixtures in tests, and keep credentials, internal state, and deployment configuration out of commits.

This repository includes local review tools and a guarded catalog-batch workflow. Production execution requires an explicitly enabled deployment; it uses public runners while preserving the private catalog checkpoint and existing storefront. Local tests use fixtures and never deploy the live service.
