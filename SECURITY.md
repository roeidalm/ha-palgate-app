# Security and privacy

Do not attach session exports, phone numbers, gate addresses, controller IDs, Home Assistant backups or raw API responses to public issues. Revoke exposed sessions through the provider and share only redacted diagnostics.

## Dependency audit: 2026-12-11

The integration declares no additional runtime requirements. The isolated development environment uses Home Assistant 2026.12.2, which pins `orjson==3.13.0`. A full `pip-audit` found four upstream advisories in that package:

- [GHSA-gxwc-9pfr-x84p](https://github.com/advisories/GHSA-gxwc-9pfr-x84p)
- [GHSA-xx49-6mph-j9xm](https://github.com/advisories/GHSA-xx49-6mph-j9xm)
- [GHSA-8w9h-qcf8-jg86](https://github.com/advisories/GHSA-8w9h-qcf8-jg86)
- [GHSA-x24x-6cph-g679](https://github.com/advisories/GHSA-x24x-6cph-g679)

As of this audit, PyPI's latest orjson release was 3.13.0 and the audit database supplied no fixed version. The integration does not directly import orjson, but that does not establish that its Home Assistant host is unaffected. Do not override Home Assistant's dependency pins or suppress these findings to make CI appear clean. The security job remains blocking until a fixed upstream environment is available or an explicitly reviewed exception is adopted.

## Review follow-ups

- Replace the temporary test-only aioresponses compatibility adapter when upstream supports the current aiohttp constructor. It never changes the runtime client.
- Consider a future Home Assistant integration test harness for full config-entry lifecycle tests. Current tests mock external HTTP, Frida and process calls; they never operate real gates.
- UI messages currently use Hebrew. A separate localization refactor can use Home Assistant translation keys without changing command semantics.
- Public history rewriting removes private commit identities from reachable branches. Old commit URLs, PR refs, clones and provider caches may require separate host-side cleanup.
