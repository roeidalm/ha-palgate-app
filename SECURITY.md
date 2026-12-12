# Security checks

Do not upload session exports, real phone numbers, gate addresses, Home Assistant backups or raw account responses to public reports.

Downloaded integration diagnostics use an explicit aggregate-only allowlist. They never serialize config-entry data, runtime credentials, raw vendor responses or exception messages. Controller/output identities, locations and user details stay in Home Assistant's private configuration and device UI. Nearby-only access is respected: when present in the current metadata, the integration refuses cloud opening locally without sending a command.

## Home Assistant's reviewed orjson mitigation

Home Assistant 2026.12.2 retains `orjson==3.13.0` to satisfy dependency metadata and installs Trail of Bits' `meteorjson==3.13.0` plus `meteorjson-orjson==0.1.0`. Its official import hook redirects both `orjson` and `orjson.orjson` to the patched provider. See the [merged Home Assistant fix](https://github.com/home-assistant/core/pull/197772) and the [provider changelog](https://github.com/trailofbits/meteorjson/blob/v3.13.0/CHANGELOG.md).

The original distribution remains installed. A raw `pip-audit --strict` therefore still reports its advisories and exits with status 1. The CI assessment preserves that complete report and labels the known findings **vendor-mitigated** only after verifying the exact reviewed package versions, actual Python and native module aliases, shared function bindings and an ordinary JSON round trip. It does not claim there are zero inventory findings or that the original package was removed.

The reviewed policy covers only CVE-2026-111182, CVE-2026-111186, CVE-2026-111189, CVE-2026-120505 and CVE-2026-120506 on orjson 3.13.0. Any other finding remains blocking. No `--ignore-vuln`, skipped packages, or filtered inventory is used in the environment scan.

The proof also fails for changed/missing packages, an inactive hook, a wrong backend, skipped/incomplete audit data, inconsistent scanner exit codes, tool failures or expired vendor support. The temporary policy expires after **2027-05-31**, matching the [provider's support window](https://github.com/trailofbits/meteorjson#readme); it must be reviewed before then.

Every dependency audit retains its raw findings and assessment in the `dependency-security-assessment` Actions artifact for 14 days and prints the classification in the job summary.

## Scanner controls

CI verifies the controls before accepting a scan:

- A metadata-only audit of the known vulnerable orjson version must report findings. The fixture is never installed or executed.
- A fresh Python process with startup hooks disabled must fail mitigation verification. This checks the active protection rather than package presence alone.
- Gitleaks must accept a clean temporary directory and reject a locally generated synthetic credential pattern. The fixture is not an issued credential; its value is never printed.
- Unit tests ensure unknown advisories, missing reports, scanner errors, changed backends and expired mitigation cannot produce a passing result.

No exploit payloads, real account credentials or gate commands are used. Integration tests block unmocked HTTP requests. The integration runtime remains unchanged by these CI tools.

## Pull request history checks

Pull request jobs scan the merged working tree and all commits reachable from both the base and candidate branches. Only GitHub's temporary merge metadata is excluded, after its two parents exactly match the base and head commit IDs in the GitHub event. Missing, malformed or mismatched event data falls back to scanning the entire checkout history. Ordinary local merges never receive this exception.
