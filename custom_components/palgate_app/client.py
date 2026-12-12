"""Async PalGate app client; no linked-device or administrative operations."""

from __future__ import annotations

import math
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import aiohttp

from .protocol import (
    generate_token,
    login_sms_key,
    login_start_key,
    login_verify_key,
    normalize_phone,
    validate_session_token,
)

BASE_URL = "https://api1.pal-es.com/v1/bt"


class PalGateError(Exception):
    """A sanitized vendor error, safe to show without leaking response data."""


class CannotConnect(PalGateError):
    """A transient network/server failure."""


class RequestTimedOut(CannotConnect):
    """The request timed out; a physical command's outcome remains unknown."""


class CommandThrottled(PalGateError):
    """A repeated local press was blocked without sending another command."""


class CommandNotConfirmed(PalGateError):
    """The server response did not explicitly confirm this command."""

    def __init__(self, reason: str, confirmed: bool | None = None) -> None:
        messages = {
            "group_violation": "PalGate reported a group restriction without confirming the command",
            "timer_event": "PalGate reported a timer event without confirming the command",
            "not_confirmed": "PalGate did not confirm the gate command; physical outcome is unknown",
            "invalid_confirmation": "PalGate returned no valid confirmation; physical outcome is unknown",
        }
        self.reason = reason if reason in messages else "invalid_confirmation"
        self.confirmed = confirmed
        super().__init__(messages[self.reason])


class InvalidAuth(PalGateError):
    """The session or verification code was rejected."""


class PermissionDenied(PalGateError):
    """The account cannot perform the requested action."""


class NearbyOnly(PermissionDenied):
    """Remote opening is not permitted; no cloud command was sent."""


class MetadataUnavailable(CannotConnect):
    """Current permissions could not be verified; no command was sent."""


class RateLimited(PalGateError):
    """The vendor asks the client to wait."""


class AppVerificationRequired(PalGateError):
    """The vendor requires a verification step supported by its official app."""


@dataclass(repr=False)
class LoginChallenge:
    phone: str
    country: str
    session_id: str
    verification_key: str = field(repr=False)


@dataclass(frozen=True, repr=False)
class AppSession:
    phone: str
    token: str = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "phone", normalize_phone(self.phone))
        object.__setattr__(self, "token", validate_session_token(self.token))


@dataclass(frozen=True, repr=False)
class Gate:
    device_id: str
    output: int
    name: str
    model: str | None = None
    firmware: str | None = None
    output_disabled: bool | None = None
    sim_status: str | None = None
    sim_expires_at: datetime | None = None
    local_only: bool | None = None
    latch_active: bool | None = None
    latch_allowed: bool | None = None

    @property
    def unique_id(self) -> str:
        return f"{self.device_id}_{self.output}"


def _optional_bool(value: Any) -> bool | None:
    return value if type(value) is bool else None


def _sim_status(value: Any) -> str | None:
    """The official app recognizes exactly 'activated'; never expose raw text."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-z_]{1,32}", value):
        return None
    return "active" if value == "activated" else "not_reported_active"


def _sim_expiry(value: Any) -> datetime | None:
    """SIM subscription expiry, not the user's access deadline or gate position."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        timestamp = datetime.fromisoformat(value)
        return timestamp.astimezone(UTC) if timestamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


class PalGateClient:
    def __init__(self, session: aiohttp.ClientSession, credentials: AppSession | None = None) -> None:
        self._http = session
        self.credentials = credentials
        self._clock_offset = 0.0
        self._in_flight: set[str] = set()
        self._last_open: dict[str, float] = {}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = False,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        login: bool = False,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if authenticated:
            if self.credentials is None:
                raise InvalidAuth("Sign in to PalGate again")
            headers["x-bt-token"] = generate_token(
                self.credentials.token,
                self.credentials.phone,
                timestamp=int(time.time() + self._clock_offset),
            )
        try:
            async with self._http.request(
                method,
                f"{BASE_URL}/{path.lstrip('/')}",
                params=params,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20),
                allow_redirects=False,
            ) as response:
                status = response.status
                try:
                    payload = await response.json(content_type=None)
                except (ValueError, UnicodeError):
                    payload = {}
        except TimeoutError:
            raise RequestTimedOut("PalGate request timed out; the command outcome may be unknown") from None
        except aiohttp.ClientError:
            raise CannotConnect("Could not reach PalGate") from None
        if status == 429:
            raise RateLimited("PalGate rate limit reached; wait before retrying")
        if status == 401:
            raise InvalidAuth("PalGate rejected the session or verification")
        if status == 403:
            raise PermissionDenied("PalGate denied this operation for the account")
        if status >= 500:
            raise CannotConnect("PalGate is temporarily unavailable")
        if not isinstance(payload, dict):
            raise CannotConnect("Unexpected PalGate response")
        failed = payload.get("err") or payload.get("status") in ("failed", "error")
        if not 200 <= status < 300 or failed:
            message = str(payload.get("msg", "")).lower()
            if login and any(
                word in message for word in ("attest", "captcha", "integrity", "blocked", "security check")
            ):
                raise AppVerificationRequired("Complete sign-in in the official PalGate app")
            if any(
                word in message
                for word in ("permission", "secondary device", "not allowed", "not authorized")
            ):
                raise PermissionDenied("PalGate denied this operation for the account")
            if login:
                raise InvalidAuth("PalGate rejected the login or verification code")
            raise PalGateError(f"PalGate request failed (HTTP {status})")
        return payload

    async def sync_clock(self, phone: str) -> int:
        before = time.time()
        payload = await self._request("GET", "un/ts", params={"uid": normalize_phone(phone)})
        timestamp = payload.get("ts")
        if (
            not isinstance(timestamp, (int, float))
            or isinstance(timestamp, bool)
            or not math.isfinite(timestamp)
        ):
            raise CannotConnect("Invalid server clock response")
        self._clock_offset = timestamp - (before + time.time()) / 2
        return int(timestamp)

    async def request_sms(self, phone: str, country: str = "IL") -> LoginChallenge:
        phone = normalize_phone(phone)
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise ValueError("Use a two-letter country code")
        timestamp = await self.sync_clock(phone)
        session_id = str(uuid4())
        first = await self._request(
            "POST",
            "un/k11",
            body={"k": login_start_key(timestamp), "s": session_id, "v": 1},
            login=True,
        )
        first_key = first.get("k", "")
        try:
            sms_key = login_sms_key(first_key)
        except (TypeError, ValueError) as exc:
            raise AppVerificationRequired("Unexpected login challenge; use the official app") from exc
        # Some app versions include an additional environment report when `p`
        # is present. Do not fabricate one. Let the server decide whether this
        # ordinary SMS request is accepted; honor a verification refusal.
        second = await self._request(
            "POST",
            f"un/verify/start/{phone}",
            params={"countryCode": country, "os": "android"},
            body={"k": sms_key, "s": session_id, "v": 1, "type": "sms"},
            login=True,
        )
        try:
            key = login_verify_key(first_key, second["k"])
            canonical_phone = normalize_phone(second.get("pn", phone))
        except (KeyError, TypeError, ValueError) as exc:
            raise CannotConnect("Invalid SMS challenge response") from exc
        if canonical_phone != phone:
            raise InvalidAuth("PalGate returned a different account")
        return LoginChallenge(phone, country, session_id, key)

    async def verify_sms(self, challenge: LoginChallenge, code: str) -> AppSession:
        if not re.fullmatch(r"[0-9]{4,8}", code):
            raise ValueError("Enter the numeric SMS verification code")
        payload = await self._request(
            "POST",
            f"un/verify/code/{challenge.phone}",
            params={"countryCode": challenge.country},
            body={"k": challenge.verification_key, "code": code, "s": challenge.session_id, "v": 1},
            login=True,
        )
        try:
            user = payload["user"]
            phone = normalize_phone(str(user.get("id", challenge.phone)))
            credentials = AppSession(phone, user["token"])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise CannotConnect("Invalid login response") from exc
        if phone != challenge.phone:
            raise InvalidAuth("PalGate returned a different account")
        self.credentials = credentials
        return credentials

    async def get_gates(self) -> list[Gate]:
        payload = await self._request("GET", "devices", authenticated=True)
        devices = payload.get("devices")
        if not isinstance(devices, list):
            raise CannotConnect("Invalid PalGate device list")
        gates: list[Gate] = []
        for device in devices:
            if not isinstance(device, dict):
                continue
            device_id = device.get("id")
            if not isinstance(device_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", device_id):
                continue
            sim_status = _sim_status(device.get("simStatus"))
            sim_expires_at = _sim_expiry(device.get("validUntil"))
            local_only = _optional_bool(device.get("localOnly"))
            for key, permitted in device.items():
                match = re.fullmatch(r"output([1-9][0-9]*)", key)
                if match and permitted is True:
                    output = int(match[1])
                    name = device.get(f"customName{output}") or device.get(f"name{output}") or device_id
                    model = device.get("model")
                    version = device.get("versionNum")
                    disabled = device.get(f"output{output}Disabled")
                    gates.append(
                        Gate(
                            device_id,
                            output,
                            str(name),
                            model=model if isinstance(model, str) and 0 < len(model) <= 64 else None,
                            firmware=(
                                str(version)
                                if isinstance(version, (int, float, str))
                                and not isinstance(version, bool)
                                and 0 < len(str(version)) <= 32
                                else None
                            ),
                            output_disabled=_optional_bool(disabled),
                            sim_status=sim_status,
                            sim_expires_at=sim_expires_at,
                            local_only=local_only,
                            latch_active=_optional_bool(device.get(f"output{output}LatchStatus")),
                            latch_allowed=_optional_bool(device.get(f"output{output}Latch")),
                        )
                    )
        return gates

    async def open_gate(self, gate: Gate) -> None:
        """Send exactly one pulse; never automatically retry a physical action."""
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", gate.device_id)
            or type(gate.output) is not int
            or gate.output < 1
        ):
            raise ValueError("Invalid gate")
        if gate.local_only is True:
            raise NearbyOnly("Remote opening is not permitted for this account; no command was sent")
        key = gate.unique_id
        # Check before the first await: a second press must never queue behind
        # a slow/timed-out physical command and run later without a fresh press.
        if key in self._in_flight or time.monotonic() - self._last_open.get(key, float("-inf")) < 3:
            raise CommandThrottled("Wait a few seconds before sending another gate pulse")
        self._in_flight.add(key)
        try:
            payload = await self._request(
                "GET",
                f"device/{gate.device_id}/open-gate",
                authenticated=True,
                params={"openBy": 100, "outputNum": gate.output, "rn": secrets.token_hex(4)},
            )
            if payload.get("confirmed") is True:
                return
            confirmation = False if payload.get("confirmed") is False else None
            if payload.get("groupViolation") is True:
                raise CommandNotConfirmed("group_violation", confirmation)
            if payload.get("timerEvent") is True:
                raise CommandNotConfirmed("timer_event", confirmation)
            reason = "not_confirmed" if confirmation is False else "invalid_confirmation"
            raise CommandNotConfirmed(reason, confirmation)
        finally:
            self._in_flight.discard(key)
            self._last_open[key] = time.monotonic()
