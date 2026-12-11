#!/usr/bin/env python3
"""Export only the user's PalGate app session to a private file.

Run with an interpreter that has frida installed. macOS may require local
administrator authentication to inspect the user's running PalGate process.
No app files are patched and no network or gate requests are made.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import pwd
import re

# fixed executables and argument lists; no shell.
import subprocess  # nosec B404
import sys
from pathlib import Path

AGENT = r"""
function native(name, ret, args) {
  return new NativeFunction(Module.getGlobalExportByName(name), ret, args);
}
function constant(name) { return Module.getGlobalExportByName(name).readPointer(); }
const string = native('CFStringCreateWithCString', 'pointer', ['pointer', 'pointer', 'uint']);
const stringRead = native('CFStringGetCString', 'bool', ['pointer', 'pointer', 'long', 'uint']);
const dictionary = native('CFDictionaryCreateMutable', 'pointer', ['pointer', 'long', 'pointer', 'pointer']);
const set = native('CFDictionarySetValue', 'void', ['pointer', 'pointer', 'pointer']);
const get = native('CFDictionaryGetValue', 'pointer', ['pointer', 'pointer']);
const count = native('CFArrayGetCount', 'long', ['pointer']);
const at = native('CFArrayGetValueAtIndex', 'pointer', ['pointer', 'long']);
const length = native('CFDataGetLength', 'long', ['pointer']);
const data = native('CFDataGetBytePtr', 'pointer', ['pointer']);
const copy = native('SecItemCopyMatching', 'int', ['pointer', 'pointer']);
const release = native('CFRelease', 'void', ['pointer']);
function makeString(value) {
  return string(ptr(0), Memory.allocUtf8String(value), 0x08000100);
}
function readString(value) {
  if (value.isNull()) return '';
  const buffer = Memory.alloc(4096);
  return stringRead(value, buffer, 4096, 0x08000100) ? buffer.readUtf8String() : '';
}
rpc.exports = {
  sessionItems() {
    const records = [];
    // These exact services occur in the installed PalGate binary. Never query
    // unrelated keychain services or dump the entire keychain.
    const services = ['com.pal-es.palgate.auth',
      'Z3DC9LSS72.com.pal-es.palgate.secure', 'com.pal-es.palgate'];
    for (const service of services) {
      const q = dictionary(ptr(0), 0, ptr(0), ptr(0));
      const s = makeString(service);
      set(q, constant('kSecClass'), constant('kSecClassGenericPassword'));
      set(q, constant('kSecAttrService'), s);
      set(q, constant('kSecReturnAttributes'), constant('kCFBooleanTrue'));
      set(q, constant('kSecReturnData'), constant('kCFBooleanTrue'));
      set(q, constant('kSecMatchLimit'), constant('kSecMatchLimitAll'));
      set(q, constant('kSecUseDataProtectionKeychain'), constant('kCFBooleanTrue'));
      const out = Memory.alloc(Process.pointerSize);
      out.writePointer(ptr(0));
      const status = copy(q, out);
      release(q); release(s);
      if (status !== 0) continue;
      const rows = out.readPointer();
      try {
        const n = Math.min(count(rows), 64);
        for (let i = 0; i < n; i++) {
          const row = at(rows, i);
          const account = readString(get(row, constant('kSecAttrAccount')));
          // Limit reads to credential fields belonging to PalGate itself.
          const normalized = account.toLowerCase().replace(/[^a-z0-9]/g, '');
          const allowed = ['tce', 'sessiontoken', 'kst', 'userid', 'phonenumber', 'tokentype'];
          if (!allowed.includes(normalized)) continue;
          const blob = get(row, constant('kSecValueData'));
          if (blob.isNull()) continue;
          const size = length(blob);
          if (size < 0 || size > 4096) continue;
          const bytes = new Uint8Array(data(blob).readByteArray(size));
          records.push({account, hex: Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')});
        }
      } finally { release(rows); }
    }
    return records;
  }
};
"""


def decode_value(raw: bytes) -> str:
    """Handle UTF-8 strings and property-list scalar values."""
    try:
        value = plistlib.loads(raw)
    except (plistlib.InvalidFileException, ValueError, TypeError):
        value = raw.decode("utf-8")
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            if isinstance(decoded, (str, int)):
                value = decoded
        except ValueError:
            pass
    if not isinstance(value, (str, int)):
        raise ValueError("Unsupported PalGate credential encoding")
    return str(value)


def export_document(records: list[dict[str, str]]) -> dict[str, str | int]:
    values = {}
    for record in records:
        key = re.sub(r"[^a-z0-9]", "", record["account"].lower())
        values[key] = decode_value(bytes.fromhex(record["hex"]))
    phone = values.get("userid") or values.get("phonenumber", "")
    token = values.get("tce") or values.get("sessiontoken") or values.get("kst", "")
    if not re.fullmatch(r"[1-9][0-9]{7,14}", phone) or not re.fullmatch(r"[a-fA-F0-9]{32}", token):
        raise ValueError("No readable PalGate app session was found; keep the app signed in")
    if values.get("tokentype") != "0":
        raise ValueError("The app does not contain an SMS session (token type 0)")
    return {
        "phone": phone,
        "session_token": token.upper(),
        # This zero is the validated SMS type, not a password.
        "token_type": 0,  # nosec B105
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True, help="PID of your running PalGate app")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This helper is for the user's local macOS PalGate app")
    # fixed executable and separate arguments.
    process = subprocess.run(  # nosec B603
        ["/bin/ps", "-p", str(args.pid), "-o", "comm="],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not process.endswith("/BlueGate.app/BlueGate"):
        parser.error("The PID does not refer to a PalGate app executable")
    owner_uid = int(
        # fixed executable and separate arguments.
        subprocess.run(  # nosec B603
            ["/bin/ps", "-p", str(args.pid), "-o", "uid="],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )
    # verified process path, never a shell command.
    signature = subprocess.run(  # nosec B603
        ["/usr/bin/codesign", "-dv", process],
        capture_output=True,
        text=True,
        check=True,
    )
    if "Identifier=com.pal-es.palgate\n" not in signature.stderr:
        parser.error("The process is not the expected PalGate application")
    try:
        import frida
    except ImportError:
        print("This interpreter does not have Frida installed.", file=sys.stderr)
        return 1
    try:
        session = frida.attach(args.pid)
        try:
            script = session.create_script(AGENT)
            script.load()
            document = export_document(script.exports_sync.session_items())
        finally:
            session.detach()
    except frida.PermissionDeniedError:
        print(
            "macOS refused debugging access to the PalGate app. Administrator privileges alone "
            "do not override this app restriction. No session was read or exported; "
            "do not repeat the sudo command.",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:
        # Frida exceptions can include raw RPC payloads: do not print them.
        print(f"Could not read the app session ({type(exc).__name__}).", file=sys.stderr)
        return 1
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    fd = os.open(args.output, flags, 0o600)
    with os.fdopen(fd, "w") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(document, stream, separators=(",", ":"))
        stream.write("\n")
        if os.geteuid() == 0:
            os.fchown(stream.fileno(), owner_uid, pwd.getpwuid(owner_uid).pw_gid)
    print("Saved the PalGate app session to the requested private file. No gate was activated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
