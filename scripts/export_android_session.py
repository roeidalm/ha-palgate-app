#!/usr/bin/env python3
"""Read the owner's PalGate session in an isolated, authorized Android emulator.

Requires an already-running local Frida server and the official PalGate app.
Does not request SMS, modify app methods, or activate any gates.
"""

from __future__ import annotations

import argparse
import json
import os
import re

# explicit argv, local emulator only; never a shell.
import subprocess  # nosec B404
import sys
from pathlib import Path

PACKAGE = "com.bluegate.app"
AGENT = r"""
const Java = bridge;
rpc.exports = {
  exportSession() {
    return new Promise((resolve, reject) => {
      if (!Java.available) { reject(new Error('Java runtime is unavailable')); return; }
      const timer = setTimeout(() => reject(new Error('App session read timed out')), 15000);
      Java.perform(() => {
        try {
          const application = Java.use('android.app.ActivityThread').currentApplication();
          if (application === null || application.getPackageName().toString() !== 'com.bluegate.app') {
            throw new Error('Not the expected PalGate application');
          }
          const preferences = Java.use('com.bluegate.shared.Preferences').from(application);
          const phone = preferences.getString.overload('java.lang.String').call(preferences, 'userId');
          const token = preferences.getString.overload('java.lang.String').call(preferences, 'sessionToken');
          const kind = preferences.getInt('tokenType').intValue();
          clearTimeout(timer);
          if (phone === null || token === null || phone.toString() === '' || token.toString() === '') {
            resolve({ready: false});
          } else {
            resolve({ready: true, phone: phone.toString(),
              session_token: token.toString(), token_type: kind});
          }
        } catch (error) { clearTimeout(timer); reject(error); }
      });
    });
  }
};
"""


def validate_document(value: object) -> dict[str, str | int]:
    if not isinstance(value, dict) or not value.get("ready"):
        raise ValueError("The PalGate app is not signed in")
    phone, token, kind = value.get("phone"), value.get("session_token"), value.get("token_type")
    if not isinstance(phone, str) or not re.fullmatch(r"[1-9][0-9]{7,14}", phone):
        raise ValueError("Invalid app account data")
    if not isinstance(token, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", token):
        raise ValueError("Invalid app session data")
    if type(kind) is not int or kind != 0:
        raise ValueError("Only the owner's SMS app session is supported")
    return {
        "phone": phone,
        "session_token": token.upper(),
        # This zero is the validated SMS type, not a password.
        "token_type": 0,  # nosec B105
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", type=Path, required=True)
    parser.add_argument("--serial", default="emulator-5554")
    parser.add_argument("--port", type=int, default=27043)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"emulator-[0-9]+", args.serial):
        parser.error("This helper is limited to the authorized local emulator")
    if not 1024 <= args.port <= 65535:
        parser.error("Use a local unprivileged port")
    if not args.check and args.output is None:
        parser.error("Choose a private output path with --output")
    try:
        import frida
        import frida_tools

        # explicit caller-selected executable and argument list.
        result = subprocess.run(  # nosec B603
            [str(args.adb), "-s", args.serial, "shell", "pidof", PACKAGE],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        pid_text = result.stdout.strip()
        if not re.fullmatch(r"[0-9]+", pid_text):
            print("Keep the official PalGate app open in the test emulator.", file=sys.stderr)
            return 1
        bridge_file = Path(frida_tools.__file__).parent / "bridges" / "java.js"
        device = frida.get_device_manager().add_remote_device(f"127.0.0.1:{args.port}")
        session = device.attach(int(pid_text))
        try:
            script = session.create_script(bridge_file.read_text(encoding="utf-8") + "\n" + AGENT)
            script.load()
            value = script.exports_sync.export_session()
        finally:
            session.detach()
    except Exception as exc:
        print(f"Could not read the isolated PalGate app ({type(exc).__name__}).", file=sys.stderr)
        return 1
    if not isinstance(value, dict) or not value.get("ready"):
        print("App access verified. PalGate is not signed in yet.")
        return 2
    try:
        document = validate_document(value)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.check:
        print("The authenticated PalGate app session is readable. No credentials printed.")
        return 0
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as file:
        os.fchmod(file.fileno(), 0o600)
        json.dump(document, file, separators=(",", ":"))
        file.write("\n")
    print("Saved the app session to the requested private file. No credentials printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
