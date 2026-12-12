# PalGate App Session for Home Assistant

Control outputs already authorized for your PalGate app account, using a saved SMS app session. Install through HACS as a custom **Integration** repository: [roeidalm/ha-palgate-app](https://github.com/roeidalm/ha-palgate-app).

## Setup

1. Install and restart Home Assistant.
2. Add **PalGate App Session** from Settings → Devices & services.
3. Import your private session JSON, or try the regular SMS sign-in flow. A new login may replace an existing app login. If the provider requires official-app verification, the integration stops and asks you to use the official app.
4. Session imports must use this structure, replacing the placeholders locally:

```json
{"phone":"<international phone>","session_token":"<32 hex characters>","token_type":0}
```

Only an authenticated SMS session (integer type `0`) is accepted. Uploads are limited to 16 KiB and the temporary upload is removed after processing. Saved credentials survive restarts; reauthentication cannot silently switch accounts.

The optional export helpers under `scripts/` read only an already authenticated local PalGate app. They require a debugging-capable environment and local Frida dependencies. They do not request SMS or operate gates. macOS can refuse process access even with administrator privileges; do not repeatedly run the helper with sudo after a refusal.

## Controls and feedback

- An open-only cover for each permitted output, plus an optional button disabled by default.
- A short Hebrew success toast after explicit Boolean `confirmed: true`; other responses show a clear failure or unknown-outcome message.
- Activity entries for every attempt, including failed or locally blocked repeated clicks.
- Last result, time and duration sensors, plus read-only output configuration. Controller model and firmware appear when available. Metadata refreshes every five minutes.

**Confirmation means PalGate accepted the command. It does not verify the physical gate position.** The integration has no position sensor and does not invent open/closed states. Timeouts can leave the physical outcome unknown. Commands are never automatically retried; repeated clicks during an active request and for three seconds after it finishes are blocked.

To preview success/failure notifications without sending a command, use **PalGate App Session: בדיקת הודעות ללא פתיחת שער** (`palgate_app.test_feedback`) in Developer tools → Actions. Previewing does not change command history or last-operation sensors. Refresh an already open browser after upgrading frontend feedback.

## Read-only diagnostics (0.1.6)

The device page adds SIM status, SIM subscription expiry and the nearby-only restriction once per controller, plus relay-held status for each permitted output. The relay entity's `latch_allowed` attribute reports whether the account may hold that relay. These diagnostic entities share the existing five-minute device-list refresh; they do not add polling requests, dashboard controls or proactive notifications.

SIM status is **Active** only when PalGate reports `activated`. Other well-formed status codes are shown as **Not reported active**, without exposing raw text. Missing or malformed optional data stays unknown. SIM status does not measure controller connectivity, and the SIM expiry is not the user's access deadline. A held relay does not establish that the physical gate is open. The cloud listing does not provide a physical position or Bluetooth signal strength.

Controls use current output permissions and become unavailable when metadata refresh fails or the output is no longer present. A nearby-only restriction blocks cloud opening locally and records the attempt without sending an opening command. Group day/time restrictions and an active timer have separate readable failure messages. Existing entity IDs, service names and restored last-command values are preserved.

Home Assistant's **Download diagnostics** provides only the integration version, loaded state, refresh health, fixed error categories and aggregate counts. It does not read the saved credentials or export controller IDs, entity IDs, names, addresses, exact expiry dates, exception text or raw responses. The existing output and last-command sensors remain available alongside the new diagnostics.

## Privacy

Treat the session file and Home Assistant backups like passwords. Never upload them to GitHub or issue reports. The integration needs the phone and session token in Home Assistant's private configuration storage; imported temporary uploads are deleted after reading.

Diagnostic logs contain fixed outcomes, timestamps, duration and random attempt identifiers. They exclude account credentials, gate names, controller identifiers, raw vendor responses and entity IDs that might contain addresses. Home Assistant's private Activity and device UI retain their entity associations.

Release ZIPs use an explicit public-file allowlist, reject symlinks and have deterministic metadata. CI checks tracked files and commit email privacy, scans Git history for secrets, runs static security analysis and audits the complete test environment. Tests use synthetic credentials and block unmocked HTTP access. A scan cannot erase previously copied public data or guarantee that every possible identifier format is recognized.

See [SECURITY.md](SECURITY.md) for the current upstream dependency audit status.

## Development and release checks

Use Python **3.14.2+** for the current Home Assistant test environment and Node **26**. Runtime syntax remains compatible with Python 3.13. The suite covers the integration and all Python tools, including the release builder, plus production JavaScript independently.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements_dev.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pytest --cov --cov-report=term-missing -q
node --test --experimental-test-coverage --test-coverage-include='custom_components/palgate_app/static/*.mjs' --test-coverage-include-all --test-coverage-lines=96 --test-coverage-branches=96 --test-coverage-functions=96 tests/test_notifications.mjs
.venv/bin/bandit -r custom_components scripts -q
.venv/bin/python -m scripts.check_scanners dependencies
.venv/bin/python -m scripts.audit_dependencies
.venv/bin/python scripts/check_privacy.py
gitleaks git --log-opts=HEAD --redact .
.venv/bin/python scripts/build_release.py
```

CI enforces at least **96% combined Python statement/branch coverage** and **96% frontend lines, branches and functions**. Dependency and secret scanners must also pass positive and negative controls. Every raw dependency finding is preserved; known orjson advisories are accepted only when Home Assistant's exact, reviewed vendor mitigation is active. Unknown findings or invalid mitigation remain blocking. See [SECURITY.md](SECURITY.md).

To publish, manually run **Checks and release** on `main` with **publish_release** enabled. The version tag and release are created only after quality, privacy, security and Renovate validation jobs pass; a failed check creates neither. Pushes and pull requests only check and build the candidate. Existing versions cannot be overwritten. Use GitHub noreply addresses when committing.

Renovate follows the Arbox Companion policy: one grouped dependency PR, pinned GitHub Actions and manual merges. Python requirements and the CI Renovate validator are included. There are no integration-specific runtime package installs; Home Assistant supplies aiohttp and cryptography.

## License and provenance

GPL-3.0-or-later; see [LICENSE](LICENSE). Protocol reconstruction used local PalGate application evidence and comparison with [pylgate](https://github.com/DonutByte/pylgate) and [ha-palgate](https://github.com/doron1/ha-palgate). Public protocol constants and synthetic test vectors are not account credentials. No application binaries or real session credentials are distributed.
